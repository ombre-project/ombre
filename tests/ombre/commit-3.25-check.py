#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.25 check. Standard library only; needs Python 3.15 or newer.
# Commit 3.25 says what holds without signed checkpoints: work alone does not undo a block that has 600 blocks on top and
# that the node has had for ten hours. After such a pause, a signer votes only if his node has seen the chain grow, or his
# operator has named a block of it. docs/SIGNED_CHECKPOINTS.md specifies both. Here, 60 blocks and 20 seconds stand for
# 600 blocks and ten hours (--test-reorg-limit). The check:
#   1. source: the changes are in place, the programs are built after them, and the documents name the same numbers;
#   2. the unit tests and the core tests of the commit pass;
#   3. options that must be refused, and a broken checkpoints.json, which every network reads now;
#   4. a node that has had its chain for long: it undoes 60 blocks, but not 61, and says so; after a restart, too, when
#      most of its peers have the other chain;
#   5. what must not count: the dates of blocks and of the machine, time without peers, a count that is lost or damaged;
#   6. a signed checkpoint and checkpoints.json, which undo more all the same; also after more than a week, when the node has
#      forgotten the payments in the other chain;
#   7. three signers and a pause of more than 60 blocks: with a node that has followed its chain, and with one that has not.
# Everything runs on 127.0.0.1 with private chains. The keys are public. It takes about six minutes.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.25-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.25-check.py build/release/bin)
# --build FOLDER is the test build folder that holds unit_tests and core_tests (default build/tests).
import sys

if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
sys.dont_write_bytecode = True
import argparse, json, os, re, shutil, subprocess, tempfile, time
import urllib.request
import clock
from algorand import Chain, Key, Operator

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs")
p.add_argument("--build", default="build/tests", help="test build folder (default build/tests)")
args = p.parse_args()
BIN = os.path.abspath(args.bin)
UNIT, CORE = (os.path.abspath(os.path.join(args.build, "tests", name, name)) for name in ("unit_tests", "core_tests"))
CONFIG, WATCH = "src/cryptonote_config.h", "src/cryptonote_core/chain_watch.cpp"
CHAIN, NODE = "src/cryptonote_core/blockchain.cpp", "src/cryptonote_core/cryptonote_core.cpp"
HANDLER, RPC_SERVER = "src/cryptonote_protocol/cryptonote_protocol_handler.inl", "src/rpc/core_rpc_server.cpp"
LOGIC, PROGRAM = "src/checkpoint_signer/signer.cpp", "src/checkpoint_signer/checkpoint_signer.cpp"
UNIT_TESTS, CORE_TESTS = "chain_watch*:checkpoint_protocol*:checkpoint_signer*", "reorg_limit_*"
UNIT_FILES = CONFIG, WATCH, HANDLER, LOGIC, *(f"tests/unit_tests/{name}.cpp" for name in ("chain_watch", "checkpoint_signer", "node_server"))
CORE_FILES = CONFIG, WATCH, CHAIN, "tests/core_tests/signed_checkpoints.cpp"
# file: what the commit puts there, once
CHANGES = {
    CONFIG: (
        "#define OMBRE_REORG_LIMIT_BLOCKS                        600\n",
        "#define OMBRE_REORG_LIMIT_SECONDS                       (10 * 60 * 60)\n",
        '#define CHAIN_WATCH_FILENAME                    "chain_watch.bin"\n',
    ),
    WATCH: (
        "        firm = std::max(firm, std::min(one.height, top - std::min(top, m_blocks)));\n",
        "      *above = {last, get_hash(last), above->since};\n",
    ),
    CHAIN: (
        "    else if(main_chain_cumulative_difficulty < bei.cumulative_difficulty && alt_chain.front().height <= m_watch.get_firm_height(",
        "      return point != m_checkpoints.get_points().end() && point->second == get_block_hash(one.bl);\n",
        "    if (pt.first >= m_db->height())\n",
        "  if (m_refused.split_height >= height || m_db->get_block_hash_from_height(m_refused.split_height) != m_refused.own)\n",
        "  m_watch.forget_from(split_height, get_main_chain());\n",
    ),
    NODE: (
        "    if (m_nettype != FAKECHAIN || command_line::get_arg(vm, arg_regtest_on))\n",
        "      m_blockchain_storage.load_watch(chain_watch_path);\n",
        "    m_blockchain_storage.get_watch().store();\n",
    ),
    HANDLER: (
        "    m_core.watch_chain(in_touch);\n",
        "      if (has_passed_over(hshd.current_height, hshd.top_id)) // Ombre\n",
        "      if (chain.first > target && !has_passed_over(chain.first, chain.second))\n",
        "    context.m_last_request_time = boost::date_time::not_a_date_time;\n    context.m_state = cryptonote_connection_context::state_synchronizing;\n",
    ),
    RPC_SERVER: ("    res.refused_height = m_core.get_blockchain_storage().get_refused_height();\n",),
    LOGIC: ("    if (!check_pause(*m_state, info, now))\n",),
    PROGRAM: ("    if (!me.check_pause(state, info, clock::now()) && all.daemon->get_block_hash(round, hash))\n",),
}
SPECIFICATION, GUIDE = "docs/SIGNED_CHECKPOINTS.md", "docs/CHECKPOINT_SIGNER.md"
# what the documents must name, as the programs do it
NAMED = {
    SPECIFICATION: ("600 blocks on top", "for ten hours without a break", "chain_watch.bin", "checkpoints.json", "refused_height", "followed_time")
    + ("--confirm-block HEIGHT:HASH", "set max-reorg-depth", "REORGANIZATION ALARM: refused a chain with more work"),
    GUIDE: ("If the other signers have the same block there: --confirm-block=", "After the long pause since height", "ombred refuses a chain with more work"),
}
P2P, RPC, RESTRICTED, API_PORT, WALLET = 28500, 28540, 28580, 28620, 28630  # first ports
HONEST = "2BwZrhenZr64886T7196doS9GPMzexD9gXpsZJDwVjeRVdFCSoHnv7KPbBeGpzJBzHRCAs9UxqeoyFQMYbqSWYTfJHDQ7xP"
EVIL = "2Divp5KzFCL9wRF6BA9paQ1EWFshNnKhXM3qz6Mo3JGDE2YG3xyzVutMStEicxbQGRfrYvAAYxH6Fe8rnD56EaNwUkBFvSq"
LIMIT = "--test-reorg-limit", "60:20"
TURN = 400  # milliseconds, instead of ten seconds
DAY = 24 * 60 * 60
ALARM = "REORGANIZATION ALARM: refused a chain with more work"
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


