#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.26 check. Standard library only; needs Python 3.15 or newer.
# Commit 3.26 brings the bonds of checkpoint signers from outside, as docs/SIGNED_CHECKPOINTS.md specifies them. Such a
# signer shows with a reserve proof that he holds some outputs, and his signature counts only on chains that have not
# spent them. The check:
#   1. source: the changes are in place, the programs are built after them, and the documents name the same words;
#   2. the unit tests and the core tests of the commit pass;
#   3. signer lists that ombred must refuse: wrong proofs, the same coins twice, too few signers without a bond;
#   4. two outsiders with real wallets, one with hidden amounts and one with block rewards: from which block on their
#      signatures count; a new node, a restart, and signatures for blocks that nobody has;
#   5. a wallet that keeps the outputs, and spends them later on one of two chains: which chain the nodes take, also
#      when they have forgotten a payment in the other one;
#   6. all five signers with their programs, until both bonds are spent and the keys of two more signers are stolen.
# Since commit 3.27, two of the three signatures must be from exempt signers.
# Everything runs on 127.0.0.1 with private chains. The signers' keys are public, and the wallets are new ones. It takes
# about six minutes.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.26-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.26-check.py build/release/bin)
# --build FOLDER is the test build folder that holds unit_tests and core_tests (default build/tests).
import sys

