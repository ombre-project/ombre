#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.23 check. Standard library only; needs Python 3.15 or newer.
# Commit 3.23 brings ombre-checkpoint-signer, the program of each of the five signers that docs/SIGNED_CHECKPOINTS.md
# specifies, and the contract on Algorand that counts their votes. There is no list of signers yet, so all this is not in
# use on the real networks. The check needs no Algorand node: algorand.py runs the contract's own bytes. It tries:
#   1. source: the changes are in place, the specification is the frozen one, and the contract's bytes belong to its source;
#   2. the unit tests of the commit pass;
#   3. the contract: who may vote for what, and that nobody can change it, delete it or go too deep into its budget;
#   4. the program's options, its key file, and certificates that must not be accepted;
#   5. ombred: a wrong signature changes nothing at all;
#   6. five signers, each with a node, and three API operators for each: creating the contract, votes, signatures;
#   7. operators who lie, fail, lag behind or never finish; a stolen key or two; restarts; an account without money;
#   8. a new list with another contract, which starts at the last checkpoint.
# Everything runs on 127.0.0.1 with private chains. The keys are public. It takes about four minutes.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.23-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.23-check.py build/release/bin)
# --build FOLDER is the test build folder that holds unit_tests (default build/tests).
import sys

if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
sys.dont_write_bytecode = True
import argparse, hashlib, http.server, json, os, re, shutil, signal, ssl, stat, subprocess, tempfile, threading, time
import urllib.request
from algorand import CLEAR, Chain, Key, Operator, Refused, address, assemble, b64, run, sha, signed

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs")
p.add_argument("--build", default="build/tests", help="test build folder (default build/tests)")
args = p.parse_args()
BIN = os.path.abspath(args.bin)
UNIT = os.path.abspath(os.path.join(args.build, "tests", "unit_tests", "unit_tests"))
FOLDER = "src/checkpoint_signer"
SOURCE, BYTES, LOGIC, API = (f"{FOLDER}/{name}" for name in ("contract.teal", "contract.h", "signer.cpp", "api.cpp"))
CLASS, NODE, RPC_SERVER = "src/checkpoints/signed_checkpoints.cpp", "src/cryptonote_core/cryptonote_core.cpp", "src/rpc/core_rpc_server.cpp"
SPECIFICATION = "docs/SIGNED_CHECKPOINTS.md", "66ae3fe9a0075ee13327d1d2208e88f66591a01c205c2f4c30bdcd5012cbaaad"
UNIT_TESTS = "checkpoint_signer*:signed_checkpoints*"
UNIT_FILES = LOGIC, API, BYTES, f"{FOLDER}/algorand.cpp", CLASS, "tests/unit_tests/checkpoint_signer.cpp", "tests/unit_tests/signed_checkpoints.cpp"
# file: what the commit puts there, once
CHANGES = {
    LOGIC: (
        "    if (fresh && m_read >= m_my_turn && m_state->latest.height < round && info.synchronized)\n",
        "        record.signatures.size() != 1 || record.signatures.begin()->second != key.sign(record.body.to_blob()))\n",
    ),
    API: ("        if (states[i].latest == states[j].latest && states[i].before == states[j].before)\n",),
    CLASS: ("  bool signed_checkpoints::has_valid_signatures(const checkpoint_record &record, std::string &reason) const\n",),
    NODE: ("    if (!signer_lists.empty() && !m_blockchain_storage.get_db().is_read_only())\n",),
    RPC_SERVER: ("    if (!checkpoints.has_valid_signatures(record, reason))\n",),
}
P2P, RPC, API_PORT = 28500, 28540, 28600  # first ports: one of the first two per node, three of the last per signer
MINER = "2BwZrhenZr64886T7196doS9GPMzexD9gXpsZJDwVjeRVdFCSoHnv7KPbBeGpzJBzHRCAs9UxqeoyFQMYbqSWYTfJHDQ7xP"
TURN = 400  # milliseconds, instead of ten seconds
ALGO, FEE = 1_000_000, 1000
ENV = {**os.environ, "LANG": "en"}
OPEN = urllib.request.build_opener(urllib.request.ProxyHandler({}))
results, nodes, signers, doors = [], [], [], []


def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))
    return ok


