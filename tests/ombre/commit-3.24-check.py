#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.24 check. Standard library only; needs Python 3.15 or newer.
# Commit 3.24 makes testnet public: its launch time, its two seed nodes and its first list of checkpoint signers. Besides,
# a signer takes a vote for a fact only if two API operators show it, so that none of them alone can keep him from voting.
# The check:
#   1. source: the changes are in place, and the programs are built after them;
#   2. the unit tests of the commit pass;
#   3. three signers who all use the API of the same bad operator: false votes, blocks and fees, and votes that he swallows;
#      and what a signer says when nothing gets decided;
#   4. an hour before the launch: block 1 is taken, and none after it; block1.py does not send it yet;
#   5. the launch: two seeds, a node that finds them by itself, block 1, and mining. All other addresses stay unused;
#   6. a new node when only one of the seeds is there, and one that has blocks from before the launch;
#   7. the list of the signers, in ombred and in ombre-checkpoint-signer.
# Everything runs on 127.0.0.1. The nodes reach the seeds' addresses through a SOCKS server of this check, which leads to
# nodes on this machine, so nobody talks to the real testnet. The programs' clocks show the launch (clock.py), on any day.
# It takes about two minutes.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.24-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.24-check.py build/release/bin)
# --build FOLDER is the test build folder that holds unit_tests (default build/tests).
import sys

