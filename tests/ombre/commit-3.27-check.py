#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.27 check. Standard library only; needs Python 3.15 or newer.
# Commit 3.27 brings the second version of the contract that counts the signers' votes, for every signer list after
# testnet's first one: it refuses a vote that it has already, and a decision takes two signers without a bond. ombred asks
# the same of the signatures. docs/SIGNED_CHECKPOINTS.md specifies this. The check:
#   1. source: the changes are in place, both contracts' bytes belong to their sources, the documents name the same words;
#   2. the unit tests and the core tests of the commit pass;
#   3. the second contract by itself: who may vote for what, and which votes decide;
#   4. testnet's contract, with the first version under its own ID: five signers go on with it. What it costs a signer when
#      API operators hide his vote, with the first version and with the second;
#   5. create-contract for a list with bonds, and contracts that do not belong to the list;
#   6. one signer without a bond and two from outside who hold their coins: that is no decision for the contract, and no
#      checkpoint for ombred. With one more without a bond it is, and all nodes get all five signatures;
#   7. the signers from outside keep quiet, and somebody signs for every new block with a stolen key: the checkpoints go on.
# Everything runs on 127.0.0.1 with private chains. The signers' keys are public, and the wallets are new ones. It takes
# about four minutes.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.27-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.27-check.py build/release/bin)
# --build FOLDER is the test build folder that holds unit_tests and core_tests (default build/tests).
import sys

if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
sys.dont_write_bytecode = True
import argparse, base64, hashlib, itertools, json, os, re, shutil, subprocess, tempfile, time
import urllib.request
from algorand import CLEAR, Chain, Key, Operator, Refused, assemble, b64, programs, run, sha

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs")
p.add_argument("--build", default="build/tests", help="test build folder (default build/tests)")
args = p.parse_args()
BIN = os.path.abspath(args.bin)
UNIT, CORE = (os.path.abspath(os.path.join(args.build, "tests", name, name)) for name in ("unit_tests", "core_tests"))
FOLDER = "src/checkpoint_signer"
SOURCE, FIRST_SOURCE, BYTES = (f"{FOLDER}/{name}" for name in ("contract.teal", "contract-1.teal", "contract.h"))
ANSWERS, PROGRAM, LOGIC = (f"{FOLDER}/{name}.cpp" for name in ("algorand", "checkpoint_signer", "signer"))
LISTS, CHAIN = "src/checkpoints/signed_checkpoints.cpp", "src/cryptonote_core/blockchain.cpp"
UNIT_TESTS = "checkpoint_signer*:signed_checkpoints*:bonds_test*"
CORE_TESTS = "sign*"  # signed_checkpoint_... and signer_bond_...
UNIT_FILES = LISTS, ANSWERS, BYTES, LOGIC, "tests/unit_tests/checkpoint_signer.cpp", "tests/unit_tests/signed_checkpoints.cpp"
CORE_FILES = LISTS, CHAIN, "tests/core_tests/signed_checkpoints.cpp"
TESTNET = 782320480  # the contract of testnet's first list, and the only one of the first version
TESTNET_CODE = "ee6576b233b301e5a9c3129712fccfbad2c3b331f96289db71260ae851343ed6"  # SHA-256 of its program on Algorand
# file: what the commit puts there, once
CHANGES = {
    ANSWERS: ("    return app_id == FIRST_CONTRACT ? 1 : 2;\n", "      if (version != 1 && signer[KEY_SIZE] != (exempt ? 1 : 0))\n"),
    PROGRAM: ("    const transaction tx = make_contract(all.key, params, start, list);\n",),
    LISTS: (
        "    return signatures.size() >= threshold && (bonds.empty() || count_exempt(signatures) >= LEAST_EXEMPT);\n",
        "    const bool enough = list->is_enough(all);\n",
        "      return add_more(last_one->second, record, *list, now);\n",
    ),
    CHAIN: ("    m_signed_checkpoints.accept(*claim);\n", "  if (list->is_enough(good))\n"),
}
SPECIFICATION, GUIDE, CHECKLIST = "docs/SIGNED_CHECKPOINTS.md", "docs/CHECKPOINT_SIGNER.md", "docs/RELEASE_CHECKLIST.md"
# what the documents must name, as the programs do it
NAMED = {
    SPECIFICATION: ("contract.teal", "contract-1.teal", str(TESTNET), "`vote(prev_hash, height, hash)`", "`create(height, hash, signers, exempt)`"),
    GUIDE: ("contract.teal", "contract-1.teal", str(TESTNET), "--signers KEY/exempt,KEY/exempt,KEY/exempt,KEY/ADDRESS/PROOF,KEY/ADDRESS/PROOF --bond 5000000")
    + ("is exempt from a bond, but not in signer list", "and two of these without a bond", "this node's signer has signed block"),
    CHECKLIST: ("contract.teal", "create-contract", str(TESTNET), "--bond"),
}
P2P, RPC, API_PORT, WALLET = 28500, 28540, 28620, 28630  # first ports
HONEST = "2BwZrhenZr64886T7196doS9GPMzexD9gXpsZJDwVjeRVdFCSoHnv7KPbBeGpzJBzHRCAs9UxqeoyFQMYbqSWYTfJHDQ7xP"
COIN, BOND = 10**9, 90  # OMB that a signer from outside has to hold here
LIMIT = "--test-reorg-limit", "1000:20"
TURN = 400  # milliseconds, instead of ten seconds
ALGO, FEE = 1_000_000, 1000
ENV = {**os.environ, "LANG": "en"}
OPEN = urllib.request.build_opener(urllib.request.ProxyHandler({}))
results, nodes, signers, doors, wallets = [], [], [], [], []


