#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.28 check. Standard library only; needs Python 3.15 or newer.
# Commit 3.28 is about what people see on the day of a launch. Nothing is wrong then, but ombred said so in two cases:
#   - For an hour and a half it looks back to a time when there were no blocks. So it warned every 90 seconds that the
#     node may be cut off or under attack.
#   - Whoever mines before block 1 is there found one block 1 after another. All of them are refused, because block 1 has
#     to hold the claims. Now the miner waits and says so, and it begins with block 2 by itself.
# The check:
#   1. source: the changes are in place, and ombred is built after them;
#   2. two minutes after testnet's launch block 1 is still missing: a miner with `auto` threads says what it waits for,
#      finds nothing, keeps to one thread and leaves the processor alone;
#   3. block 1 arrives: the miner goes on with block 2 by itself;
#   4. three nodes that have got these blocks from the first one, with three clocks. Six minutes after the launch there is
#      no warning. After 28 minutes one speaks of the last 20 minutes, and after a day one of the last 90: when no blocks
#      come, a node still says so.
# Everything runs on 127.0.0.1, on a testnet of its own. The programs' clocks show the launch (clock.py), on any day.
# It takes about three minutes.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.28-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.28-check.py build/release/bin)
import sys

if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
sys.dont_write_bytecode = True
import argparse, importlib.util, json, os, re, shutil, subprocess, tempfile, time
import urllib.request
import clock

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs")
args = p.parse_args()
BIN = os.path.abspath(args.bin)
TOOL, MINER, CORE = "utils/ombre/block1.py", "src/cryptonote_basic/miner.cpp", "src/cryptonote_core/cryptonote_core.cpp"
# file: what the commit puts there, once
CHANGES = {
    CORE: ("      if (time_boundary < launch)",),
    MINER: (
        "    return height == 1 && m_nettype != FAKECHAIN && !get_config(m_nettype).BLOCK1_CLAIMS_TX_HASH.empty();\n",
        "    if (is_claims_block(m_height)) // there is nothing to measure yet\n",
        "      if (is_claims_block(height))",
    ),
}
WAITS = "Nobody can mine block 1, because it holds the claims. The miner waits for it and begins with block 2. Launch: 2027-01-03 10:00:00 UTC"
P2P, RPC = 28500, 28540  # first ports
MINUTE, DAY = 60, 24 * 60 * 60
# The miner's threads do without RandomX's dataset of 2 GB. It would only take memory and time here.
ENV = {**os.environ, "LANG": "en", "OMBRE_RANDOMX_UMASK": "4"}
OPEN = urllib.request.build_opener(urllib.request.ProxyHandler({}))
results, nodes = [], []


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
    """An ombred on testnet, whose clock shows `at` when it starts. A block takes one hash."""

    def __init__(self, name):
        self.name, self.dir, self.log = name, f"{TMP}/{name}", f"{TMP}/{name}.txt"
        self.p2p, self.port, self.proc = P2P + len(nodes), RPC + len(nodes), None
        nodes.append(self)

    def start(self, *options, at):
        command = [f"{BIN}/ombred", "--testnet", "--fixed-difficulty", "1", "--data-dir", self.dir, "--p2p-bind-ip", "127.0.0.1"]
        command += ["--p2p-bind-port", str(self.p2p), "--rpc-bind-port", str(self.port), "--no-zmq", "--no-igd", "--non-interactive"]
        command += ["--allow-local-ip", "--max-connections-per-ip", "50"]
        with open(self.log, "a") as f:
            self.proc = subprocess.Popen(
                [*command, *options], stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, env={**ENV, **clock.environment(at)}
            )

        def answers():
            if self.proc.poll() is not None:
                raise RuntimeError(f"{self.name} stopped with exit code {self.proc.returncode}: {text(self.log)[-300:]}")
            try:
                return self.height()
            except OSError:
                return None

        if not until(answers, 120):
            raise RuntimeError(f"no RPC answer from {self.name} within 120 s")
        return self

    def ask(self, path, **params):
        with OPEN.open(f"http://127.0.0.1:{self.port}/{path}", json.dumps(params).encode(), timeout=120) as answer:
            return json.load(answer)

    def height(self):
        return self.ask("get_info")["height"]

    def seconds_worked(self):
        """What its threads have used of the processor."""
        with open(f"/proc/{self.proc.pid}/stat") as f:
            return sum(map(int, f.read().rpartition(")")[2].split()[11:13])) / os.sysconf("SC_CLK_TCK")

    def warnings(self):
        return re.findall(r"There were (\d+)(?: or more)? blocks in the last (\d+) minutes", text(self.log))

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=120)
        return self