def text(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return plain(f.read())


def plain(said):
    return re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", said)


def until(test, seconds):
    end = time.monotonic() + seconds
    while not (found := test()) and time.monotonic() < end:
        time.sleep(0.1)
    return found


def body(block, prev, signer_list=1):
    """The 90 bytes that are signed; both blocks are (height, hash)."""
    return b"OMBRNOT1" + bytes([signer_list, 3]) + b"".join(h.to_bytes(8, "little") + bytes.fromhex(i) for h, i in (block, prev))


def record(message, *signatures):
    return (message + bytes([len(signatures)]) + b"".join(bytes([i]) + s for i, s in signatures)).hex()


class Node:
    def __init__(self, name):
        self.name, self.dir, self.log = name, f"{TMP}/{name}", f"{TMP}/{name}.txt"
        self.p2p, self.port, self.proc = P2P + len(nodes), RPC + len(nodes), None
        nodes.append(self)

    def start(self, *options, to=()):
        """Starts ombred. It connects to these nodes only; others may connect to it, unless it is --offline."""
        command = [f"{BIN}/ombred", "--regtest", "--keep-fakechain", "--fixed-difficulty", "1", "--data-dir", self.dir]
        command += ["--p2p-bind-ip", "127.0.0.1", "--p2p-bind-port", str(self.p2p), "--rpc-bind-port", str(self.port)]
        command += ["--no-zmq", "--no-igd", "--allow-local-ip", "--hide-my-port", "--non-interactive", "--keep-alt-blocks"]
        command += ["--log-level", "0,checkpoints:INFO", "--max-connections-per-ip", "50"]
        for node in to:
            command += ["--add-exclusive-node", f"127.0.0.1:{node.p2p}"]
        if not to:
            command += ["--out-peers", "0"]
        with open(self.log, "a") as f:
            self.proc = subprocess.Popen([*command, *options], stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, env=ENV)

        def answers():
            if self.proc.poll() is not None:
                raise RuntimeError(f"{self.name} stopped with exit code {self.proc.returncode}: {text(self.log)[-300:]}")
            try:
                return self.info()
            except OSError:
                return None

        if not until(answers, 120):
            raise RuntimeError(f"no RPC answer from {self.name} within 120 s")
        return self

    def rpc(self, method, **params):
        data = json.dumps({"jsonrpc": "2.0", "id": "0", "method": method, "params": params}).encode()
        with OPEN.open(f"http://127.0.0.1:{self.port}/json_rpc", data, timeout=120) as answer:
            r = json.load(answer)
        if "error" in r:
            raise RuntimeError(r["error"]["message"])
        return r["result"]

    def error(self, method, **params):
        try:
            return f"no error: {self.rpc(method, **params)}"
        except RuntimeError as e:
            return str(e)

    def info(self):
        return self.rpc("get_info")

    def block(self, height):
        return height, self.rpc("get_block_header_by_height", height=height)["block_header"]["hash"]

    def checkpoint(self):
        """Heights of the last final checkpoint and of the pending one."""
        info = self.info()
        return info["checkpoint_height"], info["checkpoint_pending"]

    def signatures(self):
        """Who has signed the last final checkpoint, as far as this node knows."""
        blob = bytes.fromhex(self.rpc("get_checkpoint")["record"])
        return [blob[i] for i in range(91, len(blob), 65)]

    def mine(self, blocks):
        self.rpc("generateblocks", amount_of_blocks=blocks, wallet_address=MINER)
        return self

    def connections(self):
        return len(self.rpc("get_connections").get("connections", []))

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=120)
        return self


class Signer:
    """One of the five, with his node, his three API operators and his files."""

    def __init__(self, number):
        self.number, self.key, self.proc = number, KEYS[number], None
        self.node, self.log = Node(f"node-{number}"), f"{TMP}/signer-{number}.txt"
        self.file = f"{TMP}/signer-{number}.key"
        with open(os.open(self.file, os.O_CREAT | os.O_WRONLY, 0o600), "w") as f:
            f.write(self.key.seed.hex() + "\n")
        # the three want a key in a header, a path, and nothing
        ports = [API_PORT + 3 * number + i for i in range(3)]
        header = ("X-Algo-API-Token", f"secret-{number}")
        self.doors = [Operator(CHAIN, ports[0], header=header), Operator(CHAIN, ports[1], prefix="/algorand/native"), Operator(CHAIN, ports[2])]
        doors.extend(self.doors)
        signers.append(self)

    def options(self, *lists):
        given = [f"--daemon-address=127.0.0.1:{self.node.port}", "--regtest", f"--key-file={self.file}"]
        return [*given, *(f"--algorand-api={d.url}" for d in self.doors), *(f"--test-signer-list={one}" for one in lists)]

    def do(self, command, *options, lists=()):
        """Runs a command that ends by itself; its exit code and what it says."""
        return program(command, *self.options(*lists), *options)

    def start(self, *lists):
        options = [*self.options(*lists), f"--test-turn={TURN}"]
        if self.number == 2:  # he has them in a file
            with open(f"{TMP}/signer.conf", "w") as f:
                f.write("# a signer\n" + "".join(o[2:].replace("=", " = ", 1) + "\n" for o in options).replace("regtest\n", "regtest = 1\n"))
            options = [f"--config-file={TMP}/signer.conf"]
        with open(self.log, "a") as f:
            command = [f"{BIN}/ombre-checkpoint-signer", "run", *options]
            self.proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, env=ENV)
        return self

    def stop(self):
        """The exit code after SIGTERM."""
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
        return self.proc.wait(timeout=60) if self.proc else None

    def signed(self):
        """What the file beside his key holds: the height that he has signed last."""
        path = self.file + ".signed"
        return int.from_bytes(bytes.fromhex(text(path))[10:18], "little") if os.path.exists(path) else 0