def passed_on(node):
    """ombred puts a payment into a block only once it has passed it on, a moment after it got it: this waits."""

    def all_payments():
        with OPEN.open(f"http://127.0.0.1:{node.port}/get_transaction_pool", b"{}", timeout=120) as answer:
            return all(tx["relayed"] for tx in json.load(answer).get("transactions", []))

    if not until(all_payments, 30):
        raise RuntimeError("ombred did not pass on a payment of its pool within 30 s")


class Node:
    """An ombred on --regtest. `copy_of` is a stopped one whose chain and count it begins with."""

    def __init__(self, name, copy_of=None):
        self.name, self.dir, self.log = name, f"{TMP}/{name}", f"{TMP}/{name}.txt"
        self.p2p, self.port, self.restricted, self.proc = P2P + len(nodes), RPC + len(nodes), RESTRICTED + len(nodes), None
        if copy_of:
            shutil.copytree(copy_of.dir, self.dir)
        nodes.append(self)

    def start(self, *options, to=(), at=None):
        """It connects to these nodes only. Others may connect to it, unless it is --offline. `at`: what its clock shows."""
        command = [f"{BIN}/ombred", "--regtest", "--keep-fakechain", "--fixed-difficulty", "1", "--data-dir", self.dir]
        command += ["--p2p-bind-ip", "127.0.0.1", "--p2p-bind-port", str(self.p2p), "--rpc-bind-port", str(self.port)]
        command += ["--rpc-restricted-bind-port", str(self.restricted), "--no-zmq", "--no-igd", "--allow-local-ip"]
        command += ["--non-interactive", "--hide-my-port", "--log-level", "0,checkpoints:INFO", "--max-connections-per-ip", "50"]
        command += [f"--add-exclusive-node=127.0.0.1:{n.p2p}" for n in to] or ["--out-peers", "0"]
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

    def ask(self, path, params, port=None):
        with OPEN.open(f"http://127.0.0.1:{port or self.port}/{path}", json.dumps(params).encode(), timeout=120) as answer:
            return json.load(answer)

    def rpc(self, method, *, port=None, **params):
        r = self.ask("json_rpc", {"jsonrpc": "2.0", "id": "0", "method": method, "params": params}, port)
        if "error" in r:
            raise RuntimeError(r["error"]["message"])
        return r["result"]

    def info(self, port=None):
        return self.rpc("get_info", port=port)

    def top(self):
        r = self.info()
        return r["height"] - 1, r["top_block_hash"]

    def block(self, height):
        return height, self.rpc("get_block_header_by_height", height=height)["block_header"]["hash"]

    def mine(self, blocks, address=HONEST):
        """With peers, it takes a moment until the node knows that it is synchronized. Before that it does not mine."""
        while blocks:
            made = until(lambda: self.rpc("generateblocks", amount_of_blocks=min(blocks, 50), wallet_address=address).get("blocks"), 60)
            blocks -= len(made)
        return self

    def branch(self, name, gone, blocks):
        """A copy of this stopped node with another chain: the last blocks are gone, and somebody else has mined these instead."""
        other = Node(name, self).start("--offline")
        other.ask("pop_blocks", {"nblocks": gone})
        return other.mine(blocks, EVIL).stop()

    def template(self):
        return self.rpc("get_block_template", wallet_address=HONEST, reserve_size=0)

    def alarms(self):
        return text(self.log).count(ALARM)

    def has_followed(self, seconds):
        return until(lambda: self.info()["followed_time"] >= seconds, 60)

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=120)
        return self