if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
sys.dont_write_bytecode = True
import argparse, json, os, re, shutil, subprocess, tempfile, time
import urllib.request
import clock
from algorand import Chain, Key, Operator, assemble, signed

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs")
p.add_argument("--build", default="build/tests", help="test build folder (default build/tests)")
args = p.parse_args()
BIN = os.path.abspath(args.bin)
UNIT, CORE = (os.path.abspath(os.path.join(args.build, "tests", name, name)) for name in ("unit_tests", "core_tests"))
BONDS, LISTS = "src/cryptonote_core/signer_bonds.cpp", "src/checkpoints/signed_checkpoints.cpp"
CHAIN, WATCH = "src/cryptonote_core/blockchain.cpp", "src/cryptonote_core/chain_watch.cpp"
RPC_SERVER, LOGIC, CONTRACT = "src/rpc/core_rpc_server.cpp", *(f"src/checkpoint_signer/{n}" for n in ("signer.cpp", "contract.teal"))
UNIT_TESTS = "signer_bonds*:signed_checkpoints*:bonds_test*:checkpoint_signer*:chain_watch*"
CORE_TESTS = "sign*"  # signed_checkpoint_... and signer_bond_...
UNIT_FILES = BONDS, LISTS, WATCH, LOGIC, *(f"tests/unit_tests/{n}.cpp" for n in ("signer_bonds", "signed_checkpoints", "checkpoint_signer", "chain_watch"))
CORE_FILES = BONDS, LISTS, CHAIN, "tests/core_tests/signed_checkpoints.cpp"
# file: what the commit puts there, once
CHANGES = {
    BONDS: (
        "        if (height + m_age > end.height)\n",
        "    if (!spent.empty() && db.height() - 1 - common > m_deepest)\n      return state::deep;\n",
        "    if (found == state::unknown || found == state::deep)\n",
        "          if (!outputs.insert({out.txid, out.index}).second || !images.insert(out.key_image).second)\n",
    ),
    LISTS: (
        "      claim &last = m_claims[{list->number, get_set(known)}];\n",
        "    std::vector<clock::time_point> &relayed = certain ? m_relayed : m_claims_relayed[{list->number, get_set(known)}];\n",
        "          list.keys.size() < list.bonds.size() + std::max<size_t>(list.threshold, signer_list::LEAST_EXEMPT)))\n",
    ),
    CHAIN: (
        "  if (!list || (!branch.empty() && branch.back().height != claim.body.height))\n",
        "      const checkpoint_state state = switch_to_signed_checkpoint(*decision, good_claim.get_ptr());\n",
        "    m_signed_checkpoints.accept(claim);\n",
        "    m_signed_checkpoints.set_out(list ? list->number : 0, std::move(out));\n",
    ),
    WATCH: ("    if (get_hash(m_firm_height) != m_firm_hash)\n",),
    RPC_SERVER: ("    const bool open = !checkpoints.may_follow(record.body);\n",),
    LOGIC: (
        "    if (ready && (here || voted))\n",
        "      if (!known || !counts)\n",
        "    return info.top > std::max(state.latest.height, info.final_height) + m_pause.blocks;\n",
    ),
}
SPECIFICATION, GUIDE = "docs/SIGNED_CHECKPOINTS.md", "docs/CHECKPOINT_SIGNER.md"
# what the documents must name, as the programs do it
NAMED = {
    SPECIFICATION: ("number:first_height:app_id:threshold:bond:signer,signer,", "KEY/exempt", "KEY/ADDRESS/PROOF", "ReserveProofV2")
    + ("ombre-signer-bond:1:NETWORK:LIST:KEY", "10,000 blocks", "get_checkpoint", "signers"),
    GUIDE: ("ombre-signer-bond:1:NETWORK:LIST:KEY", "get_reserve_proof", "This signer's bond does not count, so he does not vote:")
    + ("still has too few signatures that count for it", "checkpoints.json", "it does not count, an output is spent"),
}
P2P, RPC, RESTRICTED, API_PORT, WALLET = 28500, 28540, 28580, 28620, 28630  # first ports
HONEST = "2BwZrhenZr64886T7196doS9GPMzexD9gXpsZJDwVjeRVdFCSoHnv7KPbBeGpzJBzHRCAs9UxqeoyFQMYbqSWYTfJHDQ7xP"
EVIL = "2Divp5KzFCL9wRF6BA9paQ1EWFshNnKhXM3qz6Mo3JGDE2YG3xyzVutMStEicxbQGRfrYvAAYxH6Fe8rnD56EaNwUkBFvSq"
COIN, BOND = 10**9, 90  # OMB that a signer from outside has to hold here
LIMIT = "--test-reorg-limit", "1000:20"
TURN = 400  # milliseconds, instead of ten seconds
DAY = 24 * 60 * 60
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
    """An ombred on --regtest. `copy_of` is a stopped one whose chain it begins with."""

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

    def rpc(self, method, *, port=None, **params):
        data = json.dumps({"jsonrpc": "2.0", "id": "0", "method": method, "params": params}).encode()
        with OPEN.open(f"http://127.0.0.1:{port or self.port}/json_rpc", data, timeout=120) as answer:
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

    def top(self):
        r = self.info()
        return r["height"] - 1, r["top_block_hash"]

    def block(self, height):
        return height, self.rpc("get_block_header_by_height", height=height)["block_header"]["hash"]

    def final(self):
        return self.info()["checkpoint_height"]

    def mine(self, blocks, address=HONEST):
        """With peers, it takes a moment until the node knows that it is synchronized. Before that it does not mine."""
        while blocks:
            made = until(lambda: self.rpc("generateblocks", amount_of_blocks=min(blocks, 50), wallet_address=address).get("blocks"), 60)
            blocks -= len(made)
        return self

    def counting(self, height=0, port=None):
        """The signers whose signatures count in this block."""
        said = self.rpc("get_checkpoint", port=port, **({"height": height} if height else {}))["signers"]
        return "".join(str(i) for i, s in enumerate(said) if s["counts"])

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

    def at(self, node):
        """From now on it looks at this node's chain."""
        self.rpc("set_daemon", address=f"127.0.0.1:{node.port}", trusted=True)
        self.rpc("refresh")
        return self

    def prove(self, number, amount=BOND, signer_list=1):
        """What the operator of an outside signer does: the message is in docs/CHECKPOINT_SIGNER.md."""
        message = f"ombre-signer-bond:1:fakechain:{signer_list}:{KEYS[number].public.hex()}"
        return self.rpc("get_reserve_proof", all=False, account_index=0, amount=amount * COIN, message=message)["signature"]

    def outputs(self):
        """What he still has, the biggest ones first."""
        found = self.rpc("incoming_transfers", transfer_type="available").get("transfers", [])
        return sorted(found, key=lambda t: -t["amount"])

    def freeze(self, count):
        self.kept = [t["key_image"] for t in self.outputs()[:count]]
        for image in self.kept:
            self.rpc("freeze", key_image=image)

    def spend_kept(self, to):
        for image in self.kept:
            self.rpc("thaw", key_image=image)
        return self.rpc("sweep_all", address=to)["tx_hash_list"]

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

    def start(self):
        command = [f"{BIN}/ombre-checkpoint-signer", "run", *self.options, *LIST, f"--test-turn={TURN}", "=".join(LIMIT)]
        with open(self.log, "w") as f:
            self.proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, env=ENV)
        return self

    def status(self):
        return program("ombre-checkpoint-signer", "status", *self.options, *LIST, "=".join(LIMIT))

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
    code, said = program("ombred", "--regtest", "--data-dir", f"{TMP}/refused", "--offline", "--non-interactive", "--no-zmq", *options)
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