def program(*options, env=ENV):
    command = [f"{BIN}/ombre-checkpoint-signer", *options]
    r = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120, env=env)
    return r.returncode, plain(r.stdout + r.stderr)


def tests(name, sources):
    if not os.path.isfile(UNIT):
        return check(name, False, f"{UNIT} not found: build it first")
    if os.path.getmtime(UNIT) < max(map(os.path.getmtime, sources)):
        return check(name, False, f"{UNIT} is older than the source files: build it again")
    os.makedirs(f"{TMP}/tests/data")
    r = subprocess.run(
        [UNIT, f"--data-dir={TMP}/tests/data", f"--gtest_filter={UNIT_TESTS}"],
        cwd=f"{TMP}/tests",
        env={**os.environ, "HOME": f"{TMP}/tests", "TMPDIR": f"{TMP}/tests"},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=900,
    )
    found = set(re.findall(r"\[       OK \] (\S+)", r.stdout))
    failed = re.findall(r"\[  FAILED  \] (\w+\.\w+)", r.stdout)
    return check(name, r.returncode == 0 and found and not failed, f"{len(found)} tests, exit code {r.returncode}")


def contract_rules():
    """The contract by itself, in the machine of algorand.py."""
    strangers, state, costs = [Key(bytes([i + 50]) * 32) for i in range(2)], {}, []

    def call(key, app_id, *arguments, **fields):
        trial = dict(state)
        costs.append(run(CODE, {"snd": key.public, "apaa": arguments, **fields}, app_id, trial))
        state.update(trial)

    def refused(key, app_id, *arguments, **fields):
        before = dict(state)
        try:
            call(key, app_id, *arguments, **fields)
        except Refused as e:
            return state == before and str(e)
        return False

    def vote(i, prev, height, block):
        call(KEYS[i], 1, VOTE, prev, height.to_bytes(8), block, apid=1)

    def latest():
        return int.from_bytes(state[b"latest"][:8]), state[b"latest"][8:40], int.from_bytes(state[b"latest"][40:48]), state[b"latest"][48:]

    start, a, b, c = (bytes([i]) * 32 for i in (0x33, 0xAA, 0xBB, 0xCC))
    keys = b"".join(k.public for k in KEYS[:5])
    wrong = (bytes(7), start, keys), (bytes(8), start[1:], keys), (bytes(8), start, keys[1:]), (bytes(8), start, keys + bytes(32)), (bytes(8), start), (bytes(8), start, keys, b"")
    ok = all(refused(strangers[0], 0, CREATE, *rest) for rest in wrong) and refused(strangers[0], 0, VOTE, bytes(8), start, keys)
    call(strangers[0], 0, CREATE, bytes(8), start, keys)
    check("contract: it starts with a block and five signers, and with nothing else", ok and latest() == (0, start, 0, bytes(32)))
    said = [refused(strangers[0], 1, *rest, apid=1) for rest in ((CREATE, bytes(8), a, keys), (VOTE, start, (5).to_bytes(8), a), (), (b"",))]
    check("contract: neither its creator nor anybody else can vote or start it again", all(said), "; ".join(map(str, said)))
    said = [refused(KEYS[0], 1, VOTE, start, (5).to_bytes(8), a, apid=1, apan=kind) for kind in (1, 2, 4, 5)]
    check("contract: nobody can join, leave, update or delete it, not even a signer", all(said))
    five = (5).to_bytes(8)
    wrong = (start, five[1:], a), (start, five, a[1:]), (start, five, a + b"\0"), (start, five[1:], a + b"\0"), (start, five), (start, five, a, b"")
    ok = all(refused(KEYS[4], 1, VOTE, *rest, apid=1) for rest in wrong) and refused(KEYS[4], 1, CREATE, start, five, a, apid=1)
    check("contract: a vote has three parts of the right size", ok)
    vote(0, start, 5, a), vote(1, start, 5, b), vote(2, start, 5, a), vote(3, start, 5, b)
    ok = latest()[0] == 0 and refused(KEYS[4], 1, VOTE, a, five, a, apid=1) and refused(KEYS[4], 1, VOTE, start, bytes(8), a, apid=1)
    check("contract: two votes against two settle nothing, and a vote must follow the last decision", ok)
    vote(0, start, 10, c), vote(1, start, 10, c), vote(3, start, 10, c)
    ok = latest() == (10, c, 0, start) and all(state[b"%d" % i][32:] == bytes(40) for i in range(5))
    check("contract: signers may change their votes; three equal ones settle the height, and all votes are gone", ok)
    ok = refused(KEYS[4], 1, VOTE, start, (15).to_bytes(8), a, apid=1) and refused(KEYS[4], 1, VOTE, c, (10).to_bytes(8), a, apid=1)
    vote(4, c, 11, a)
    check("contract: an old vote comes too late, and a decision stays", ok and latest()[0] == 10)
    check("contract: every call stays within its budget of 700", max(costs) <= 700, f"at most {max(costs)}")