def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))
    return ok


def text(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", f.read())


def until(test, seconds):
    end = time.monotonic() + seconds
    while not (found := test()) and time.monotonic() < end:
        time.sleep(0.1)
    return found


class Node:
    """An ombred on --regtest. `copy_of` is a stopped one whose chain it begins with."""

    def __init__(self, name, copy_of=None):
        self.name, self.dir, self.log = name, f"{TMP}/{name}", f"{TMP}/{name}.txt"
        self.p2p, self.port, self.proc = P2P + len(nodes), RPC + len(nodes), None
        if copy_of:
            shutil.copytree(copy_of.dir, self.dir)
        nodes.append(self)

    def start(self, *options, to=()):
        """It connects to these nodes only. Others may connect to it, unless it is --offline."""
        command = [f"{BIN}/ombred", "--regtest", "--keep-fakechain", "--fixed-difficulty", "1", "--data-dir", self.dir]
        command += ["--p2p-bind-ip", "127.0.0.1", "--p2p-bind-port", str(self.p2p), "--rpc-bind-port", str(self.port)]
        command += ["--no-zmq", "--no-igd", "--allow-local-ip", "--non-interactive", "--hide-my-port", "--keep-alt-blocks"]
        command += ["--log-level", "0,checkpoints:INFO", "--max-connections-per-ip", "50", *LIMIT]
        command += [f"--add-exclusive-node=127.0.0.1:{n.p2p}" for n in to] or ["--out-peers", "0"]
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

    def info(self):
        return self.rpc("get_info")

    def top(self):
        return self.info()["height"] - 1

    def block(self, height):
        return height, self.rpc("get_block_header_by_height", height=height)["block_header"]["hash"]

    def final(self):
        return self.info()["checkpoint_height"]

    def signed(self):
        """The last final checkpoint, and who has signed it, as far as this node knows."""
        said = self.rpc("get_checkpoint")
        blob = bytes.fromhex(said["record"])
        return said["checkpoint_height"], [blob[i] for i in range(91, len(blob), 65)]

    def connections(self):
        return len(self.rpc("get_connections").get("connections", []))

    def mine(self, blocks, address=HONEST):
        """With peers, it takes a moment until the node knows that it is synchronized. Before that it does not mine."""
        while blocks:
            made = until(lambda: self.rpc("generateblocks", amount_of_blocks=min(blocks, 50), wallet_address=address).get("blocks"), 60)
            blocks -= len(made)
        return self

    def submit(self, block, prev, *numbers):
        """A record with these signatures; both blocks are (height, hash). Says what has become of it, and how many are known."""
        message = b"OMBRNOT1\1\3" + b"".join(h.to_bytes(8, "little") + bytes.fromhex(i) for h, i in (block, prev))
        record = message + bytes([len(numbers)]) + b"".join(bytes([i]) + KEYS[i].sign(message) for i in numbers)
        said = self.rpc("submit_checkpoint", record=record.hex())
        return said["state"], said["signatures"]

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=120)
        return self