class Wallet:
    """An ombre-wallet-rpc with a new wallet."""

    def __init__(self, node):
        folder = f"{TMP}/wallet"
        os.makedirs(folder)
        command = [f"{BIN}/ombre-wallet-rpc", "--daemon-address", f"127.0.0.1:{node.port}", "--trusted-daemon", "--rpc-bind-port", str(WALLET)]
        command += ["--disable-rpc-login", "--wallet-dir", folder, "--log-file", f"{TMP}/wallet.txt", "--no-initial-sync"]
        self.proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=ENV)
        wallets.append(self)
        if not until(self.answers, 60):
            raise RuntimeError("no answer from ombre-wallet-rpc within 60 s")
        self.rpc("create_wallet", filename="wallet", password="", language="English")
        self.address = self.rpc("get_address")["address"]

    def answers(self):
        try:
            return self.rpc("get_version")
        except OSError:
            return None

    def rpc(self, method, **params):
        data = json.dumps({"jsonrpc": "2.0", "id": "0", "method": method, "params": params}).encode()
        with OPEN.open(f"http://127.0.0.1:{WALLET}/json_rpc", data, timeout=120) as answer:
            r = json.load(answer)
        if "error" in r:
            raise RuntimeError(r["error"]["message"])
        return r["result"]

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=60)


class Signer:
    def __init__(self, number, daemon):
        self.number, self.proc, self.log = number, None, f"{TMP}/signer-{number}.txt"
        file = f"{TMP}/signer-{number}.key"
        with open(os.open(file, os.O_CREAT | os.O_WRONLY, 0o600), "w") as f:
            f.write(KEYS[number].seed.hex() + "\n")
        self.options = [f"--daemon-address=127.0.0.1:{daemon.port}", "--regtest", f"--key-file={file}", *(f"--algorand-api={d.url}" for d in doors)]
        signers.append(self)

    def start(self, *options):
        command = [f"{BIN}/ombre-checkpoint-signer", "run", *self.options, *LIST, f"--test-turn={TURN}", "=".join(LIMIT), *options]
        with open(self.log, "w") as f:
            self.proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, env=ENV)
        return self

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