def certificates():
    """HTTPS: only a certificate for this host, from somebody whom the system trusts."""
    if not shutil.which("openssl"):
        return print("      (openssl is not installed, so no certificates are tried)")
    folder = f"{TMP}/tls"
    os.mkdir(folder)

    def openssl(*options):
        subprocess.run(["openssl", *options], cwd=folder, check=True, capture_output=True, timeout=60)

    new = "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes"
    openssl("req", "-x509", *new, "-keyout", "ca.key", "-out", "ca.pem", "-days", "2", "-subj", "/CN=test")
    servers = []
    for i, host in enumerate(("localhost", "localhost", "other.example")):
        openssl("req", *new, "-keyout", f"{i}.key", "-out", f"{i}.csr", "-subj", f"/CN={host}")
        with open(f"{folder}/{i}.ext", "w") as f:
            f.write(f"subjectAltName=DNS:{host}\n")
        openssl("x509", "-req", "-in", f"{i}.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial", "-out", f"{i}.pem", "-days", "2", "-extfile", f"{i}.ext")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(f"{folder}/{i}.pem", f"{folder}/{i}.key")
        server = Operator(CHAIN, API_PORT + 20 + i)
        server.server.socket = context.wrap_socket(server.server.socket, server_side=True, do_handshake_on_connect=False)
        servers.append(server)
        doors.append(server)
    options = "status", "--regtest", f"--key-file={signers[0].file}", "--daemon-address=127.0.0.1:1", f"--test-signer-list=1:0:1001:3:{PUBLIC}"
    options += tuple(f"--algorand-api=https://localhost:{s.port}" for s in servers)
    _, said = program(*options, env={**ENV, "SSL_CERT_FILE": f"{folder}/ca.pem"})
    ok = "ALGO, " in said and "API localhost:28622: no answer" in said and said.count("no answer") == 1 and "certificate verify failed" in said
    check("https: a certificate for another host is refused, and two good ones are enough", ok, said[-300:] if not ok else "")
    asked = [list(s.asked) for s in servers]
    _, said = program(*options, env={**ENV, "SSL_CERT_FILE": "/dev/null", "SSL_CERT_DIR": folder})
    ok = "ALGO, " not in said and said.count("no answer") == 3 and [s.asked for s in servers] == asked
    check("https: so are all of them if the system does not know who has signed them", ok, said[-300:] if not ok else "")


if not os.path.isfile(SOURCE):
    sys.exit(f"{SOURCE} not found: run this from the Ombre source folder")
TMP = tempfile.mkdtemp(prefix="ombre-3.23-")
KEYS = [Key(bytes([i + 1]) * 32) for i in range(6)]
PUBLIC = ",".join(k.public.hex() for k in KEYS[:5])
CODE, METHODS = assemble(text(SOURCE))
VOTE, CREATE = (next((v for k, v in METHODS.items() if k.startswith(name)), b"") for name in ("vote(", "create("))
CHAIN = Chain(seconds=0.3)
ROUND = 11  # seconds: a node takes no more than six new checkpoints of a signer within a minute


def go_on(miner, everybody):
    """Five more blocks. Waits until all nodes hold the next checkpoint with three signatures; says how long that took, or nothing."""
    global last_round
    time.sleep(max(0, last_round + ROUND - time.monotonic()))
    last_round = began = time.monotonic()
    height = (miner.mine(5).info()["height"] - 6) // 5 * 5
    done = until(lambda: all(n.checkpoint() == (height, 0) and len(n.signatures()) >= 3 for n in everybody), 60)
    return done and f"{time.monotonic() - began:.1f} s"