def block1(*options):
    """utils/ombre/block1.py, right after the launch."""
    env = {**ENV, **clock.environment(LAUNCH + 2 * MINUTE)}
    r = subprocess.run([sys.executable, TOOL, *options], capture_output=True, text=True, timeout=600, env=env)
    return r.returncode, r.stdout + r.stderr


if not os.path.isfile(TOOL):
    sys.exit(f"{TOOL} not found: run this from the Ombre source folder")
spec = importlib.util.spec_from_file_location("block1", TOOL)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)
WALLET, LAUNCH = tool.synthetic_testnet_keys()[0]["address"], clock.get_launch()
TMP = tempfile.mkdtemp(prefix="ombre-3.28-")
try:
    # 1. Source
    problems = [f"{path}: {n} times instead of once: {s.strip()[:60]!r}" for path, wanted in CHANGES.items() for s in wanted if (n := text(path).count(s)) != 1]
    check("source: the miner knows the claims block, and the warning knows the launch", not problems, "; ".join(problems[:3]))
    ok = os.path.isfile(f"{BIN}/ombred") and os.path.getmtime(f"{BIN}/ombred") > max(map(os.path.getmtime, CHANGES))
    check("ombred is built, after the last change to these files", ok, BIN)

    # 2. The launch was two minutes ago, but block 1 is not there yet
    first = Node("first").start("--offline", at=LAUNCH + 2 * MINUTE)
    said = first.ask("start_mining", miner_address=WALLET, threads_count=0, do_background_mining=False, ignore_battery=True)["status"]
    ok = said == "OK" and until(lambda: WAITS in text(first.log), 10)
    check("who mines without block 1 is told what the miner waits for", ok, said)
    time.sleep(3)
    before = first.seconds_worked()
    time.sleep(12)  # `auto` looks after ten seconds whether another thread helps
    worked, status, log = first.seconds_worked() - before, first.ask("mining_status"), text(first.log)
    ok = status["active"] and first.height() == 1 and "Found block" not in log and "failed verification" not in log
    check("meanwhile it finds no block that everybody would refuse", ok, f"{log.count('Found block')} found")
    ok = status["threads_count"] == 1 and "Mining autodetection" not in log and worked < 4
    check("it leaves the processor alone, and starts no other threads", ok, f"{worked:.1f} s of 12 s, {status['threads_count']} threads")

    # 3. Block 1 is there
    claims, block = f"{TMP}/claims.txt", f"{TMP}/block1.hex"
    block1("synthetic-testnet", "--out", claims)
    code, output = block1("mine", "--network", "testnet", "--manifest", claims, "--daemon", f"127.0.0.1:{first.port}", "--out", block)
    if code == 0:
        code, output = block1("submit", "--network", "testnet", "--block", block, "--daemon", f"127.0.0.1:{first.port}")
    ok = code == 0 and until(lambda: first.height() >= 4, 20)
    first.ask("stop_mining")
    log = text(first.log)
    ok = ok and "at height 2 for difficulty" in log and "at height 1 for difficulty" not in log and "failed verification" not in log
    check("when block 1 arrives, the miner goes on with block 2 by itself", ok, f"height {first.height()}" if code == 0 else output.strip()[-200:])
    first.stop()

    # 4. The first node has nobody ahead of it, so it does not look at the block rate. Those that get their blocks from it do,
    # every 90 seconds. By then it is less than ten minutes after the launch for the first of them, and less than 30 for the next.
    first.start("--add-exclusive-node", "127.0.0.1:1", at=LAUNCH + 4 * MINUTE)
    clocks = {"six-minutes": 6 * MINUTE, "28-minutes": 28 * MINUTE, "a-day": DAY}
    others = [Node(name).start("--add-exclusive-node", f"127.0.0.1:{first.p2p}", at=LAUNCH + after) for name, after in clocks.items()]
    height = first.height()
    check("three more nodes get the blocks from the first one", until(lambda: all(n.height() == height for n in others), 60), f"height {height}")
    new, later, much_later = others
    until(lambda: later.warnings() and much_later.warnings(), 120)
    time.sleep(3)
    check("six minutes after the launch nobody warns that there were too few blocks", not new.warnings(), new.warnings()[:1] or "")
    check("after 28 minutes a node without new blocks speaks of the last 20 minutes only", set(later.warnings()) == {("0", "20")}, later.warnings()[:1])
    check("and after a day of the last 90, as before", set(much_later.warnings()) == {("0", "90")}, much_later.warnings()[:1])
finally:
    for node in nodes:
        node.stop()
    if all(results):
        shutil.rmtree(TMP, ignore_errors=True)
    else:
        print(f"      the logs are in {TMP}")

passed = sum(results)
print(f"\nALL {passed} CHECKS PASSED" if passed == len(results) else f"\n{len(results) - passed} of {len(results)} checks FAILED")
sys.exit(passed != len(results))