if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
sys.dont_write_bytecode = True
import argparse, base64, importlib.util, json, os, re, shutil, socket, socketserver, subprocess, tempfile, threading, time
import urllib.request
import clock
from algorand import CLEAR, Chain, Key, Operator, address, assemble, b64

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs")
p.add_argument("--build", default="build/tests", help="test build folder (default build/tests)")
args = p.parse_args()
BIN = os.path.abspath(args.bin)
UNIT = os.path.abspath(os.path.join(args.build, "tests", "unit_tests", "unit_tests"))
FOLDER, TOOL = "src/checkpoint_signer", "utils/ombre/block1.py"
CONFIG, SEEDS, LISTS = "src/cryptonote_config.h", "src/p2p/net_node.inl", "src/checkpoints/signed_checkpoints.cpp"
CHAIN_RULES = "src/cryptonote_core/blockchain.cpp"
ANSWERS, API, LOGIC = (f"{FOLDER}/{name}" for name in ("algorand.cpp", "api.cpp", "signer.cpp"))
UNIT_TESTS = "checkpoint_signer*:signed_checkpoints*"
UNIT_FILES = LISTS, ANSWERS, API, LOGIC, "tests/unit_tests/checkpoint_signer.cpp", "tests/unit_tests/signed_checkpoints.cpp"
LAUNCH = 1798970400  # 2027-01-03 10:00 UTC
APP = 782320480
SIGNERS = (
    "6293bb2d26f8c2578ea6c28da86370112400f9a610b6fc3d4ace9c52021859e0",
    "f5dba4107818526723a32b52e0186f23847c13ab7f8ddcb8b87ed0d03f9df29d",
    "3b1ef6db6ab525e81205eb58b41fcca1ac40168ba4b23de562eeeda648fda38f",
    "94a1915cf80170e47b33c86a1178cf47e54db6d8091c8003d8cacf1f79960bdc",
    "a23519252359c5e06748227223bbb40fc981ddf43b0a6a060c5f1522bc8149c2",
)
SEEDS_LIST = (
    ("23.238.3.237", 29743),
    ("135.126.222.221", 29743),
    ("154.12.117.198", 29743),
    ("185.209.222.27", 29743),
)
# file: what the commit puts there, once
CHANGES = {
    CONFIG: (f"    uint64_t const LAUNCH_TIMESTAMP = {LAUNCH}; // 2027-01-03 10:00 UTC\n",),
    SEEDS: (
        "    if (m_nettype == cryptonote::TESTNET)\n      return {%s};\n" % ", ".join(f'"{host}:{port}"' for host, port in SEEDS_LIST),
        "      zone.m_peerlist.append_with_peer_gray(seed);\n",
    ),
    CHAIN_RULES: ("  else if (!offline && !m_db->is_read_only() && m_db->height() > OMBRE_LAUNCH_HEIGHT &&\n",),
    LISTS: ("    if (nettype == TESTNET)\n", f'"1:0:{APP}:3:"\n', *(f'"{key}{"," if i < 4 else ""}"' for i, key in enumerate(SIGNERS))),
    ANSWERS: ("  bool get_common_state(const std::vector<contract_state> &shown, contract_state &state)\n",),
    API: (
        "    if (get_common_state(states, state))\n",
        "      if (states.size() >= OPERATORS)\n",
        "      if (rounds.size() == 2 && rounds[1] - rounds[0] > ROUNDS_BEFORE)\n",
    ),
    LOGIC: ("    if (round >= 3 * BLOCKS && std::max(state.latest.height, list.first_height) <= round - 3 * BLOCKS)\n",),
}
P2P, RPC, API_PORT, PROXY = 28500, 28540, 28600, 28700  # first ports
MINER = "2BwZrhenZr64886T7196doS9GPMzexD9gXpsZJDwVjeRVdFCSoHnv7KPbBeGpzJBzHRCAs9UxqeoyFQMYbqSWYTfJHDQ7xP"  # of regtest
TESTNET_HASH = "SGO1GKSzyE7IEPItTxCByw9x8FmnrCDexi9/cOUJOiI="  # Algorand's TestNet
CLAIMS_HASH = "eb452d82098722d04313a8050b95706ad4c0db43c81eee001f0502432ba49657"
TURN = 400  # milliseconds, instead of ten seconds
ENV = {**os.environ, "LANG": "en"}
OPEN = urllib.request.build_opener(urllib.request.ProxyHandler({}))
results, nodes, signers, doors, asked = [], [], [], [], []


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
    """An ombred, on --regtest or with `start` on testnet, whose clock shows that time when it starts."""

    def __init__(self, name):
        self.name, self.dir, self.log = name, f"{TMP}/{name}", f"{TMP}/{name}.txt"
        self.p2p, self.port, self.proc = P2P + len(nodes), RPC + len(nodes), None
        nodes.append(self)

    def start(self, *options, at=None):
        network = ["--testnet"] if at else ["--regtest", "--keep-fakechain"]
        command = [f"{BIN}/ombred", *network, "--fixed-difficulty", "1", "--data-dir", self.dir, "--p2p-bind-ip", "127.0.0.1"]
        command += ["--p2p-bind-port", str(self.p2p), "--rpc-bind-port", str(self.port), "--no-zmq", "--no-igd", "--non-interactive"]
        command += ["--log-level", "0,verify:INFO,net.p2p:DEBUG"]
        env = {**ENV, **clock.environment(at)} if at else ENV
        with open(self.log, "a") as f:
            self.proc = subprocess.Popen([*command, *options], stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, env=env)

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

    def rpc(self, method, params):
        data = json.dumps({"jsonrpc": "2.0", "id": "0", "method": method, "params": params}).encode()
        with OPEN.open(f"http://127.0.0.1:{self.port}/json_rpc", data, timeout=120) as answer:
            r = json.load(answer)
        if "error" in r:
            raise RuntimeError(r["error"]["message"])
        return r["result"]

    def info(self):
        return self.rpc("get_info", {})

    def height(self):
        return self.info()["height"]

    def block(self, height):
        return self.rpc("get_block_header_by_height", {"height": height})["block_header"]

    def mine(self, blocks):
        """On --regtest."""
        self.rpc("generateblocks", {"amount_of_blocks": blocks, "wallet_address": MINER})

    def refuses(self, block, reason):
        """Whether it refuses a block for that reason."""
        before = text(self.log).count(reason)
        try:
            self.rpc("submit_block", [block])
            return False
        except RuntimeError:
            return until(lambda: text(self.log).count(reason) == before + 1, 10)

    def template(self):
        """The next block. With --fixed-difficulty 1 it needs no work, so it is good as it is."""
        return self.rpc("get_block_template", {"wallet_address": WALLET, "reserve_size": 0})["blocktemplate_blob"]

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=120)
        return self


class Liar(Operator):
    """An API operator who wants to stop the checkpoints. He says that everybody has voted already, and sends no vote on."""

    lies, says = False, {}  # `says`: what he makes of the network's last block and fees

    def say(self, method, path, body):
        if self.lies and method == "POST":
            return 200, {"txId": "A" * 52}
        code, said = super().say(method, path, body)
        if not self.lies:
            return code, said
        if "last-round" in said and "genesis-id" in said:
            return code, {**said, **self.says}
        height = (judge.height() - 6) // 5 * 5
        for value in said.get("params", {}).get("global-state", []):
            if len(name := base64.b64decode(value["key"])) == 1:
                signer = base64.b64decode(value["value"]["bytes"])[:-40]
                value["value"]["bytes"] = b64(signer + height.to_bytes(8) + bytes.fromhex(judge.block(height)["hash"]))
        return code, said