class Wallet:
    """An ombre-wallet-rpc with a new wallet."""

    def __init__(self, node, name):
        folder, self.port = f"{TMP}/{name}", WALLET + len(wallets)
        os.makedirs(folder)
        command = [f"{BIN}/ombre-wallet-rpc", "--daemon-address", f"127.0.0.1:{node.port}", "--trusted-daemon", "--rpc-bind-port", str(self.port)]
        command += ["--disable-rpc-login", "--wallet-dir", folder, "--log-file", f"{TMP}/{name}.txt", "--no-initial-sync"]
        self.proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=ENV)
        wallets.append(self)
        if not until(self.answers, 60):
            raise RuntimeError("no answer from ombre-wallet-rpc within 60 s")
        self.rpc("create_wallet", filename=name, password="", language="English")
        self.rpc("auto_refresh", enable=False)  # it must not look by itself while a node is on another chain for a moment
        self.address = self.rpc("get_address")["address"]

    def answers(self):
        try:
            return self.rpc("get_version")
        except OSError:
            return None

    def rpc(self, method, **params):
        data = json.dumps({"jsonrpc": "2.0", "id": "0", "method": method, "params": params}).encode()
        with OPEN.open(f"http://127.0.0.1:{self.port}/json_rpc", data, timeout=120) as answer:
            r = json.load(answer)
        if "error" in r:
            raise RuntimeError(r["error"]["message"])
        return r["result"]

    def prove(self, number):
        """What the operator of an outside signer does: the message is in docs/CHECKPOINT_SIGNER.md."""
        self.rpc("refresh")
        message = f"ombre-signer-bond:1:fakechain:1:{KEYS[number].public.hex()}"
        return self.rpc("get_reserve_proof", all=False, account_index=0, amount=BOND * COIN, message=message)["signature"]

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=60)
        return self


class Signer:
    def __init__(self, number, daemon):
        self.number, self.proc, self.log = number, None, f"{TMP}/signer-{number}.txt"
        self.file = f"{TMP}/signer-{number}.key"
        if not os.path.exists(self.file):
            with open(os.open(self.file, os.O_CREAT | os.O_WRONLY, 0o600), "w") as f:
                f.write(KEYS[number].seed.hex() + "\n")
        self.options = [f"--daemon-address=127.0.0.1:{daemon.port}", "--regtest", f"--key-file={self.file}", "=".join(LIMIT)]
        self.options += [f"--algorand-api={d.url}" for d in doors]
        signers.append(self)

    def start(self, signer_list):
        command = [f"{BIN}/ombre-checkpoint-signer", "run", *self.options, f"--test-signer-list={signer_list}", f"--test-turn={TURN}"]
        with open(self.log, "w") as f:
            self.proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, env=ENV)
        return self

    def do(self, command, *options):
        return program("ombre-checkpoint-signer", command, *self.options, *options)

    def status(self, signer_list):
        return self.do("status", f"--test-signer-list={signer_list}")

    def says(self, words, seconds=20):
        return until(lambda: words in text(self.log), seconds)

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=60)
        return self


def program(name, *options):
    r = subprocess.run([f"{BIN}/{name}", *options], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120, env=ENV)
    return r.returncode, re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", r.stdout + r.stderr)


def tests(name, test_program, sources, command, passed):
    if not os.path.isfile(test_program):
        return check(name, False, f"{test_program} not found: build it first")
    if os.path.getmtime(test_program) < max(map(os.path.getmtime, sources)):
        return check(name, False, f"{test_program} is older than the source files: build it again")
    os.makedirs(f"{TMP}/tests/data", exist_ok=True)
    r = subprocess.run(
        [test_program, *command],
        cwd=f"{TMP}/tests",
        env={**os.environ, "HOME": f"{TMP}/tests", "TMPDIR": f"{TMP}/tests"},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=900,
    )
    found = set(re.findall(passed, r.stdout + r.stderr))
    failed = re.findall(r"FAILED  \] (\w+\.\w+)|#TEST# Failed (\w+)", r.stdout + r.stderr)
    return check(name, r.returncode == 0 and found and not failed, f"{len(found)} tests, exit code {r.returncode}")