last_round = 0.0
try:
    # 1. Source
    problems = [
        f"{path}: {n} times instead of once: {s.strip()[:50]!r}"
        for path, wanted in CHANGES.items()
        for s in wanted
        if (n := text(path).count(s)) != 1
    ]
    check(f"source: the {len(CHANGES)} files that matter most are as they should be", not problems, "; ".join(problems[:3]))
    with open(SPECIFICATION[0], "rb") as f:
        check("the specification is the frozen one", hashlib.sha256(f.read()).hexdigest() == SPECIFICATION[1])
    said = text(BYTES)
    ok = "".join(re.findall(r'^    "([0-9a-f]+)";?$', said, re.M)) == CODE.hex() and f'CLEAR_PROGRAM[] = "{CLEAR.hex()}"' in said
    check("the program holds exactly the contract that contract.teal describes", ok, f"{len(CODE)} bytes")
    ok = [sha(name.encode())[:4] == first for name, first in METHODS.items()] == [True, True] and VOTE and CREATE
    check("the names of its two methods are the ones of Algorand's standard", ok, ", ".join(METHODS))
    built = [f"{BIN}/{name}" for name in ("ombred", "ombre-checkpoint-signer")]
    ok = all(os.path.isfile(b) and os.path.getmtime(b) > max(map(os.path.getmtime, files)) for b, files in zip(built, ((CLASS, NODE, RPC_SERVER), (LOGIC, API, BYTES))))
    check("ombred and ombre-checkpoint-signer are built, after the last change to these files", ok, BIN)

    # 2. The unit tests
    tests("the unit tests of this commit pass", UNIT_FILES)

    # 3. The contract by itself
    contract_rules()

    # 4. Options and files
    for i in range(5):
        Signer(i)
        CHAIN.fund(KEYS[i].public, 20 * ALGO)
    first = signers[0]
    code, said = program()
    ok = code == 1 and "create-contract" in said and program("--version")[1].startswith("Ombre '")
    check("without a command, the program explains itself", ok)
    path = f"{TMP}/new.key"
    code, said = program("new-key", "--key-file", path)
    seed, mode = bytes.fromhex(text(path)), stat.S_IMODE(os.stat(path).st_mode)
    key = Key(seed)
    ok = code == 0 and mode == 0o600 and key.public.hex() in said and address(key.public) in said and seed.hex() not in said
    check("new-key makes a key that only its owner can read, and shows what belongs to it", ok, oct(mode))
    code, said = program("new-key", "--key-file", path)
    check("it never writes over another one", code == 1 and "is there already" in said and bytes.fromhex(text(path)) == seed, said.strip())
    os.chmod(path, 0o640)
    code, said = program("status", "--key-file", path)
    check("a key that others can read is refused", code == 1 and "others may read" in said, said.strip()[:80])
    good = ["--key-file", first.file, "--regtest"]
    apis = [f"--algorand-api=http://127.0.0.1:{API_PORT + 40 + i}" for i in range(3)]
    cases = (
        (["run", *good, *apis[:2]], "it takes three --algorand-api, and there are 2"),
        (["run", *good, *apis[:2], apis[0]], "is there twice"),
        (["run", *good, *apis[:2], "--algorand-api=http://algorand.example"], "for a node on this machine only"),
        (["run", "--key-file", first.file, *apis, f"--test-signer-list=1:0:1:3:{PUBLIC}"], "work with --regtest only"),
        (["run", *good, *apis], "this key is in no signer list"),
        (["run", *good, *apis, "--test-signer-list=1:0:1:3:abc"], "wrong format of --test-signer-list"),
        (["run", *good, "--testnet", *apis], "contradict each other"),
        (["run", *good, *apis, "--daemon-address", "127.0.0.1"], "needs a host and a port"),
        (["run", "--key-file", BYTES, "--regtest", *apis], "others may read" if os.stat(BYTES).st_mode & 0o77 else "does not hold a key"),
        (["vote", *good, *apis], "there is no command vote"),
    )
    wrong = [f"{options[0]}: {said.strip()[:90]}" for options, reason in cases if (code := program(*options))[0] != 1 or reason not in (said := code[1])]
    check(f"{len(cases)} wrong command lines are refused, each with its reason", not wrong, "; ".join(wrong))
    code, said = program("status", "--testnet", "--key-file", first.file, "--daemon-address=127.0.0.1:1", *(f"--algorand-api={d.url}" for d in first.doors))
    ok = code == 1 and said.count("it belongs to another network, ombre-private-v1") == 3 and "Algorand network" not in said
    check("operators of another Algorand network are refused", ok, said[-300:] if not ok else "")
    certificates()

    # 5. ombred and wrong signatures. The decision is a good one, but it must not count when it comes with a wrong signature.
    node = first.node.start("--offline", "--checkpoint-signer", "--test-signer-list", f"1:0:4711:3:{PUBLIC}").mine(20)
    message = body(node.block(10), node.block(0))
    good, spoiled = KEYS[0].sign(message), bytearray(KEYS[1].sign(message))
    spoiled[40] ^= 1
    said = [node.error("submit_checkpoint", record=record(message, *s)) for s in (((0, KEYS[1].sign(message)),), ((0, good), (1, bytes(spoiled))), ((0, good), (9, good)))]
    ok = [s.partition(": ")[2] for s in said] == ["the signature of signer 0 is wrong", "the signature of signer 1 is wrong", "there is no signer 9"]
    ok = ok and all(s.startswith("Wrong signature") for s in said) and node.checkpoint() == (0, 0)
    check("ombred: a decision with a wrong signature is refused as a whole, and changes nothing", ok, f"{said}, {node.checkpoint()}")
    answer = node.rpc("submit_checkpoint", record=record(message, (0, good)))
    ok = (answer["state"], answer["signatures"]) == ("final", 1) and node.checkpoint() == (10, 0) and node.signatures() == [0]
    check("ombred: with the right one it counts, as before", ok, answer["state"])
    node.stop()
    shutil.rmtree(node.dir)

    # 6. The contract, and five signers with their nodes. The first node mines; `plain` belongs to nobody.
    node.start("--offline")
    code, said = first.do("create-contract", "--signers", ",".join(k.public.hex() for k in KEYS[:4]))
    ok = code == 1 and "five different public keys" in said
    code, said = first.do("create-contract", "--signers", PUBLIC, "--start-height", "5")
    ok = ok and code == 1 and "only start with the first block" in said
    CHAIN.fund(KEYS[0].public, -20 * ALGO + 400_000)
    code, said = first.do("create-contract", "--signers", PUBLIC)
    ok = ok and code == 1 and "below min" in said and "needs 0.501 ALGO" in said and not CHAIN.state["apps"]
    check("create-contract wants five signers, a block that is final, and money", ok, said.strip()[-120:] if not ok else "")
    CHAIN.fund(KEYS[0].public, 20 * ALGO)
    CHAIN.fund(KEYS[5].public, ALGO)
    code, said = first.do("create-contract", "--signers", PUBLIC)
    found = re.search(r"Signer list 1: (1:0:(\d+):3:\S+)", said)
    LIST, APP = (found[1], int(found[2])) if found else ("", 0)
    app = CHAIN.state["apps"].get(APP, {})
    ok = code == 0 and app and (app["approval"], app["clear"]) == (CODE, CLEAR) and LIST.endswith(PUBLIC)
    ok = ok and app["state"][b"latest"] == bytes(8) + bytes.fromhex(node.block(0)[1]) + bytes(40)
    check("then it creates the contract, which starts with the first block", ok, f"app ID {APP}")
    node.stop()

    everybody = [s.node for s in signers] + [plain_node := Node("plain")]
    for i, n in enumerate(everybody):
        n.start("--test-signer-list", LIST, *(["--checkpoint-signer"] if n is not plain_node else []), to=everybody[max(0, i - 2) : i])
    ok = until(lambda: all(n.connections() >= 2 for n in everybody), 60)
    first.node.mine(5)
    ok = ok and until(lambda: all(n.info()["height"] == 6 and n.info()["synchronized"] for n in everybody), 60)
    check("six nodes are connected, and five of them belong to a signer", ok, [n.connections() for n in everybody])
    balances = [CHAIN.state["accounts"][k.public] for k in KEYS[:5]]
    CHAIN.costs.clear()
    for s in signers:
        s.start(LIST)
    took = [go_on(first.node, everybody) for _ in range(5)]
    check("they settle five heights, each signed by three or more on all nodes", all(took), f"checkpoint {[n.checkpoint()[0] for n in everybody]}, {took}")
    time.sleep(1)
    paid = [(b - CHAIN.state["accounts"][k.public]) // FEE for b, k in zip(balances, KEYS)]
    ok = sum(paid) == len(CHAIN.costs) and 15 <= sum(paid) <= 17 and min(paid) >= 2
    check("three votes for each height are enough, and everybody pays his share", ok, f"votes {paid}, dearest {max(CHAIN.costs)} of 700")
    said = plain_node.rpc("get_checkpoint")
    latest = CHAIN.app(APP)[b"latest"]
    ok = said["app_id"] == APP and said["checkpoint_hash"] == latest[8:40].hex() == plain_node.block(25)[1] and [s.signed() for s in signers] == [25] * 5
    check("the contract, the nodes and the signers' files name the same block", ok, f"height {int.from_bytes(latest[:8])}")
    asked = max(len(d.asked) for d in doors)
    code, said = signers[1].do("status", lists=[LIST])
    wanted = f"Contract {APP}: last decision at height 25", "this is signer 1", "checkpoint 25 is final", "Signed last", "ombre-private-v1, last block"
    ok = code == 0 and all(w in said for w in wanted)
    check("status shows all this, and ends with 0 if nothing is wrong", ok, said[-300:] if not ok else f"{asked} requests to an operator so far")

    # 7. For four signers, one operator is a bad one now. Everything goes on.
    def lie(path, code, said):
        """Another decision than the real one, at a higher height; and a network that is always busy."""
        said = json.loads(json.dumps(said))
        for value in said.get("params", {}).get("global-state", []):
            if value["key"] == b64(b"latest"):
                value["value"]["bytes"] = b64(b"".join(h.to_bytes(8) + block * 32 for h, block in ((4000, b"\xaa"), (3995, b"\x33"))))
        return code, {**said, "last-round": 1, "min-fee": 10**9} if "last-round" in said else said

    signers[0].doors[0].change = lie
    signers[1].doors[1].down = True
    signers[2].doors[2].slow = True
    signers[3].doors[0].behind = 20
    signers[4].doors[1].raw = b'{"id":' + b"[" * 200_000
    signers[0].doors[1].chunked = signers[4].doors[2].chunked = True
    asked = [len(d.asked) for d in signers[1].doors]
    balances = [CHAIN.state["accounts"][k.public] for k in KEYS[:5]]
    took = [go_on(first.node, everybody) for _ in range(3)]
    time.sleep(1)
    paid = [(b - CHAIN.state["accounts"][k.public]) // FEE for b, k in zip(balances, KEYS)]
    check("one operator lies, one is down, one never finishes, one lags behind, one talks nonsense: all goes on", all(took), f"{took}")
    check("and nobody pays more because of the one who asks for it", sum(paid) <= 15, f"votes {paid}")
    ok = until(lambda: all(s.signed() == 40 for s in signers), 60)
    ok = ok and "no answer" in text(signers[1].log) and "not contract" in text(signers[4].log)
    check("all five have signed, and their logs name the operators", ok, [s.signed() for s in signers])
    asked = [len(d.asked) - before for d, before in zip(signers[1].doors, asked)]
    check("the one who is down is left alone for a while", asked[1] <= 2 < min(asked[0], asked[2]), f"requests {asked}")

    # Two bad ones are too many: this signer does nothing, but he does nothing wrong either
    signers[0].doors[1].change = lambda path, code, said: (code, {**said, "id": 1})
    before = len(CHAIN.costs)
    took = go_on(first.node, everybody)
    ok = took and signers[0].signed() == 40 and len(CHAIN.costs) - before <= 4
    ok = ok and until(lambda: "No two Algorand APIs show the same state" in text(signers[0].log), 10)
    check("a signer with two bad operators does nothing, and the other four go on", ok, f"he has signed up to {signers[0].signed()}, the others {[s.signed() for s in signers[1:]]}")
    for s in signers:
        for d in s.doors:
            d.change, d.raw, d.behind, d.down, d.slow = None, None, 0, False, False

    # Two stolen keys vote for a block that does not exist
    def steal(key, height, block):
        prev = CHAIN.app(APP)[b"latest"][8:40]
        fields = {"type": "appl", "apid": APP, "fee": FEE, "fv": CHAIN.round - 5, "lv": CHAIN.round + 50, "gen": CHAIN.id, "gh": CHAIN.hash}
        return CHAIN.send(signed(key, apaa=[VOTE, prev, height.to_bytes(8), block], **fields))

    for s in signers[3:]:
        s.stop()
    for k in KEYS[3:5]:
        steal(k, 50, b"\x66" * 32)
    down, big = signers[1].doors[1:]  # the first one is back, but has a pause
    big.change = lambda path, code, said: (code, b" " * 2_000_000 + json.dumps(said).encode())
    before = len(down.asked)
    took = go_on(first.node, everybody)
    ok = took and first.node.block(50)[1] == CHAIN.app(APP)[b"latest"][8:40].hex()
    check("two stolen keys settle nothing against three honest signers", ok, took)
    ok = f"API 127.0.0.1:{big.port}: no answer" in text(signers[1].log) and len(down.asked) > before
    check("an answer of 2 MB is not taken, and then the one with a pause is asked again", ok, f"{len(down.asked) - before} requests")
    big.change = None
    try:
        steal(KEYS[5], 100, b"\x66" * 32)
        ok = False
    except Refused as e:
        ok = "assert failed" in str(e)
    check("and a key that is not in the list cannot even vote", ok)

    # Three stolen keys do settle, as the specification says. Then the honest signers wait.
    for s in signers[:3]:
        s.stop()
    alarm = 5000, b"\x77" * 32
    saved = CHAIN.app(APP)[b"latest"]
    for k in KEYS[2:5]:
        steal(k, *alarm)
    until(lambda: CHAIN.app(APP)[b"latest"][:8] == alarm[0].to_bytes(8), 10)
    before = first.signed()
    first.start(LIST)
    ok = until(lambda: first.node.checkpoint() == (50, 5000), 30)
    time.sleep(2)
    ok = ok and first.signed() == before and "does not have on its main chain yet" in text(first.log) and plain_node.checkpoint() == (50, 0)
    check("a false decision of three stolen keys is pending for the signer's own node, and he does not sign it", ok, first.node.checkpoint())
    code = first.stop()
    check("SIGTERM ends a signer with exit code 0", code == 0 and text(first.log).rstrip().endswith("Stopped"), code)
    CHAIN.next["apps"][APP]["state"][b"latest"] = saved  # as if that had not happened
    CHAIN.block()
    first.node.stop().start("--test-signer-list", LIST, "--checkpoint-signer", to=[signers[1].node, signers[2].node])
    until(lambda: first.node.info()["synchronized"] and first.node.connections() >= 2, 60)

    # After a restart everything goes on where it was, unless somebody has touched the file
    for s in signers:
        s.start(LIST)
    took = go_on(first.node, everybody)
    check("after a restart of all signers and one node, the next height is settled", took, f"{took}, checkpoint {first.node.checkpoint()[0]}")
    last = signers[4]
    last.stop()
    path = last.file + ".signed"
    held = text(path)
    with open(path, "w") as f:
        f.write(held[:20] + ("1" if held[20] == "0" else "0") + held[21:])
    ok = last.start(LIST).proc.wait(timeout=60) == 1 and "is damaged, or belongs to another key" in text(last.log)
    check("a signer whose file is damaged does not start", ok)
    with open(path, "w") as f:
        f.write(held)

    # An account that cannot pay, and one that somebody has taken over
    CHAIN.fund(last.key.public, 100_500 - CHAIN.state["accounts"][last.key.public])
    code, said = last.do("status", lists=[LIST])
    ok = code == 1 and "has 0.100 ALGO, and 0.100 ALGO of it must stay there" in said
    CHAIN.next["rekeyed"][last.key.public] = KEYS[5].public
    CHAIN.block()
    code, said = last.do("status", lists=[LIST])
    check("status says when a signer has no money, or his account has another key", ok and code == 1 and "Another key signs for the Algorand account" in said)
    last.start(LIST)
    took = go_on(first.node, everybody)
    ok = took and until(lambda: last.signed() == first.node.checkpoint()[0], 30)
    check("he can still sign what the others settle, for which he needs no money", ok, f"{took}, {last.signed()}")

    # 8. The next list: another contract, with the same people in another order, from the next height but one
    top = first.node.info()["height"] - 1
    final = first.node.checkpoint()[0]
    from_height = top + 5
    code, said = first.do("create-contract", "--signers", ",".join(k.public.hex() for k in KEYS[4::-1]), lists=[LIST])
    found = re.search(r"Signer list 2: 2:FIRST_HEIGHT:(\d+):3:(\S+)", said)
    ok = code == 0 and found and CHAIN.app(int(found[1]))[b"latest"][:40] == final.to_bytes(8) + bytes.fromhex(first.node.block(final)[1])
    check("a contract for the next list starts at the last final checkpoint", ok, f"height {final}")
    LISTS = [LIST, f"2:{from_height}:{found[1]}:3:{found[2]}"]
    for s in signers:
        s.stop()
    for n in everybody:
        n.stop()
    for i, n in enumerate(everybody):
        options = [x for one in LISTS for x in ("--test-signer-list", one)]
        n.start(*options, *(["--checkpoint-signer"] if n is not plain_node else []), to=everybody[max(0, i - 2) : i])
    ok = until(lambda: all(n.connections() >= 2 and n.checkpoint() == (final, 0) for n in everybody), 60)
    for s in signers[:4]:
        s.start(*LISTS)
    ok = ok and all([go_on(first.node, everybody), go_on(first.node, everybody)])
    said = plain_node.rpc("get_checkpoint")
    blob = bytes.fromhex(said["record"])
    ok = ok and said["app_id"] == int(found[1]) and blob[8] == 2 and int.from_bytes(blob[10:18], "little") >= from_height
    check("the signers go over to it, and all nodes follow", ok, f"list {blob[8]}, checkpoint {plain_node.checkpoint()[0]}, old contract at {int.from_bytes(CHAIN.app(APP)[b'latest'][:8])}")
    alarms = sum(text(n.log).count("CHECKPOINT ALARM") for n in everybody)
    bans = sum(len(n.rpc("get_bans").get("bans", [])) for n in everybody)
    ok = alarms == bans == 0 and not any(re.search(r"Unexpected|does not sign", text(s.log)) for s in signers)
    check("nobody has raised an alarm or blocked an honest node", ok, f"{alarms} alarms, {bans} blocked")
except Exception as e:
    check("test run completed", False, f"{type(e).__name__}: {e}, line {e.__traceback__.tb_lineno}")
finally:
    for one in signers + nodes:
        try:
            one.stop()
        except subprocess.TimeoutExpired:
            one.proc.kill()
    CHAIN.stopped.set()
    for door in doors:
        door.close()

failed = results.count(False)
if failed:
    print(f"\n{failed} of {len(results)} checks FAILED. Logs kept in {TMP}")
    sys.exit(1)
shutil.rmtree(TMP, ignore_errors=True)
print(f"\nALL {len(results)} CHECKS PASSED")