def exempt(number):
    return f"{KEYS[number].public.hex()}/exempt"


def outsider(number, address, proof):
    return f"{KEYS[number].public.hex()}/{address}/{proof}"


def list_option(*members, bond=BOND, signer_list=1, app_id=4711):
    return "--test-signer-list", f"{signer_list}:0:{app_id}:3:{bond}:{','.join(members)}"


def go_on(rounds=1, seconds=40):
    """Five more blocks for each round. Waits for the signers' next checkpoint; says how long the last one took, or nothing."""
    for _ in range(rounds):
        judge.mine(5)
        began, height = time.monotonic(), (judge.top()[0] - 5) // 5 * 5
        if not until(lambda: judge.final() == height, seconds):
            return ""
        took = f"height {height} after {time.monotonic() - began:.1f} s"
        if rounds > 1:
            time.sleep(max(0, began + 11 - time.monotonic()))  # a node takes six new checkpoints of a signer within a minute
    return took


if not os.path.isfile(BONDS):
    sys.exit(f"{BONDS} not found: run this from the Ombre source folder")
TMP = tempfile.mkdtemp(prefix="ombre-3.26-")
KEYS = [Key(bytes([i + 1]) * 32) for i in range(9)]
ALGORAND = Chain(seconds=0.3)
try:
    # 1. Source
    problems = [f"{path}: {n} times instead of once: {s.strip()[:60]!r}" for path, wanted in CHANGES.items() for s in wanted if (n := text(path).count(s)) != 1]
    check(f"source: the {len(CHANGES)} files that matter most are as they should be", not problems, "; ".join(problems[:3]))
    problems = [f"{path}: {s!r}" for path, wanted in NAMED.items() for s in wanted if s not in " ".join(text(path).split())]
    check("the documents name the list, the message and what the programs say", not problems, "; ".join(problems[:3]))
    built = {"ombred": (BONDS, LISTS, CHAIN, WATCH, RPC_SERVER), "ombre-checkpoint-signer": (LISTS, LOGIC)}
    ok = all(os.path.isfile(f"{BIN}/{name}") and os.path.getmtime(f"{BIN}/{name}") > max(map(os.path.getmtime, files)) for name, files in built.items())
    check("ombred and ombre-checkpoint-signer are built, after the last change to these files", ok, BIN)

    # 2. The unit tests and the core tests
    options = f"--data-dir={TMP}/tests/data", f"--gtest_filter={UNIT_TESTS}"
    tests("the unit tests of this commit pass", UNIT, UNIT_FILES, options, r"\[       OK \] (\S+)")
    options = "--generate_and_play_test_data", f"--filter={CORE_TESTS}"
    tests("the core tests of this commit pass", CORE, CORE_FILES, options, r"#TEST# Succeeded (\w+)")

    # 3. Two outsiders with a wallet each. The first one holds two outputs with hidden amounts, the second one five block rewards.
    base = Node("base").start("--offline")
    first, second = Wallet(base, "first"), Wallet(base, "second")
    base.mine(85, first.address)
    first.rpc("refresh")
    first.rpc("transfer", destinations=[{"amount": n * COIN, "address": first.address} for n in (50, 60)])
    passed_on(base)
    base.mine(8, second.address)  # the first one of these, 86, holds the payment
    base.mine(647)
    first.rpc("refresh")
    second.rpc("refresh")
    proofs = first.prove(3), second.prove(4)
    ok = [t["amount"] // COIN for t in first.outputs()[:2]] == [60, 50]
    found = [w.rpc("check_reserve_proof", address=w.address, message=f"ombre-signer-bond:1:fakechain:1:{KEYS[i].public.hex()}", signature=proof)
             for i, w, proof in zip((3, 4), (first, second), proofs)]  # fmt: skip
    ok = ok and all(f["good"] and f["total"] >= BOND * COIN and not f["spent"] for f in found)
    check("two outsiders' wallets prove that they hold the bond", ok, ", ".join(f"{f['total'] / COIN:.3f} OMB" for f in found))
    three = [exempt(i) for i in range(3)]
    good = outsider(3, first.address, proofs[0]), outsider(4, second.address, proofs[1])
    LIST = list_option(*three, *good)
    base.stop()

    # What must not be in a list. ombred does not need the outputs for this.
    other_address = first.rpc("create_address", account_index=0)["address"]
    cases = {
        "the proof of another signer": (list_option(*three, outsider(3, second.address, proofs[1]), good[1]), "signer 3 of list 1: the proof is not for this address alone, or not for the message ombre-signer-bond:1:fakechain:1:" + KEYS[3].public.hex()),
        "one for another list": (list_option(*three, *good, signer_list=2), "signer 3 of list 2: the proof is not for this address alone, or not for the message"),
        "the same coins for two signers": (list_option(*three, good[0], outsider(4, first.address, first.prove(4))), "signer 4 of list 1: an output is there twice"),
        "six outputs": (list_option(*three, good[0], outsider(4, second.address, second.prove(4, 101))), "signer 4 of list 1: the proof must be for one to 5 outputs"),
        "a subaddress": (list_option(*three, outsider(3, other_address, proofs[0]), good[1]), "signer 3 of list 1: it takes a primary address of this network"),
        "half a proof": (list_option(*three, outsider(3, first.address, proofs[0][:300]), good[1]), "signer 3 of list 1: "),
        "two exempt signers only": (list_option(*three[:2], *good), "too few signers without a bond"),
        "nine signers": (list_option(*(exempt(i) for i in range(5, 9)), *three, *good), "too many signers"),
        "no sum": (list_option(*three, *good, bond=0), "Wrong format of --test-signer-list"),
        "a bond in a list without a sum": (("--test-signer-list", f"1:0:4711:3:{','.join([*three, *good])}"), "Wrong format of --test-signer-list"),
    }  # fmt: skip
    wrong = [name for name, (options, words) in cases.items() if not (said := refuses(*options)) or words not in said]
    check(f"ombred refuses {len(cases)} wrong lists, and says why", not wrong, f"not so: {', '.join(wrong)}" if wrong else ", ".join(cases))

    # 4. From which block on the signatures count
    door = Node("door", base).start(*LIST, "--checkpoint-signer")
    far = Node("far", base).start(*LIST, to=[door])
    genesis, top = door.block(0), door.top()[0]
    found = [door.counting(h) for h in (85, 685, 686, 689, 690)]
    check("a signature counts when the outputs have 600 blocks on top, and not one block earlier", found == ["012", "012", "0123", "0123", "01234"], found)
    said = door.rpc("get_checkpoint", port=door.restricted)
    ok = said["height"] == top and [s["exempt"] for s in said["signers"]] == [True] * 3 + [False] * 2 and [s["key"] for s in said["signers"]] == [k.public.hex() for k in KEYS[:5]]
    ok = ok and door.rpc("get_checkpoint", height=600)["signers"][3]["bond"] == "an output is not there, or less than 600 blocks old"
    ok = ok and "greater than current top block height" in door.error("get_checkpoint", height=top + 1)
    check("get_checkpoint says whose signatures count, for the last block or for any other one", ok, said["height"])
    states = [door.submit(door.block(685), genesis, 0, 1, 3), door.submit(door.block(700), genesis), door.submit(door.block(700), genesis, 0), door.submit(door.block(700), genesis, 1)]
    ok = states == [("pending", 3), ("pending", 0), ("pending", 1), ("pending", 2)] and door.final() == far.final() == 0
    check("neither a bond that is too young, nor the contract's word, nor two signatures make a checkpoint final", ok, states)
    state = door.submit(door.block(700), genesis, 3)
    ok = state == ("final", 3) and until(lambda: far.final() == 700, 20)
    check("the outsider's signature is the third one, and other nodes find the same", ok, state)
    states = [door.submit(door.block(705), door.block(700), *numbers) for numbers in ((0, 3, 4), (1,))]
    ok = states == [("pending", 3), ("final", 4)] and until(lambda: far.final() == 705, 20)
    check("with both of them it takes two exempt signers", ok, states)
    said = door.rpc("get_checkpoint")
    check("get_checkpoint goes by the last final checkpoint then", said["height"] == 705 and door.counting() == "01234", said["height"])
    new = Node("new").start(*LIST, to=[far])
    ok = until(lambda: new.top()[0] == top and new.final() == 705, 120)
    check("a new node gets these signatures first and the chain later, and finds the same", ok, f"block {new.top()[0]}, checkpoint {new.final()}")
    new.stop()
    ok = far.stop().start("--offline", *LIST).final() == 705
    check("after a restart, the checkpoint is final at once", ok, far.final())
    far.stop().start(*LIST, to=[door])

    # two exempt keys and an outsider can sign for blocks that nobody has, and nobody can judge that
    until(lambda: door.rpc("get_connections").get("connections"), 20)
    states = {door.submit((h, f"{h:064x}"), genesis, 0, 2, 3) for h in range(10**6, 10**6 + 200)}
    time.sleep(2)
    ok = states == {("pending", 3)} and door.final() == far.final() == 705 and len(door.rpc("get_connections")["connections"]) == 1
    state = door.submit(door.block(710), door.block(705), 1, 2, 4)
    ok = ok and until(lambda: far.final() == 710, 20) and state == ("final", 3)
    check("200 checkpoints without a block hold up neither the next good one, nor the nodes that pass them on", ok, f"{states}, then {state}")
    far.stop()

    # 5. A wallet that keeps the outputs, as the guide says: it can spend all the rest
    first.at(door).freeze(2)
    second.at(door).freeze(5)
    first.rpc("sweep_all", address=second.address)
    door.mine(1)
    first.rpc("refresh")
    top = door.top()[0]
    ok = len(first.outputs()) == 2 and door.counting(top) == "01234"
    check("frozen outputs stay when the wallet spends all the others, and the bond with them", ok, f"{first.rpc('get_balance')['balance'] / COIN:.0f} OMB left")
    checkpoint = door.block(710)
    door.stop()

    # Two chains from here on. On one of them the first outsider spends his bond, and has 6 blocks, later 15. The other one has
    # 10 blocks, and a payment in the first one.
    spent = Node("spent", door).start("--offline", *LIST)
    first.at(spent).spend_kept(second.address)
    spent.mine(6)
    first.rpc("refresh")  # when it sees another chain later, it has the outputs again
    found = [spent.counting(top + i) for i in (0, 1, 6)]
    ok = found == ["01234", "0124", "0124"] and spent.rpc("get_checkpoint", height=top + 1)["signers"][3]["bond"] == "an output is spent"
    check("from the block on that spends one of them, the signature does not count any more. Below it, it still does", ok, found)
    here, tip = spent.block(top + 5), spent.top()
    spent.stop()
    longer = Node("longer", spent).start("--offline", *LIST).mine(9, EVIL)
    longer_tip = longer.top()
    longer.stop()
    kept = Node("kept", door).start("--offline", *LIST)
    second.at(kept).rpc("transfer", destinations=[{"amount": COIN, "address": first.address}])
    passed_on(kept)
    kept.mine(10)
    second.rpc("refresh")
    there, kept_tip = kept.block(top + 8), kept.top()
    ok = kept.rpc("get_block_header_by_height", height=top + 1)["block_header"]["num_txes"] == 1 and kept.counting(top + 10) == "01234"
    kept.stop()

    judge = Node("fork-1", kept).start(*LIST, "--checkpoint-signer", "--keep-alt-blocks")
    spent.start(*LIST, to=[judge])
    ok = ok and until(lambda: judge.info()["alt_blocks_count"] == 6, 60)
    spent.stop()
    state = judge.submit(here, checkpoint, 0, 1, 3)
    ok = ok and state == ("pending", 3) and judge.top() == kept_tip and judge.final() == 710
    ok = ok and f"Too few signatures count for block <{here[1]}> at height {here[0]}: 2 of 3. Signer 3: an output is spent" in text(judge.log)
    check("three signatures for the chain that has spent the bond are not enough, and the node stays where it is", ok, state)
    state = judge.submit(here, checkpoint, 2)
    ok = state == ("final", 4) and judge.top() == tip and judge.final() == here[0]
    check("with a third signature that counts, it switches to this chain, with less work", ok, f"{state}, from block {kept_tip[0]} back to {judge.top()[0]}")
    judge.stop()

    judge = Node("fork-2", kept).start("--offline", *LIST, "--checkpoint-signer")
    state = judge.submit(there, checkpoint, 0, 1, 3)
    ok = state == ("final", 3)
    judge.stop().start(*LIST)
    other = Node("other", longer).start(*LIST, to=[judge])
    ok = ok and until(lambda: other.top() == kept_tip and other.final() == there[0], 60)
    check("on the chain that has not spent it, the same three signatures count, and nodes come over from the longer one", ok, f"from block {longer_tip[0]} back to {other.top()[0]}")
    other.stop()
    judge.stop()

    # The same once more, but the node has had these blocks for eight days, and its pool has forgotten the payment
    late = Node("late", longer).start("--no-notary", "--keep-alt-blocks")
    friend = Node("friend", kept).start("--no-notary", to=[late])
    ok = until(lambda: late.info()["alt_blocks_count"] == 10 and late.info()["tx_pool_size"] == 1, 60)
    friend.stop()
    late.stop()
    later = time.time() + 8 * DAY
    late.start(*LIST, "--keep-alt-blocks", at=later)
    ok = ok and until(lambda: late.info()["tx_pool_size"] == 0, 60) and late.info()["alt_blocks_count"] == 10 and late.top() == longer_tip
    judge.start(*LIST, at=later, to=[late])
    ok = ok and until(lambda: late.top() == kept_tip and late.final() == there[0], 120)
    ok = ok and f"Block <{there[1]}> at height {there[0]} is signed, but block" in text(late.log) and "below it lacks transactions, so it has to come again" in text(late.log)
    check("a node that has forgotten a payment of that chain fetches the blocks again, and then decides", ok, f"from block {longer_tip[0]} back to {late.top()[0]}")
    late.stop()
    judge.stop()

    # 6. All five signers with their programs. Algorand is a program of the tests, with the real contract.
    doors += [Operator(ALGORAND, API_PORT + i) for i in range(3)]
    judge = Node("judge", base).start("--offline", *LIMIT, "--checkpoint-signer", *LIST)
    for i in range(5):
        ALGORAND.fund(KEYS[i].public, 10_000_000)
        Signer(i, judge)
    code, said = program("ombre-checkpoint-signer", "create-contract", *signers[0].options, "--signers", ",".join([*three, *good]), f"--bond={BOND}")
    app_id = int(re.search(r"Signer list 1: 1:0:(\d+):", said)[1])
    LIST = list_option(*three, *good, app_id=app_id)
    judge.stop().start("--offline", *LIMIT, "--checkpoint-signer", *LIST)
    for s in signers:
        s.start()
    took = go_on(3)
    voted = [text(s.log).count("Voted for") for s in signers]
    check("the five signers settle three heights, and each of them votes", took and all(voted), f"{took}, votes: {voted}")
    code, said = signers[3].status()
    check("`status` shows an outsider that his bond counts", code == 0 and f"Bond of {BOND}.000000000 OMB: it counts\n" in said, said[-300:] if code else "")

    first.at(judge).spend_kept(second.address)
    judge.mine(1)
    words = "This signer's bond does not count, so he does not vote: an output is spent"
    took = go_on(3)
    ok = took and signers[3].says(words) and not any(words in text(s.log) for s in signers if s.number != 3)
    check("he spends it: he does not vote any more and says why, and the other four go on", ok, took)
    code, said = signers[3].status()
    check("`status` says so, too", code == 1 and f"Bond of {BOND}.000000000 OMB: it does not count, an output is spent\n" in said, f"exit code {code}")
    second.at(judge).spend_kept(first.address)
    judge.mine(1)
    took = go_on(3)  # he looks after his bond when it is his turn
    ok = took and signers[4].says(words) and judge.counting(judge.top()[0]) == "012"
    check("so does the other one, and three exempt signers are left. They are enough", ok, took)

    # Now somebody has the keys of signers 0 and 1, too. With one of the outsiders he decides on a block of his own chain. The
    # contract cannot know that this vote should not count.
    for i in (0, 1, 3):
        signers[i].stop()
    latest = judge.block(judge.final())
    thief = Node("thief", judge.stop()).start("--offline", "--checkpoint-signer", *LIST)
    thief_blocks = thief.top()[0] - latest[0]
    with OPEN.open(f"http://127.0.0.1:{thief.port}/pop_blocks", json.dumps({"nblocks": thief_blocks}).encode(), timeout=60):
        pass
    thief.mine(12, EVIL)
    false_block = thief.block(latest[0] + 5)
    judge.start("--offline", *LIMIT, "--checkpoint-signer", *LIST).mine(15)
    tip = judge.top()
    judge.stop().start(*LIMIT, "--checkpoint-signer", "--keep-alt-blocks", *LIST)
    vote = next(v for k, v in assemble(text(CONTRACT))[1].items() if k.startswith("vote("))
    for i in (0, 1, 3):
        fields = {"type": "appl", "apid": app_id, "fee": 1000, "fv": ALGORAND.round - 5, "lv": ALGORAND.round + 50, "gen": ALGORAND.id, "gh": ALGORAND.hash}
        ALGORAND.send(signed(KEYS[i], apaa=[vote, bytes.fromhex(latest[1]), false_block[0].to_bytes(8), bytes.fromhex(false_block[1])], **fields))
    ok = until(lambda: ALGORAND.app(app_id)[b"latest"][8:40].hex() == false_block[1], 10)
    state = thief.submit(false_block, latest, 0, 1, 3)
    thief.stop().start("--checkpoint-signer", *LIST, to=[judge])
    ok = ok and until(lambda: judge.info()["alt_blocks_count"] == 12, 60) and state[0] == "pending"
    words = f"The signers have decided on block {false_block[1]} at height {false_block[0]}, which ombred does not have on its main chain yet"
    ok = ok and all(signers[i].says(words) for i in (2, 4))
    time.sleep(3)
    ok = ok and judge.top() == tip and judge.final() == latest[0] and not any(f"Signed block {false_block[1]}" in text(s.log) for s in signers)
    check("a spent bond and two stolen keys decide on a false block: no signer signs it, and no node follows", ok, f"block {judge.top()[0]}, checkpoint {judge.final()}")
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