class Contract:
    """The second version by itself, in the machine of algorand.py. Bit i of `exempt` is for signer i."""

    def __init__(self, exempt):
        self.state, self.costs = {}, []
        self.call(STRANGER, CREATE, bytes(8), START, b"".join(k.public for k in KEYS[:5]), bytes([sum(0x80 >> i for i in range(5) if exempt >> i & 1)]))

    def call(self, key, *arguments, **fields):
        trial = dict(self.state)
        self.costs.append(run(CODE, {"snd": key.public, "apaa": arguments, **fields}, fields.get("apid", 0), trial))
        self.state = trial

    def refuses(self, key, *arguments, **fields):
        before = self.state
        try:
            self.call(key, *arguments, **fields)
        except Refused as e:
            return self.state is before and str(e)
        return False

    def vote(self, i, prev, height, block):
        """Whether the contract takes it."""
        return not self.refuses(KEYS[i], VOTE, prev, height.to_bytes(8), block, apid=1)

    def latest(self):
        blob = self.state[b"latest"]
        return int.from_bytes(blob[:8]), blob[8:40], int.from_bytes(blob[40:48]), blob[48:]


def contract_rules():
    a, b, c = (bytes([i]) * 32 for i in (0xAA, 0xBB, 0xCC))
    keys, five = b"".join(k.public for k in KEYS[:5]), (5).to_bytes(8)
    fresh = Contract(0b00111)
    good = CREATE, bytes(8), START, keys, b"\xe0"
    wrong = [good[:i] + (part,) + good[i + 1 :] for i, whole in enumerate(good) for part in (whole[1:], whole + b"\0", b"")] + [good[:4], (*good, b"")]
    entries = [KEYS[i].public + bytes([i < 3]) + bytes(40) for i in range(5)]
    ok = all(fresh.refuses(STRANGER, *w) for w in wrong) and fresh.latest() == (0, START, 0, bytes(32)) and [fresh.state[b"%d" % i] for i in range(5)] == entries
    check("contract: it starts with a block, five signers and who of them is exempt, and with nothing else", ok, f"{len(CODE)} bytes")
    ok = all(fresh.refuses(who, *rest, apid=1) for who in (STRANGER, KEYS[0]) for rest in (good, (), (b"",), (VOTE, START, five)))
    ok = ok and fresh.refuses(STRANGER, VOTE, START, five, a, apid=1) and all(fresh.refuses(KEYS[0], VOTE, START, five, a, apid=1, apan=kind) for kind in (1, 2, 4, 5))
    check("contract: nobody can start it again, join, leave, change or delete it, and strangers cannot vote", ok)

    ok = fresh.vote(0, START, 5, a) and not fresh.vote(0, START, 5, a) and fresh.vote(3, START, 5, a) and not fresh.vote(0, START, 5, a) and not fresh.vote(3, START, 5, a)
    ok = ok and fresh.vote(0, START, 5, b) and not fresh.vote(0, START, 5, b) and fresh.vote(0, START, 5, a) and fresh.vote(0, START, 6, a) and fresh.vote(0, START, 5, a)
    ok = ok and fresh.latest()[0] == 0 and not fresh.vote(1, a, 5, a) and not fresh.vote(1, START, 0, a)
    check("contract: the same vote again is refused, as long as it stands there. Another one takes its place", ok)
    ok = fresh.vote(1, START, 5, a) and fresh.latest() == (5, a, 0, START) and [fresh.state[b"%d" % i] for i in range(5)] == entries
    ok = ok and not fresh.vote(2, START, 5, a) and not fresh.vote(2, a, 5, a) and all(fresh.vote(i, a, 10, c) for i in range(3)) and fresh.latest() == (10, c, 5, a)
    check("contract: a decision clears the votes and nothing else, and the next one comes on top of it", ok)

    # every set of exempt signers, and every order in which the first votes can come
    wrong, count, costs = [], 0, list(fresh.costs)
    for exempt in (m for m in range(32) if m.bit_count() >= 3):
        for order in itertools.permutations(range(5), 4):
            one, count = Contract(exempt), count + 1
            for n, i in enumerate(order, 1):
                decided = n >= 3 and sum(exempt >> j & 1 for j in order[:n]) >= 2
                if not one.vote(i, START, 5, a) or (one.latest()[0] == 5) != decided:
                    wrong.append(f"{order[:n]} with {exempt:05b}")
                    break
                if decided:
                    break
            costs += one.costs
    check("contract: three equal votes decide if two of them are exempt, and otherwise a fourth one does", not wrong, "; ".join(wrong[:3]) or f"{count} rounds")
    check("contract: every call stays within its budget of 700", max(costs) <= 700, f"at most {max(costs)}")