class Signer:
    def __init__(self, number):
        self.number, self.proc, self.log = number, None, f"{TMP}/signer-{number}.txt"
        self.file = f"{TMP}/signer-{number}.key"
        with open(os.open(self.file, os.O_CREAT | os.O_WRONLY, 0o600), "w") as f:
            f.write(KEYS[number].seed.hex() + "\n")
        self.options = [f"--daemon-address=127.0.0.1:{judge.port}", "--regtest", f"--key-file={self.file}", *(f"--algorand-api={d.url}" for d in doors)]
        signers.append(self)

    def start(self):
        command = [f"{BIN}/ombre-checkpoint-signer", "run", *self.options, f"--test-signer-list={LIST}", f"--test-turn={TURN}"]
        with open(self.log, "a") as f:
            self.proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, env=ENV)

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=60)


def program(name, *options, env=ENV):
    r = subprocess.run([f"{BIN}/{name}", *options], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120, env=env)
    return r.returncode, r.stdout + r.stderr


def block1(*options, at):
    """utils/ombre/block1.py at a certain time."""
    env = {**ENV, **clock.environment(at)}
    r = subprocess.run([sys.executable, TOOL, *options], capture_output=True, text=True, timeout=600, env=env)
    return r.returncode, r.stdout + r.stderr


class Socks(socketserver.ThreadingTCPServer):
    """A SOCKS 4 server that leads the addresses in `leads` to nodes here, and notes what else somebody wants to reach."""

    allow_reuse_address = daemon_threads = True

    def __init__(self, port):
        self.leads, self.wanted = {}, []
        super().__init__(("127.0.0.1", port), self.serve)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def serve(self, client, *_):
        def pass_on(a, b):
            try:
                while data := a.recv(1 << 16):
                    b.sendall(data)
            except OSError:
                pass
            for one in (a, b):
                try:
                    one.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

        try:
            asked = client.recv(8, socket.MSG_WAITALL)
            while client.recv(1) not in (b"\0", b""):
                pass
            place = socket.inet_ntoa(asked[4:8]), int.from_bytes(asked[2:4])
            self.wanted.append(place)
            node = self.leads.get(place)
            if asked[:2] != b"\4\1" or not node:
                return client.sendall(b"\0\x5b" + asked[2:])
            with socket.create_connection(("127.0.0.1", node.p2p), 10) as server:
                server.settimeout(None)
                client.sendall(b"\0\x5a" + asked[2:])
                back = threading.Thread(target=pass_on, args=(server, client), daemon=True)
                back.start()
                pass_on(client, server)
                back.join()
        except OSError:
            pass


def tests(name, sources):
    if not os.path.isfile(UNIT):
        return check(name, False, f"{UNIT} not found: build it first")
    if os.path.getmtime(UNIT) < max(map(os.path.getmtime, sources)):
        return check(name, False, f"{UNIT} is older than the source files: build it again")
    folder = f"{TMP}/tests"
    os.makedirs(f"{folder}/data")
    r = subprocess.run(
        [UNIT, f"--data-dir={folder}/data", f"--gtest_filter={UNIT_TESTS}"],
        cwd=folder,
        env={**os.environ, "HOME": folder, "TMPDIR": folder},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=900,
    )
    found = set(re.findall(r"\[       OK \] (\S+)", r.stdout))
    return check(name, r.returncode == 0 and found and "[  FAILED  ]" not in r.stdout, f"{len(found)} tests, exit code {r.returncode}")


def go_on(seconds=40):
    """Five more blocks for the signers. Waits until the next checkpoint has three signatures; says how long that took, or nothing."""
    judge.mine(5)
    began, height = time.monotonic(), (judge.height() - 6) // 5 * 5

    def done():
        # The height first: before the first checkpoint there is no record, and it may come between the two questions.
        return judge.info()["checkpoint_height"] == height and bytes.fromhex(judge.rpc("get_checkpoint", {})["record"])[90] >= 3

    return until(done, seconds) and f"height {height} after {time.monotonic() - began:.1f} s"


def said(words):
    return [words in text(s.log) for s in signers]