def refuses(*options):
    """What ombred says when it does not start with these options."""
    code, said = program("ombred", "--data-dir", f"{TMP}/refused", "--offline", "--non-interactive", "--no-zmq", *options)
    return code and said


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


def record(block, prev, *numbers):
    """What a checkpoint holds; both blocks are (height, hash)."""
    message = b"OMBRNOT1\1\3" + b"".join(h.to_bytes(8, "little") + bytes.fromhex(i) for h, i in (block, prev))
    return (message + bytes([len(numbers)]) + b"".join(bytes([i]) + KEYS[i].sign(message) for i in numbers)).hex()


def write_file(node, *blocks):
    with open(f"{node.dir}/fake/checkpoints.json", "w") as f:
        json.dump({"hashlines": [{"height": h, "hash": i} for h, i in blocks]}, f)


def go_on(seconds=40):
    """Five more blocks for the signers. Waits until ombred knows the next checkpoint; says how long that took, or nothing."""
    judge.mine(5)
    began, height = time.monotonic(), (judge.top()[0] - 5) // 5 * 5
    return until(lambda: judge.info()["checkpoint_height"] == height, seconds) and f"height {height} after {time.monotonic() - began:.1f} s"


if not os.path.isfile(WATCH):
    sys.exit(f"{WATCH} not found: run this from the Ombre source folder")