def hide(path, code, said):
    """An API operator who never shows signer 0 his vote."""
    said = json.loads(json.dumps(said))
    for value in said.get("params", {}).get("global-state", []):
        if value["key"] == b64(b"0"):
            value["value"]["bytes"] = b64(base64.b64decode(value["value"]["bytes"])[:-40] + bytes(40))
    return code, said


def adopt(app_id, app):
    """Puts a contract on the private Algorand under this ID."""
    ALGORAND.next["apps"][app_id] = app
    ALGORAND.block()


def paid(number, since):
    return (since - ALGORAND.state["accounts"][KEYS[number].public]) // FEE


def go_on(miner, everybody, seconds=40):
    """Five more blocks. Waits until these nodes hold the next checkpoint; says how long that took, or nothing."""
    began = time.monotonic()
    height = (miner.mine(5).top() - 5) // 5 * 5
    if not until(lambda: all(n.final() == height for n in everybody), seconds):
        return ""
    return f"height {height} after {time.monotonic() - began:.1f} s"


if not os.path.isfile(FIRST_SOURCE):
    sys.exit(f"{FIRST_SOURCE} not found: run this from the Ombre source folder")
TMP = tempfile.mkdtemp(prefix="ombre-3.27-")
KEYS, STRANGER, START = [Key(bytes([i + 1]) * 32) for i in range(6)], Key(b"\x32" * 32), b"\x33" * 32
CODE, METHODS = assemble(text(SOURCE))
OLD_CODE, OLD_METHODS = assemble(text(FIRST_SOURCE))
VOTE, CREATE = (next((v for k, v in METHODS.items() if k.startswith(name)), b"") for name in ("vote(", "create("))
ALGORAND = Chain(seconds=0.3)
try:
    # 1. Source
    problems = [f"{path}: {n} times instead of once: {s.strip()[:60]!r}" for path, wanted in CHANGES.items() for s in wanted if (n := text(path).count(s)) != 1]
    check(f"source: the {len(CHANGES)} files that matter most are as they should be", not problems, "; ".join(problems[:3]))
    held = programs(text(BYTES))
    ok = held == {"CONTRACT_PROGRAM": CODE, "FIRST_CONTRACT_PROGRAM": OLD_CODE, "CLEAR_PROGRAM": CLEAR} and hashlib.sha256(OLD_CODE).hexdigest() == TESTNET_CODE
    check("the program holds exactly the two contracts that their sources describe, and testnet's has not changed", ok, f"{len(CODE)} and {len(OLD_CODE)} bytes")
    names = [name.partition("(")[0] for name in METHODS], [name.partition("(")[0] for name in OLD_METHODS]
    ok = all(sha(name.encode())[:4] == first for name, first in (*METHODS.items(), *OLD_METHODS.items())) and names == (["vote", "create"],) * 2
    ok = ok and VOTE == OLD_METHODS.get("vote(byte[32],uint64,byte[32])void")
    check("the names of their methods are the ones of Algorand's standard, and both take the same votes", ok, ", ".join(METHODS))
    problems = [f"{path}: {s!r}" for path, wanted in NAMED.items() for s in wanted if s not in " ".join(text(path).split())]
    check("the documents name both contracts, and what the programs say", not problems, "; ".join(problems[:3]))
    built = {"ombred": (LISTS, CHAIN), "ombre-checkpoint-signer": (LISTS, ANSWERS, BYTES, PROGRAM, LOGIC)}
    ok = all(os.path.isfile(f"{BIN}/{name}") and os.path.getmtime(f"{BIN}/{name}") > max(map(os.path.getmtime, files)) for name, files in built.items())
    check("ombred and ombre-checkpoint-signer are built, after the last change to these files", ok, BIN)

    # 2. The unit tests and the core tests
    options = f"--data-dir={TMP}/tests/data", f"--gtest_filter={UNIT_TESTS}"
    tests("the unit tests of this commit pass", UNIT, UNIT_FILES, options, r"\[       OK \] (\S+)")
    options = "--generate_and_play_test_data", f"--filter={CORE_TESTS}"
    tests("the core tests of this commit pass", CORE, CORE_FILES, options, r"#TEST# Succeeded (\w+)")

    # 3. The contract by itself
    contract_rules()

    # 4. Testnet's contract, on a private chain. Five signers with one ombred
    doors += [Operator(ALGORAND, API_PORT + i) for i in range(3)]
    for key in KEYS:
        ALGORAND.fund(key.public, 20 * ALGO)
    old = Node("old").start("--offline")
    state = {b"latest": bytes(8) + bytes.fromhex(old.block(0)[1]) + bytes(40), **{b"%d" % i: KEYS[i].public + bytes(40) for i in range(5)}}
    adopt(TESTNET, first := {"creator": KEYS[5].public, "approval": OLD_CODE, "clear": CLEAR, "schema": {"nbs": 6}, "state": state})
    PUBLIC = ",".join(k.public.hex() for k in KEYS[:5])
    TESTNETS = f"1:0:{TESTNET}:3:{PUBLIC}"
    old.stop().start("--offline", "--checkpoint-signer", "--test-signer-list", TESTNETS).mine(6)
    for i in range(5):
        Signer(i, old).start(TESTNETS)
    took = [go_on(old, [old]) for _ in range(3)]
    code, said = signers[1].status(TESTNETS)
    ok = all(took) and code == 0 and f"Contract {TESTNET}: last decision at height 15" in said and ", program version 1\n" in said
    check(f"five signers settle three heights with testnet's contract {TESTNET}, as before", ok, took if all(took) else text(signers[0].log)[-300:])
    votes = sum(paid(i, 20 * ALGO) for i in range(5))
    check("three votes for each height are enough there", 9 <= votes <= 11, f"{votes} votes")
    for s in signers:
        s.stop()

    # Now there is only signer 0, so nothing is decided, and his vote should stay where it is. Two of three operators hide it.
    code, said = signers[0].do("create-contract", "--signers", PUBLIC, "--start-height", "0")
    new_app = int(re.search(r"Signer list 1: 1:0:(\d+):3:", said)[1])
    SECOND = f"1:0:{new_app}:3:{PUBLIC}"
    code, said = signers[0].status(SECOND)
    ok = ALGORAND.state["apps"][new_app]["approval"] == CODE and ", program version 2\n" in said
    check("create-contract makes the second version", ok, f"app ID {new_app}")
    doors[0].change = doors[1].change = hide
    costs = {}
    for signer_list, app_id in ((TESTNETS, TESTNET), (SECOND, new_app)):
        balance = ALGORAND.state["accounts"][KEYS[0].public]
        sent = len(tries := [a for a in doors[2].asked if a.startswith("POST")])
        old.mine(5)
        signers[0].start(signer_list)
        time.sleep(16)
        signers[0].stop()
        tried = sum(a.startswith("POST") for a in doors[2].asked) - sent
        there = ALGORAND.app(app_id)[b"0"][-40:][:8] != bytes(8)
        costs[app_id] = paid(0, balance), tried, there and "Algorand does not take the vote" not in text(signers[0].log)
    doors[0].change = doors[1].change = None
    ok = costs[TESTNET][0] >= 3 and costs[TESTNET][2] and costs[new_app][0] == 1 and costs[new_app][1] >= 3 and costs[new_app][2]
    detail = ", ".join(f"version {n}: tried {costs[a][1]} times, paid {costs[a][0]} times" for n, a in ((1, TESTNET), (2, new_app)))
    check("when two operators hide his vote, he pays again and again with the first version, and only once with the second", ok, detail)
    old.stop()

    # 5. A list with bonds. Two outsiders have a wallet with five block rewards each.
    base = Node("base").start("--offline")
    owners = [Wallet(base, name) for name in ("third", "fourth")]
    for owner in owners:
        base.mine(5, owner.address)
    base.mine(660)
    exempt = [f"{k.public.hex()}/exempt" for k in KEYS[:3]]
    outside = [f"{KEYS[i].public.hex()}/{owner.address}/{owner.prove(i)}" for i, owner in zip((3, 4), owners)]
    for owner in owners:
        owner.stop()
    signers.clear()
    for i in range(5):
        Signer(i, base)
    cases = {
        "two exempt signers only": (",".join([*exempt[:2], *outside, exempt[0].replace("exempt", "a/b")]), f"--bond={BOND}"),
        "no sum": (",".join([*exempt, *outside]),),
        "a sum that is no number": (",".join([*exempt, *outside]), "--bond=many"),
        "plain keys with a sum": (PUBLIC, f"--bond={BOND}"),
        "four signers": (",".join([*exempt, outside[0]]), f"--bond={BOND}"),
        "one of them twice": (",".join([*exempt, outside[0], outside[0]]), f"--bond={BOND}"),
    }
    before = len(ALGORAND.costs)
    wrong = [name for name, options in cases.items() if (r := signers[0].do("create-contract", "--signers", *options))[0] != 1 or "--signers needs five different" not in r[1]]
    check(f"create-contract refuses {len(cases)} wrong lists, and sends nothing", not wrong and len(ALGORAND.costs) == before, ", ".join(wrong or cases))
    code, said = signers[0].do("create-contract", "--signers", ",".join([*exempt, *outside]), f"--bond={BOND}")
    found = re.search(r"Signer list 1: (1:0:(\d+):3:\S+)", said)
    LIST, APP = found[1], int(found[2])
    app = ALGORAND.state["apps"][APP]
    ok = code == 0 and LIST == f"1:0:{APP}:3:{BOND}:{','.join([*exempt, *outside])}" and app["approval"] == CODE
    ok = ok and [app["state"][b"%d" % i][32] for i in range(5)] == [1, 1, 1, 0, 0]
    check("with KEY/exempt, KEY/ADDRESS/PROOF and --bond it makes one for such a list, and prints the whole list", ok, f"app ID {APP}")
    code, said = signers[3].status(LIST)
    ok = f"Contract {APP}: last decision at height 0" in said and said.count(", with a bond: no vote") == 2 and said.count("signer ") >= 5
    check("`status` shows who has a bond", ok, said[-300:] if not ok else "")

    adopt(5000, first)
    adopt(TESTNET, app)
    with_bonds = LIST.replace(f":{APP}:", ":%d:")
    cases = {
        "one without bonds": (with_bonds % new_app, f"for contract {new_app}, signer 3 is exempt from a bond, but not in signer list 1"),
        "the other way round": (f"1:0:{APP}:3:{PUBLIC}", f"for contract {APP}, signer 3 has a bond, but not in signer list 1"),
        "the first version": (f"1:0:5000:3:{PUBLIC}", "contract 5000 has another program"),
        "the second one as testnet's": (with_bonds % TESTNET, f"contract {TESTNET} has another program"),
        "other signers": (f"1:0:{new_app}:3:{','.join(PUBLIC.split(',')[::-1])}", f"contract {new_app} has another signer 0"),
    }
    said = {name: signers[0].status(signer_list) for name, (signer_list, _) in cases.items()}
    wrong = [name for name, (_, words) in cases.items() if said[name][0] != 1 or said[name][1].count(words) != 3]
    check(f"a signer takes none of {len(cases)} contracts that do not belong to his list", not wrong, ", ".join(wrong or cases))

    # 6. Three nodes: one for the signers without a bond, one for the two others, and one that belongs to nobody
    base.stop()
    options = "--checkpoint-signer", "--test-signer-list", LIST
    left, right, plain = (Node(name, base) for name in ("left", "right", "plain"))
    left.start(*options)
    right.start(*options, to=[left])
    plain.start(*options[1:], to=[left, right])
    everybody = left, right, plain
    ok = until(lambda: all(n.connections() == 2 for n in everybody), 60)
    signers.clear()
    for i in range(5):
        Signer(i, left if i < 3 else right)
    for i in (0, 3, 4):
        signers[i].start(LIST)
    left.mine(5)
    height = (left.top() - 5) // 5 * 5
    block = left.block(height)
    voted = [KEYS[i].public + bytes([i < 3]) + height.to_bytes(8) + bytes.fromhex(block[1]) for i in (0, 3, 4)]
    ok = ok and until(lambda: [ALGORAND.app(APP)[b"%d" % i] for i in (0, 3, 4)] == voted, 40)
    words = "It takes three of them who vote for the same one, and two of these without a bond."
    ok = ok and all(signers[i].says(words) for i in (0, 3, 4))
    time.sleep(3)
    ok = ok and ALGORAND.app(APP)[b"latest"][:8] == bytes(8) and not any("Signed" in text(signers[i].log) for i in (0, 3, 4))
    check("one exempt signer and two from outside vote for a block: the contract decides nothing, and they say why", ok, f"height {height}")
    genesis = left.block(0)
    state = right.submit(block, genesis, 0, 3, 4)
    time.sleep(2)
    ok = state == ("pending", 3) and [n.final() for n in everybody] == [0, 0, 0]
    check("nor do their three signatures make a checkpoint, although both bonds count", ok, state)
    signers[1].start(LIST)
    ok = until(lambda: all(n.final() == height for n in everybody), 40) and ALGORAND.app(APP)[b"latest"][:40] == height.to_bytes(8) + bytes.fromhex(block[1])
    check("with a second exempt one it is a decision and a checkpoint, on all nodes", ok, [n.signed() for n in everybody])
    signers[2].start(LIST)
    ok = until(lambda: all(n.signed() == (height, [0, 1, 2, 3, 4]) for n in everybody), 40)
    check("the fifth signature comes later, and all nodes get it: whoever trusts no node goes by the three exempt ones", ok, [n.signed()[1] for n in everybody])

    # 7. Both signers from outside keep quiet. Somebody has the key of signer 0, and signs a block of his own whenever there is
    # a new one. So the signatures of signer 0, which are for a block further down, come too late. First with signatures by
    # hand, and then with the three programs.
    for s in signers:
        s.stop()
    thief = Node("thief", base).start(*options, to=everybody)
    ok = until(lambda: thief.connections() == 3 and thief.top() == left.top(), 60)

    def steal():
        """One more block. The thief signs another one in its place."""
        tip = left.mine(1).top()
        return until(lambda: all(n.top() == tip for n in (*everybody, thief)), 30) and thief.submit((tip, os.urandom(32).hex()), left.block(left.final()), 0)

    previous, height = left.block(left.final()), left.final() + 5
    ok = ok and steal() == ("pending", 1)
    time.sleep(1)
    said = [left.submit(left.block(height), previous, i) for i in (0, 1, 0)]
    words = "CHECKPOINT ALARM: this node's signer has signed block", "but signer 0 of list 1 has signed block", "Somebody else may have this key."
    ok = ok and said == [("pending", 0), ("pending", 1), ("pending", 1)] and until(lambda: [text(left.log).count(w) for w in words] == [2] * 3, 10)
    check("a thief signs new blocks with the key of signer 0. Whoever signs too late is not heard, but his node raises the alarm", ok, said)
    said = [left.submit(left.block(height), previous, i) for i in (2, 0)]
    ok = said == [("pending", 2), ("final", 3)] and until(lambda: all(n.signed() == (height, [0, 1, 2]) for n in (*everybody, thief)), 20)
    check("but his signature is the third one for this block, and that counts on all nodes", ok, said)
    signers.clear()
    for i in range(3):
        Signer(i, right if i else left).start(LIST)
    taken, took = [], []
    for blocks in (9, 5):
        taken += [steal() for _ in range(blocks)]
        began, height = time.monotonic(), (left.top() - 5) // 5 * 5
        took.append(until(lambda: all(n.final() == height for n in everybody), 40) and f"height {height} after {time.monotonic() - began:.1f} s")
    ok = all(took) and {state for state, _ in taken} == {"pending"} and set(left.signed()[1]) == {0, 1, 2}
    check("the three exempt signers go on, whatever he signs", ok, took)
    ok = not any(n.rpc("get_bans").get("bans") for n in everybody) and all(n.connections() == 3 for n in everybody)
    check("no node has blocked another one", ok)
except Exception as e:
    check("test run completed", False, f"{type(e).__name__}: {e}, line {e.__traceback__.tb_lineno}")
finally:
    for one in signers + wallets + nodes:
        try:
            one.stop()
        except subprocess.TimeoutExpired:
            one.proc.kill()
    ALGORAND.stopped.set()
    for door in doors:
        door.close()

failed = results.count(False)
if failed:
    print(f"\n{failed} of {len(results)} checks FAILED. Logs kept in {TMP}")
    sys.exit(1)
shutil.rmtree(TMP, ignore_errors=True)
print(f"\nALL {len(results)} CHECKS PASSED")