def places(some):
    return ", ".join(f"{host}:{port}" for host, port in sorted(set(some)))


if not os.path.isfile(TOOL):
    sys.exit(f"{TOOL} not found: run this from the Ombre source folder")
spec = importlib.util.spec_from_file_location("block1", TOOL)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)
WALLET = tool.synthetic_testnet_keys()[0]["address"]
TMP = tempfile.mkdtemp(prefix="ombre-3.24-")
KEYS = [Key(bytes([i + 1]) * 32) for i in range(5)]
CHAIN = Chain(seconds=0.3)
servers = []
try:
    # 1. Source
    problems = [
        f"{path}: {n} times instead of once: {s.strip()[:60]!r}" for path, wanted in CHANGES.items() for s in wanted if (n := text(path).count(s)) != 1
    ]
    check(f"source: launch time, seeds, signers and the other changes are in place in {len(CHANGES)} files", not problems, "; ".join(problems[:3]))
    built = {"ombred": (CONFIG, SEEDS, LISTS, CHAIN_RULES), "ombre-checkpoint-signer": (LISTS, ANSWERS, API, LOGIC)}
    ok = all(os.path.isfile(f"{BIN}/{name}") and os.path.getmtime(f"{BIN}/{name}") > max(map(os.path.getmtime, files)) for name, files in built.items())
    check("ombred and ombre-checkpoint-signer are built, after the last change to these files", ok, BIN)

    # 2. The unit tests
    tests("the unit tests of this commit pass", UNIT_FILES)

    # 3. One bad operator for all signers. Two of five signers are absent, so the other three have to vote every time.
    judge = Node("regtest").start("--offline")
    liar = Liar(CHAIN, API_PORT)
    doors += [liar, Operator(CHAIN, API_PORT + 1), Operator(CHAIN, API_PORT + 2)]
    for i in range(3):
        CHAIN.fund(KEYS[i].public, 10_000_000)
        Signer(i)
    code, output = program("ombre-checkpoint-signer", "create-contract", *signers[0].options, "--signers", ",".join(k.public.hex() for k in KEYS))
    LIST = re.search(r"Signer list 1: (\S+)", output)[1]
    judge.stop().start("--offline", "--checkpoint-signer", "--keep-alt-blocks", "--test-signer-list", LIST)
    judge.mine(5)
    for s in signers:
        s.start()
    took = go_on()
    check("three of five signers settle a height", took, took or text(signers[0].log)[-300:])
    liar.lies = True
    took = [go_on(), go_on()]
    check("an operator says that all signers have voted already, and swallows their votes: they vote all the same", all(took), took)

    # Now one of the others does not answer, so it takes both that do. The bad one tries to make every vote void.
    honest = doors[1]
    honest.down = True
    liar.says = {"min-fee": 0, "fee": 0}
    took = go_on()
    check("of two operators, one shows false votes and too low a fee: the votes are good all the same", took, took)
    liar.says = {"last-round": 1}
    before = len(CHAIN.costs)
    took = go_on(6)
    liar.says = {"last-round": 10**9}
    time.sleep(4)
    ok = not took and all(said("Only two Algorand APIs answer, and one is far behind the other")) and len(CHAIN.costs) == before
    check("of two operators, one names a wrong block of Algorand: the signers say so, and send no vote that is void", ok, took or "")
    doors[2].down = True
    _, output = program("ombre-checkpoint-signer", "status", *signers[0].options, f"--test-signer-list={LIST}")
    check("one operator alone is not believed at all", "Algorand network" not in output and "Fewer than two Algorand APIs" in output and output.count("no answer") == 2)
    honest.down = doors[2].down = False
    height = (judge.height() - 6) // 5 * 5
    ok = until(lambda: judge.info()["checkpoint_height"] == height, 40) and until(lambda: all(said("This is over: Only two Algorand APIs answer")), 40)
    check("when the third one is back, the height is settled after all", ok, f"height {height}")

    # The other way round: two signers are not enough
    signers[2].stop()
    top = judge.info()["checkpoint_height"]
    ok = not go_on(3) and not go_on(3) and not any(said(alarm := f"The signers have not decided on any block since height {top}"))
    ok = ok and not go_on(3) and until(lambda: all(said(alarm)[:2]), 20)
    code, output = program("ombre-checkpoint-signer", "status", *signers[0].options, f"--test-signer-list={LIST}")
    ok = ok and code == 1 and alarm in output
    check("when nothing gets decided for two heights, the signers and `status` say so", ok, alarm)
    signers[2].start()
    height = (judge.height() - 6) // 5 * 5
    ok = until(lambda: judge.info()["checkpoint_height"] == height, 40) and until(lambda: all(said("This is over: " + alarm)[:2]), 40)
    code, output = program("ombre-checkpoint-signer", "status", *signers[0].options, f"--test-signer-list={LIST}")
    check("with a third one everything goes on, and nothing is wrong any more", ok and code == 0, f"height {height}, exit code {code}")
    for s in signers:
        s.stop()
    judge.stop()

    # 4. An hour before the launch
    claims, block = f"{TMP}/claims.txt", f"{TMP}/block1.hex"
    early = LAUNCH - 3600
    first = Node("early").start("--offline", at=early)
    code, output = block1("synthetic-testnet", "--out", claims, at=early)
    code, output = block1("mine", "--network", "testnet", "--manifest", claims, "--daemon", f"127.0.0.1:{first.port}", "--out", block, at=early)
    check("block 1 can be built before the launch", code == 0 and os.path.exists(block), output.strip()[-200:] if code else "")
    code, output = block1("submit", "--network", "testnet", "--block", block, "--daemon", f"127.0.0.1:{first.port}", at=early)
    ok = code != 0 and re.search(r"testnet launches at 2027-01-03 10:00:00 UTC, in 0 d (0 h 5\d min|1 h 0 min) ", output) and first.height() == 1
    check("block1.py does not send it yet, and says when", ok, output.strip()[:90])
    first.rpc("submit_block", [text(block)])
    template = first.template()
    ok = first.height() == 2 and first.refuses(template, f"is before the launch time {LAUNCH} at height 2")
    check("ombred takes block 1 before the launch, and refuses a block 2 of today", ok and first.height() == 2)
    dated = bytes.fromhex(template)
    at = dated.index(tool.varint(tool.read_varint(dated, 2)[0]))
    dated = dated[:at] + tool.varint(LAUNCH) + dated[at + 5 :]
    check("nor does it take one that is dated at the launch", first.refuses(dated.hex(), "bigger than local time + 10 minutes") and first.height() == 2)
    first.stop().start("--add-exclusive-node", "127.0.0.1:1", at=early)  # online, but it does not look for the seeds
    check("it starts again with block 1", first.height() == 2)
    first.stop()

    # 5. The launch. The seed nodes have the compiled seeds' addresses for everybody who asks the SOCKS server.
    one, two, three, four, new, late = (Node(name) for name in ("seed-1", "seed-2", "seed-3", "seed-4", "new", "late"))
    seed_nodes = (one, two, three, four)
    socks = Socks(PROXY)
    servers.append(socks)
    socks.leads = dict(zip(SEEDS_LIST, seed_nodes))
    online = "--proxy", f"127.0.0.1:{PROXY}", "--max-connections-per-ip", "20"
    start = LAUNCH - 45
    began = time.monotonic()
    for node in (*seed_nodes, new):
        node.start(*online, at=start + time.monotonic() - began)

    def connected(*some):
        return all((i := n.info())["synchronized"] and i["incoming_connections_count"] + i["outgoing_connections_count"] for n in some)

    ok = until(lambda: connected(*seed_nodes, new), 90)
    wanted = set(socks.wanted)
    check("the four seeds find each other, and a new node finds them, with nothing but the addresses in the program", ok, places(wanted))
    check("they ask for no other address", bool(wanted) and wanted <= set(SEEDS_LIST), places(wanted - set(SEEDS_LIST)))
    time.sleep(max(0, 46 - (time.monotonic() - began)))
    now = start + time.monotonic() - began
    code, output = block1("submit", "--network", "testnet", "--block", block, "--daemon", f"127.0.0.1:{one.port}", at=now)
    ok = code == 0 and until(lambda: all(n.height() == 2 for n in (*seed_nodes, new)), 60)
    ok = ok and all(n.block(1)["miner_tx_hash"] == CLAIMS_HASH for n in (*seed_nodes, new))
    check("at the launch, block1.py sends block 1 to one of them, and all have it", ok, output.strip().rpartition("\n")[2])
    for _ in range(12):
        new.rpc("submit_block", [new.template()])
    top = new.block(13)
    ok = until(lambda: all(n.height() == 14 for n in (*seed_nodes, new)), 60) and all(n.block(13)["hash"] == top["hash"] for n in seed_nodes)
    ok = ok and new.block(2)["timestamp"] >= LAUNCH
    check("then mining begins, and all follow", ok, f"block 2 is {new.block(2)['timestamp'] - LAUNCH} s after the launch")

    # 6. Only one seed is there. Then its database gets a block 2 that is older, as in a private testnet.
    for addr in SEEDS_LIST[1:]:
        del socks.leads[addr]
    for node in (two, three, four, new):
        node.stop()
    socks.wanted.clear()
    late.start(*online, at=start + time.monotonic() - began)
    ok = until(lambda: late.height() == 14 and connected(late), 120)
    check("a new node gets the chain from one seed, too, when the others are down", ok, f"height {late.height()}, it has tried {places(socks.wanted)}")

    late.stop()
    path = f"{late.dir}/testnet/lmdb/data.mdb"
    with open(path, "rb") as f:
        data = f.read()
    today, before = (b"\x10\x10" + tool.varint(date) + bytes.fromhex(one.block(1)["hash"]) for date in (one.block(2)["timestamp"], LAUNCH - 1))
    with open(path, "wb") as f:
        f.write(data.replace(today, before))
    try:
        late.start(*online, at=start + time.monotonic() - began)
        ok = False
    except RuntimeError:
        ok = today in data and late.proc.returncode == 1 and "The blocks in this folder are from before the launch of the network" in text(late.log)
    check("a node whose blocks are from before the launch does not start, and says why", ok, f"exit code {late.stop().proc.returncode}")
    ok = late.start("--offline", at=start + time.monotonic() - began).height() == 14
    check("it does with --offline, for a private testnet", ok)
    late.stop()
    with open(path, "wb") as f:
        f.write(data)

    # 7. The signers of testnet. A private chain says that it is Algorand's TestNet and has their contract; nobody has their keys here.
    ok = one.rpc("get_checkpoint", {})["app_id"] == APP and not one.rpc("get_checkpoint", {})["record"]
    late.start("--offline", "--no-notary", at=start + time.monotonic() - began)
    ok = ok and late.rpc("get_checkpoint", {})["app_id"] == 0
    check(f"ombred knows the signers' contract {APP}, unless it runs with --no-notary", ok)
    code_1, output = program("ombre-checkpoint-signer", "run", "--testnet", f"--key-file={signers[0].file}", *(f"--algorand-api={d.url}" for d in doors))
    CHAIN.id, CHAIN.hash = "testnet-v1.0", base64.b64decode(TESTNET_HASH)
    creator = bytes.fromhex(SIGNERS[0])
    state = {b"latest": bytes(8) + bytes.fromhex(one.block(0)["hash"]) + bytes(40), **{b"%d" % i: bytes.fromhex(k) + bytes(40) for i, k in enumerate(SIGNERS)}}
    CODE, _ = assemble(text(f"{FOLDER}/contract-1.teal"))
    CHAIN.next["apps"][APP] = {"creator": creator, "approval": CODE, "clear": CLEAR, "schema": {"nbs": 6}, "state": state}
    CHAIN.block()
    liar.lies = False
    options = f"--daemon-address=127.0.0.1:{one.port}", f"--key-file={signers[0].file}", *(f"--algorand-api={d.url}" for d in doors)
    code_2, shown = program("ombre-checkpoint-signer", "status", "--testnet", *options)
    wanted = "Signer list 1:                   this key is not in it", f"Contract {APP}: last decision at height 0", "testnet-v1.0"
    ok = code_1 == code_2 == 1 and "this key is in no signer list of this network" in output and all(w in shown for w in wanted)
    ok = ok and all(f"signer {i}, {address(bytes.fromhex(k))}: no vote" in shown for i, k in enumerate(SIGNERS))
    check("ombre-checkpoint-signer looks for the same contract and the five keys in it, and serves nobody else", ok, "" if ok else (output + shown)[-500:])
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
    for server in servers:
        server.shutdown()
        server.server_close()

failed = results.count(False)
if failed:
    print(f"\n{failed} of {len(results)} checks FAILED. Logs kept in {TMP}")
    sys.exit(1)
shutil.rmtree(TMP, ignore_errors=True)
print(f"\nALL {len(results)} CHECKS PASSED")