TMP = tempfile.mkdtemp(prefix="ombre-3.25-")
KEYS = [Key(bytes([i + 1]) * 32) for i in range(5)]
LIST = "--test-signer-list", f"1:0:4711:3:{','.join(k.public.hex() for k in KEYS)}"
ALGORAND = Chain(seconds=0.3)
try:
    # 1. Source
    problems = [f"{path}: {n} times instead of once: {s.strip()[:60]!r}" for path, wanted in CHANGES.items() for s in wanted if (n := text(path).count(s)) != 1]
    check(f"source: the {len(CHANGES)} files that matter most are as they should be", not problems, "; ".join(problems[:3]))
    problems = [f"{path}: {s!r}" for path, wanted in NAMED.items() for s in wanted if s not in " ".join(text(path).split())]
    check("the documents name the limit, the file, the options and the messages as the programs do", not problems, "; ".join(problems[:3]))
    built = {"ombred": (CONFIG, WATCH, CHAIN, NODE, HANDLER, RPC_SERVER), "ombre-checkpoint-signer": (CONFIG, LOGIC, PROGRAM)}
    ok = all(os.path.isfile(f"{BIN}/{name}") and os.path.getmtime(f"{BIN}/{name}") > max(map(os.path.getmtime, files)) for name, files in built.items())
    check("ombred and ombre-checkpoint-signer are built, after the last change to these files", ok, BIN)

    # 2. The unit tests and the core tests
    options = f"--data-dir={TMP}/tests/data", f"--gtest_filter={UNIT_TESTS}"
    tests("the unit tests of this commit pass", UNIT, UNIT_FILES, options, r"\[       OK \] (\S+)")
    options = "--generate_and_play_test_data", f"--filter={CORE_TESTS}"
    tests("the core tests of this commit pass", CORE, CORE_FILES, options, r"#TEST# Succeeded (\w+)")

    # 3. Options, and a file that is not whole
    said = [refuses("--testnet", *LIMIT), refuses(*LIMIT)]
    check("another limit works with --regtest only", all(s and "--test-reorg-limit works with --regtest only" in s for s in said))
    wrong = "60", ":20", "60:", "60:20:1", "x:20", "60 20", "-1:20", ":"
    ok = all((s := refuses("--regtest", "--test-reorg-limit", w)) and "Wrong format of --test-reorg-limit" in s for w in wrong)
    check("a wrong one is refused", ok, ", ".join(wrong))
    folders = {"": "--data-dir", "/testnet": "--testnet", "/stagenet": "--stagenet", "/fake": "--regtest"}
    for folder in folders:
        os.makedirs(f"{TMP}/refused{folder}", exist_ok=True)
        with open(f"{TMP}/refused{folder}/checkpoints.json", "w") as f:
            f.write('{"hashlines": [{"height": 7, ')
    networks = [], ["--testnet"], ["--stagenet"], ["--regtest"], ["--disable-dns-checkpoints"], ["--testnet", "--proxy", "127.0.0.1:1"]
    said = [refuses(*network) for network in networks]
    ok = all(s and "Error loading checkpoints from" in s for s in said)
    check("ombred reads checkpoints.json on every network, with or without DNS, and does not start with a broken one", ok)
    for folder in folders:
        os.remove(f"{TMP}/refused{folder}/checkpoints.json")

    # Two chains with ten blocks in common, both dated three days ago: an honest one up to 80, and one up to 130 with more
    # work. Two more leave the honest one 60 and 61 blocks under its top. Nobody changes these; the tests take copies.
    past = time.time() - 3 * DAY
    base = Node("base").start("--offline", at=past).mine(10).stop()
    ours = Node("ours", base).start("--offline", at=past).mine(70)
    tip, honest_block = ours.top(), ours.block(80)
    ours.stop()
    theirs = Node("theirs", base).start("--offline", at=past).mine(120, EVIL)
    false_tip, named = theirs.top(), [theirs.block(h) for h in (40, 60, 100)]
    genesis = theirs.block(0)
    theirs.stop()
    chain_60, chain_61 = ours.branch("chain-60", 60, 65), ours.branch("chain-61", 61, 70)

    # 4. A node that has had its chain for long. `friend` has the same one.
    friend = Node("friend", ours).start(*LIMIT)
    old = Node("old").start(*LIMIT, to=[friend])
    ok = until(lambda: old.top() == tip, 60) and old.has_followed(21)
    check("a node has had its chain for 20 seconds, and knows it", ok, f"{old.info()['followed_time']} s")
    friend.stop()
    other = Node("other-61", chain_61).start(to=[old])
    ok = until(lambda: old.info()["refused_height"] == 89, 60) and old.top() == tip and old.alarms() == 1
    check("it refuses a chain with more work that would undo 61 blocks, and raises the alarm", ok, f"height {old.top()[0]}, refused {old.info()['refused_height']}")
    other.mine(1, EVIL)
    ok = until(lambda: old.info()["refused_height"] == 90, 30) and old.top() == tip and old.alarms() == 1
    check("the next block of that chain changes nothing, and raises no second alarm", ok)
    info = old.info()
    peers = old.rpc("get_connections").get("connections", [])
    ok = len(peers) == 1 and peers[0]["live_time"] >= 1 and not old.rpc("get_bans").get("bans") and info["alt_blocks_count"] == 71
    check("the peer that has sent it stays connected, and is not punished", ok, f"for {peers[0]['live_time']} s" if peers else "")
    ok = info["synchronized"] and info["target_height"] <= 81 and old.template()["height"] == 81
    check("the node goes on mining on its own chain, whose height is its only target", ok, info["target_height"])
    _, said = program("ombred", "--data-dir", f"{TMP}/refused", "--rpc-bind-port", str(old.port), "status")
    limited = old.info(old.restricted)
    ok = (words := "refusing a chain with more work up to height 90") in said and limited["refused_height"] == 90
    ok = ok and limited["followed_time"] == 0 < info["followed_time"]
    check("`status` and get_info name it. A restricted port does not say for how long the node has followed its chain", ok, words)
    other.stop()
    old.stop()

    again = Node("again", old).start(*LIMIT)
    attacker = Node("attacker", theirs).start(to=[again])
    ok = until(lambda: again.info()["refused_height"] == 130, 60) and again.top() == tip
    check("after a restart it refuses a chain at once: the file has kept the count", ok, f"height {again.top()[0]}, refused {again.info()['refused_height']}")
    attacker.stop()

    # It starts again among four peers with the refused chain, and one with its own. Upstream, it would wait for 130 blocks.
    again.stop()
    again_before = Node("again-before", again)
    crowd = [attacker, *(Node(f"crowd-{i}", theirs) for i in range(3))]
    for node in crowd:
        node.start(to=[again])
    friend.start(*LIMIT, to=[again])
    again.start(*LIMIT)
    began = time.monotonic()
    ok = until(lambda: again.info()["refused_height"] == 130 and again.info()["synchronized"], 45)
    took, seconds = time.monotonic() - began, again.info()["followed_time"]
    ok = ok and again.template()["height"] == 81 and until(lambda: again.info()["followed_time"] > seconds + 3, 20) and again.top() == tip
    check("among five peers, four of them on the refused chain, a node that starts again is synchronized, mines, and counts on", ok, f"after {took:.0f} s")
    for node in (*crowd, friend):
        node.stop()

    other = Node("other-60", chain_60).start(to=[again])
    ok = until(lambda: again.top()[0] == 85, 60) and again.info()["refused_height"] == 130
    check("it takes a chain that undoes 60 blocks, and still refuses the other one", ok, f"height {again.top()[0]}")
    again.stop()
    other.stop()

    # 5. What must not count
    new = Node("new").start(*LIMIT, to=[friend.start(*LIMIT)])
    until(lambda: new.top() == tip, 60)
    friend.stop()
    attacker.start(to=[new])
    ok = until(lambda: new.top() == false_tip, 60) and new.info()["followed_time"] < 20 and not new.alarms()
    check("a new node goes by the work, although the blocks are dated three days ago", ok, f"height {new.top()[0]}")
    attacker.stop()
    new.stop()
    shutil.rmtree(new.dir)
    new.start(*LIMIT, to=[friend.start(*LIMIT)])
    ok = until(lambda: new.top() == tip and new.info()["followed_time"] >= 3, 60)
    friend.stop()
    time.sleep(22)
    alone = new.info()["followed_time"]
    new.stop().start(*LIMIT, at=time.time() + 2 * DAY)
    attacker.start(to=[new])
    ok = ok and alone < 10 and until(lambda: new.top() == false_tip, 60) and not new.alarms()
    check("so does one that has been alone for 22 seconds, and then off, and whose clock is two days ahead", ok, f"height {new.top()[0]}, it has counted {alone} s")
    new.stop()
    for name, change in (("lost", lambda data: b""), ("damaged", lambda data: data[:9] + bytes([data[9] ^ 1]) + data[10:])):
        node = Node(name, old)
        path = f"{node.dir}/fake/chain_watch.bin"
        with open(path, "rb") as f:
            data = change(f.read())
        os.remove(path)
        if data:
            with open(path, "wb") as f:
                f.write(data)
        attacker.stop()
        node.start(*LIMIT)
        attacker.start(to=[node])
        ok = until(lambda: node.top() == false_tip, 60) and ("is damaged, so this node begins again" in text(node.log)) == (name == "damaged")
        check(f"when the file is {name}, the node starts all the same, and goes by the work", ok, f"height {node.top()[0]}")
        node.stop()

    # with the real limit, the file is written every ten minutes only, and at the end
    patient = Node("patient", friend)
    os.remove(f"{patient.dir}/fake/chain_watch.bin")
    patient.start(to=[friend.start()])
    ok = patient.has_followed(4)
    patient.stop()
    friend.stop()
    with open(f"{patient.dir}/fake/chain_watch.bin", "rb") as f:
        kept = int.from_bytes(f.read()[8:16], "little")
    check("the end of ombred is the last time that the count is written", ok and 4 <= kept < 60, f"{kept} s")

    # 6. What is stronger than the limit
    attacker.stop()
    old.start(*LIMIT, *LIST, "--keep-alt-blocks")
    attacker.start(to=[old])
    ok = until(lambda: old.info()["refused_height"] == 130, 60)
    old.stop()
    waiting = [Node(f"waiting-{i}", old) for i in range(2)]
    attacker.stop().start(*LIST, "--checkpoint-signer")
    for i in range(3):
        attacker.rpc("submit_checkpoint", record=record(named[2], genesis, i))
    ok = ok and until(lambda: attacker.info()["checkpoint_height"] == 100, 10)
    old.start(*LIMIT, *LIST, "--keep-alt-blocks", to=[attacker])
    ok = ok and until(lambda: old.top() == false_tip, 60) and old.info()["checkpoint_height"] == 100 and old.info()["refused_height"] == 0
    check("a signed checkpoint takes the node along to the chain that it has refused", ok, f"height {old.top()[0]}")
    old.stop()
    surprised = Node("surprised", again)
    shutil.rmtree(surprised.dir)
    shutil.copytree(friend.dir, surprised.dir)
    shutil.copy(f"{waiting[0].dir}/fake/chain_watch.bin", f"{surprised.dir}/fake")
    surprised.start(*LIMIT, *LIST, to=[attacker])
    ok = until(lambda: surprised.top() == false_tip, 60) and surprised.info()["checkpoint_height"] == 100
    check("and to one that it meets together with the checkpoint", ok, f"height {surprised.top()[0]}")
    surprised.stop()

    attacker.stop().start()
    for node, options, blocks in ((waiting[0], ["--no-notary"], named[2:]), (waiting[1], ["--no-notary", "--keep-alt-blocks"], named)):
        write_file(node, *blocks)
        node.start(*LIMIT, *options)
        height = node.top()[0]
        attacker.stop().start(to=[node])
        attacker.mine(1, EVIL)
        ok = until(lambda: node.top() == attacker.top(), 60)
        kept = "and the node has kept the blocks of that chain" if "--keep-alt-blocks" in options else "and the node has to fetch the blocks of that chain"
        lines = f"with {len(blocks)} line{'s' if len(blocks) > 1 else ''}, {kept}"
        check(f"checkpoints.json does the same without any signer: {lines}", ok, f"height {height} at the start, then {node.top()[0]}")
        node.stop()
    attacker.stop()
    left = []
    for height in (1, 2, 4):
        node = Node(f"low-{height}", base)
        write_file(node, (height, "11" * 32))
        left.append(node.start("--offline", "--no-notary").top()[0])
        node.stop()
    check("with one of the first blocks in it, the node goes back as far as the genesis block, and no further", left == [0, 0, 1], f"to the heights {left}")

    # A payment in the refused chain, in a block that the checkpoint takes along. Eight days later, by all clocks, the node's
    # pool does not know it any more. So the switch fails, and the node has to fetch these blocks once more.
    paid = Node("paid", base).start("--offline")
    wallet = Wallet(paid)
    paid.mine(80, wallet.address)
    wallet.rpc("refresh")
    wallet.rpc("transfer", destinations=[{"amount": 10**9, "address": wallet.address}])
    passed_on(paid)
    paid.mine(1, EVIL)
    ok = paid.rpc("get_block_header_by_height", height=91)["block_header"]["num_txes"] == 1
    paid_tip, decided = paid.mine(30, EVIL).top(), paid.block(100)
    wallet.stop()
    paid.stop().start()
    late = Node("late", old)
    shutil.rmtree(late.dir)
    shutil.copytree(again_before.dir, late.dir)
    late.start(*LIMIT, to=[paid])  # without the blocks of the other chains that it has had
    ok = ok and until(lambda: late.info()["refused_height"] == 121 and late.info()["tx_pool_size"] == 1, 60)
    late.stop()
    paid.stop()
    later = time.time() + 8 * DAY
    late.start(*LIMIT, *LIST, "--keep-alt-blocks", "--checkpoint-signer", at=later)
    ok = ok and until(lambda: late.info()["tx_pool_size"] == 0, 60) and late.info()["alt_blocks_count"] == 111
    state = late.rpc("submit_checkpoint", record=record(decided, genesis))["state"]
    left = late.info()["alt_blocks_count"]
    paid.start(at=later, to=[late])
    ok = ok and state == "pending" and left == 80 and until(lambda: late.top() == paid_tip, 120)
    check("eight days later the payments of that chain are forgotten. The checkpoint still counts, and the node fetches them again", ok, f"height {late.top()[0]}")
    late.stop()
    paid.stop()

    # 7. The signers. Three of five are enough, and Algorand is a program of the tests.
    judge = Node("judge").start(*LIMIT, "--offline").mine(10).stop()
    friend = Node("friend-2", judge).start(*LIMIT)
    doors += [Operator(ALGORAND, API_PORT + i) for i in range(3)]
    judge.start(*LIMIT, *LIST, "--checkpoint-signer", "--keep-alt-blocks", to=[friend])
    for i in range(3):
        ALGORAND.fund(KEYS[i].public, 10_000_000)
        Signer(i, judge)
    judge.mine(1)
    code, said = program("ombre-checkpoint-signer", "create-contract", *signers[0].options, "--signers", ",".join(k.public.hex() for k in KEYS))
    LIST = "--test-signer-list", re.search(r"Signer list 1: (\S+)", said)[1]
    judge.stop().start(*LIMIT, *LIST, "--checkpoint-signer", "--keep-alt-blocks", to=[friend])
    wrong = {"--confirm-block=15": "needs the height of a block and its hash", "--confirm-block=15:abc": "needs the height of a block and its hash"}
    wrong |= {"--test-reorg-limit=60": "wrong format of --test-reorg-limit"}
    said = [program("ombre-checkpoint-signer", "status", *signers[0].options, *LIST, option) for option in wrong]
    code, more = program("ombre-checkpoint-signer", "status", "--testnet", f"--key-file={TMP}/signer-0.key", "--test-reorg-limit=60:20")
    ok = all(code and words in output for (code, output), words in zip(said, wrong.values())) and code and "work with --regtest only" in more
    check("ombre-checkpoint-signer refuses wrong options", ok, ", ".join(wrong))
    for s in signers:
        s.start()
    took = go_on()
    check("three of five signers settle a height", took, took or text(signers[0].log)[-300:])

    for door in doors:
        door.down = True
    for _ in range(14):  # block by block, as ombred sees it
        judge.mine(5)
        time.sleep(1.2)
    ok = judge.has_followed(21) and judge.info()["checkpoint_height"] <= judge.top()[0] - 70
    for door in doors:
        door.down = False
    took = ok and go_on()
    check("Algorand is away for 70 blocks. The signers' ombred has seen each of them, so they go on at once", took, took or text(signers[0].log)[-300:])

    for door in doors:
        door.down = True
    last = judge.info()["checkpoint_height"]
    judge.stop()
    friend.stop().start(*LIMIT, "--offline").mine(75).stop().start(*LIMIT)
    judge.start(*LIMIT, *LIST, "--checkpoint-signer", "--keep-alt-blocks", to=[friend])
    until(lambda: judge.top() == friend.top(), 60)
    for door in doors:
        door.down = False
    words = f"After the long pause since height {last}, this signer does not vote yet"
    ok = all(s.says(words) for s in signers) and judge.info()["checkpoint_height"] == last and judge.info()["followed_time"] < 20
    check("75 blocks have come while ombred was off: nobody votes, and they say why", ok, text(signers[0].log).strip().rpartition("\n")[2][-170:])
    for s in signers:
        s.stop()
    code, said = program("ombre-checkpoint-signer", "status", *signers[0].options, *LIST, "=".join(LIMIT))
    option = re.search(r"If the other signers have the same block there: (--confirm-block=(\d+):[0-9a-f]{64})\n", said)
    ok = code == 1 and option and judge.block(int(option[2]))[1] == option[1][-64:] and re.search(r"ombred has followed its chain:   0 h 0 min, block by block\n", said)
    check("`status` says for how long ombred has followed its chain, and names a block to compare", ok, option and option[1][:40] + "…")
    false_option = f"{option[1][:-64]}{honest_block[1]}"
    signers[0].start(option[1])
    signers[1].start(option[1])
    signers[2].start(false_option)
    ok = signers[2].says("this signer does not vote: ombred does not have the confirmed block") and judge.has_followed(21)
    time.sleep(2)
    ok = ok and judge.info()["checkpoint_height"] == last
    check("whoever has confirmed a block of another chain does not vote, even when the time is over", ok, f"last checkpoint {judge.info()['checkpoint_height']}")
    signers[2].stop().start()
    height = (judge.top()[0] - 5) // 5 * 5
    ok = until(lambda: judge.info()["checkpoint_height"] == height, 40)
    check("with a third one everything goes on", ok, f"height {height}")
    took = go_on()
    check("and the next height needs no confirmation", took, took)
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
