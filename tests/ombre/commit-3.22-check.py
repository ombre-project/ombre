#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.22 check. Standard library only; needs Python 3.15 or newer.
# Commit 3.22 brings the node's part of the signed checkpoints that docs/SIGNED_CHECKPOINTS.md specifies: five signers
# agree on a block every five blocks, and with three signatures no ombred undoes it any more. --regtest takes a list of
# test keys from the command line. The first list of a real network, testnet's, has come with commit 3.24.
# The check:
#   1. source: the changes are in place, and the programs are built after them;
#   2. the unit tests and the core tests of the commit pass;
#   3. without a list, ombred knows no checkpoint and refuses the options for tests; options that contradict each other;
#   4. what one node does with single signatures, complete checkpoints, wrong ones and too many. Its peers are made of
#      Python, and so are the signatures, so that two implementations of Ed25519 have to agree;
#   5. a chain with more work: it wins without a checkpoint, and loses against one; also after a restart, for a new node,
#      and for one that has followed the wrong chain. A node with --no-notary goes by the work alone;
#   6. three signers, each with its own node: submit_checkpoint, and how their signatures come together;
#   7. a checkpoint of an old list; and three stolen keys that sign as many checkpoints as they can.
# Everything runs on 127.0.0.x with private chains, so it needs Linux. The keys are public. It takes about three minutes.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.22-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.22-check.py build/release/bin)
# --build FOLDER is the test build folder that holds unit_tests and core_tests (default build/tests).
import sys

if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import argparse, hashlib, json, os, re, shutil, signal, socket, struct, subprocess, tempfile, threading, time
import urllib.request

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs")
p.add_argument("--build", default="build/tests", help="test build folder (default build/tests)")
args = p.parse_args()
BIN = os.path.abspath(args.bin)
UNIT, CORE = (os.path.abspath(os.path.join(args.build, "tests", name, name)) for name in ("unit_tests", "core_tests"))
CLASS, CHAIN, NODE = (
    "src/checkpoints/signed_checkpoints.cpp",
    "src/cryptonote_core/blockchain.cpp",
    "src/cryptonote_core/cryptonote_core.cpp",
)
HANDLER, RPC_SERVER = "src/cryptonote_protocol/cryptonote_protocol_handler.inl", "src/rpc/core_rpc_server.cpp"
UNIT_TESTS, CORE_TESTS = "signed_checkpoints*:checkpoint_protocol*", "signed_checkpoint_*"
# what each test program tests, and with which files
UNIT_FILES = CLASS, HANDLER, "tests/unit_tests/signed_checkpoints.cpp", "tests/unit_tests/node_server.cpp"
CORE_FILES = CLASS, CHAIN, "tests/core_tests/signed_checkpoints.cpp"
# file: what the commit puts there, once
CHANGES = {
    CLASS: (
        "  std::vector<signer_list> signed_checkpoints::get_lists(network_type nettype)\n",
        "    if (body.height <= m_seen && !more)\n",
        "      if (!is_valid(signature.second, message, list->keys[signature.first]))\n",
    ),
    CHAIN: (
        "  if (m_final_checkpoint && block_height <= m_final_checkpoint->height)\n",
        "    if (m_pending_checkpoint && m_pending_checkpoint->hash == id)\n",
        "    else if(m_final_checkpoint && alt_chain.front().height <= m_final_checkpoint->height)\n",
    ),
    NODE: ("      m_pprotocol->relay_checkpoint(arg, source);\n",),
    HANDLER: (
        "        drop_connection_with_score(context, P2P_IP_FAILS_BEFORE_BLOCK + 1, false);\n",
        "    if (lacks_final_checkpoint(arg))\n",
        "    hshd.checkpoint_height = m_core.get_last_checkpoint();\n",
    ),
    RPC_SERVER: ("    if (!m_core.is_checkpoint_signer())\n",),
}
P2P, RPC, RESTRICTED = 28500, 28540, 28580  # first ports, one of each per node
HONEST = "2BwZrhenZr64886T7196doS9GPMzexD9gXpsZJDwVjeRVdFCSoHnv7KPbBeGpzJBzHRCAs9UxqeoyFQMYbqSWYTfJHDQ7xP"
EVIL = "2Divp5KzFCL9wRF6BA9paQ1EWFshNnKhXM3qz6Mo3JGDE2YG3xyzVutMStEicxbQGRfrYvAAYxH6Fe8rnD56EaNwUkBFvSq"
NETWORK_ID = bytes.fromhex("3d45bd2cf79d7744cb1c68d223a7bfef")  # --regtest uses the main network's
APP_ID, DAY = 4711, 24 * 60 * 60
ENV = {**os.environ, "LANG": "en"}
OPEN = urllib.request.build_opener(urllib.request.ProxyHandler({}))
results, nodes, peers = [], [], []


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


# --- Ed25519 (RFC 8032). Slow and not safe against observers, which does not matter: everybody knows these keys.
Q, ORDER = 2**255 - 19, 2**252 + 27742317777372353535851937790883648493
D = -121665 * pow(121666, -1, Q) % Q


def add(a, b):
    x, y = (a[1] - a[0]) * (b[1] - b[0]) % Q, (a[1] + a[0]) * (b[1] + b[0]) % Q
    t, z = 2 * a[3] * b[3] * D % Q, 2 * a[2] * b[2] % Q
    e, f, g, h = y - x, z - t, z + t, y + x
    return e * f % Q, g * h % Q, f * g % Q, e * h % Q


def times(n, point):
    total = (0, 1, 1, 0)
    while n:
        if n & 1:
            total = add(total, point)
        point, n = add(point, point), n >> 1
    return total


def encode(point):
    x, y = (c * pow(point[2], -1, Q) % Q for c in point[:2])
    return (y | (x & 1) << 255).to_bytes(32, "little")


def number(*data):
    return int.from_bytes(hashlib.sha512(b"".join(data)).digest(), "little")


BASE_X, BASE_Y = 15112221349535400772501151409588531511454012693041857206046113283949847762202, 4 * pow(5, -1, Q) % Q
BASE = (BASE_X, BASE_Y, 1, BASE_X * BASE_Y % Q)


class Signer:
    """The key whose seed is one byte, 32 times: the same ones as in the unit tests."""

    def __init__(self, i):
        digest = hashlib.sha512(bytes([i + 1]) * 32).digest()
        self.secret = int.from_bytes(digest[:32], "little") & (1 << 254) - 8 | 1 << 254
        self.prefix, self.public = digest[32:], encode(times(self.secret, BASE))

    def sign(self, message):
        r = number(self.prefix, message) % ORDER
        point = encode(times(r, BASE))
        s = (r + number(point, self.public, message) * self.secret) % ORDER
        return point + s.to_bytes(32, "little")


def body(block, prev, signer_list=1):
    """The 90 bytes that are signed; both blocks are (height, hash)."""
    return b"OMBRNOT1" + bytes([signer_list, 3]) + b"".join(h.to_bytes(8, "little") + bytes.fromhex(i) for h, i in (block, prev))


def record(message, *signers, keys=0):
    parts = [bytes([i]) + SIGNERS[keys + i].sign(message) for i in sorted(signers)]
    return message + bytes([len(parts)]) + b"".join(parts)


def list_option(signer_list=1, first_height=0, keys=0):
    public = ",".join(s.public.hex() for s in SIGNERS[keys : keys + 5])
    return "--test-signer-list", f"{signer_list}:{first_height}:{APP_ID + signer_list}:3:{public}"


# --- What the nodes say to each other: Levin packets that hold Monero's portable storage
def varint(n):
    size = 0 if n < 64 else 1 if n < 2**14 else 2 if n < 2**30 else 3
    return (n << 2 | size).to_bytes(1 << size, "little")


def pack(value):
    match value:
        case dict():
            fields = (bytes([len(k)]) + k.encode() + pack(v) for k, v in value.items())
            return b"\x0c" + varint(len(value)) + b"".join(fields)
        case bytes():
            return b"\x0a" + varint(len(value)) + value
        case list():  # of sections
            return b"\x8c" + varint(len(value)) + b"".join(pack(v)[1:] for v in value)
        case (kind, n):
            return bytes([kind]) + n.to_bytes({5: 8, 6: 4, 7: 2, 8: 1}[kind], "little")


def u64(n):
    return 5, n


STORAGE = bytes.fromhex("011101010101020101")


def store(value):
    return STORAGE + pack(value)[1:]


def unpack(data):
    at = len(STORAGE)

    def take(n):
        nonlocal at
        at += n
        return data[at - n : at]

    def size():
        first = data[at]
        return int.from_bytes(take(1 << (first & 3)), "little") >> 2

    def section():
        return {take(take(1)[0]).decode(): entry(take(1)[0]) for _ in range(size())}

    def entry(kind):
        if kind & 0x80:
            return [entry(kind & 0x7F) for _ in range(size())]
        match kind:
            case 10:
                return take(size())
            case 12:
                return section()
        return int.from_bytes(take({1: 8, 2: 4, 3: 2, 4: 1, 5: 8, 6: 4, 7: 2, 8: 1, 9: 8, 11: 1}[kind]), "little")

    return section()


HEAD = "<QQ?IiII"
LEVIN, HANDSHAKE, TIMED_SYNC, FLAGS, CHECKPOINT = 0x0101010101012101, 1001, 1002, 1007, 2011
ASK_BLOCKS, BLOCKS, ASK_CHAIN, CHAIN = 2003, 2004, 2006, 2007


class Peer:
    """A peer that sends and receives checkpoints. It has the same blocks as the node, or those of another one."""

    def __init__(self, node, host="127.0.0.2", checkpoint=0, blocks_of=None):
        self.received, self.stated, self.closed = [], None, False
        self.blocks, self.wanted = {}, b""
        info = (blocks_of or node).info()
        if blocks_of:
            blocks = (blocks_of.rpc("get_block", height=h) for h in range(info["height"]))
            self.blocks = {bytes.fromhex(b["block_header"]["hash"]): bytes.fromhex(b["blob"]) for b in blocks}
        self.data = {
            "current_height": u64(info["height"]),
            "cumulative_difficulty": u64(info["cumulative_difficulty"]),
            "cumulative_difficulty_top64": u64(0),
            "top_id": bytes.fromhex(info["top_block_hash"]),
            "top_version": (8, node.rpc("hard_fork_info")["version"]),
            "checkpoint_height": u64(checkpoint),
        }
        self.socket = socket.create_connection(("127.0.0.1", node.p2p), 20, (host, 0))
        self.socket.settimeout(None)
        me = {"network_id": NETWORK_ID, "peer_id": u64(int.from_bytes(os.urandom(8)) | 1), "my_port": (6, 0)}
        self.packet(HANDSHAKE, {"node_data": {**me, "support_flags": (6, 1)}, "payload_data": self.data}, True)
        threading.Thread(target=self.listen, daemon=True).start()
        peers.append(self)
        if not until(lambda: self.stated is not None or self.closed, 20) or self.closed:
            raise RuntimeError(f"no handshake with {node.name}")

    def packet(self, command, value, ask=False, answer=False):
        data = value if isinstance(value, bytes) else store(value)
        head = struct.pack(HEAD, LEVIN, len(data), ask, command, 1 if answer else 0, 2 if answer else 1, 1)
        self.socket.sendall(head + data)

    def send(self, blob):
        """A record; False if the node has closed the connection."""
        try:
            self.packet(CHECKPOINT, {"record": blob})
        except OSError:
            self.closed = True
        return not self.closed

    def hand_over(self):
        """The blocks that the node has asked for last."""
        blocks = [{"block": self.blocks[self.wanted[i : i + 32]]} for i in range(0, len(self.wanted), 32)]
        self.packet(BLOCKS, {"blocks": blocks, "current_blockchain_height": self.data["current_height"]})

    def read(self, n):
        data = b""
        while len(data) < n:
            if not (more := self.socket.recv(n - len(data))):
                raise OSError("closed")
            data += more
        return data

    def listen(self):
        try:
            while True:
                _, size, ask, command, _, flags, _ = struct.unpack(HEAD, self.read(struct.calcsize(HEAD)))
                data = self.read(size)
                if command == HANDSHAKE and flags & 2:
                    self.stated = unpack(data)["payload_data"].get("checkpoint_height", 0)
                elif command == TIMED_SYNC and ask:
                    self.packet(TIMED_SYNC, {"payload_data": self.data}, answer=True)
                elif command == FLAGS and ask:
                    self.packet(FLAGS, {"support_flags": (6, 1)}, answer=True)
                elif command == ASK_CHAIN and self.blocks:
                    entry = {"start_height": u64(0), "total_height": self.data["current_height"], "m_block_ids": b"".join(self.blocks)}
                    self.packet(CHAIN, entry)
                elif command == ASK_BLOCKS:
                    self.wanted = unpack(data)["blocks"]
                elif command == CHECKPOINT:
                    blob = unpack(data)["record"]
                    self.received.append(blob)
                    if blob[90] >= 3:  # complete: from now on it states this one, as a node does
                        self.data["checkpoint_height"] = 5, int.from_bytes(blob[10:18], "little")
        except OSError, struct.error:
            self.closed = True

    def gets(self, blob, seconds=20):
        """Waits for a record, and forgets it and those before it."""
        if not until(lambda: blob in self.received, seconds):
            return False
        del self.received[: self.received.index(blob) + 1]
        return True

    def close(self):
        self.socket.close()


class Node:
    def __init__(self, name, copy_of=None):
        self.name, self.dir, self.proc = name, f"{TMP}/{name}", None
        self.log, self.p2p = f"{TMP}/{name}.txt", P2P + len(nodes)
        self.port, self.restricted = RPC + len(nodes), RESTRICTED + len(nodes)
        if copy_of:
            shutil.copytree(copy_of.dir, self.dir)
        nodes.append(self)

    def start(self, *options, to=(), keep=True):
        """Starts ombred. It connects to these nodes only; others may connect to it, unless it is --offline."""
        command = [f"{BIN}/ombred", "--regtest", "--fixed-difficulty", "1", "--data-dir", self.dir]
        command += ["--keep-fakechain"] if keep else []
        command += ["--p2p-bind-ip", "127.0.0.1", "--p2p-bind-port", str(self.p2p), "--rpc-bind-port", str(self.port)]
        command += ["--rpc-restricted-bind-port", str(self.restricted), "--no-zmq", "--no-igd", "--allow-local-ip"]
        command += ["--non-interactive", "--hide-my-port", "--log-level", "0,checkpoints:INFO", "--max-connections-per-ip", "50"]
        for node in to:
            command += ["--add-exclusive-node", f"127.0.0.1:{node.p2p}"]
        if not to:
            command += ["--out-peers", "0"]
        with open(self.log, "a") as f:
            self.proc = subprocess.Popen(
                [*command, *options], stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, env=ENV
            )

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
        order = urllib.request.Request(f"http://127.0.0.1:{port or self.port}/json_rpc", data)
        with OPEN.open(order, timeout=120) as answer:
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

    def checkpoint(self):
        """Heights of the last final checkpoint and of the pending one; the two methods must agree."""
        a, b = self.info(), self.rpc("get_checkpoint", port=self.restricted)
        names = "checkpoint_height", "checkpoint_hash", "checkpoint_pending"
        if any(a[n] != b[n] for n in names):
            return f"get_info says {[a[n] for n in names]}, get_checkpoint {[b[n] for n in names]}"
        if a["checkpoint_height"] and self.block(a["checkpoint_height"])[1] != a["checkpoint_hash"]:
            return "another block than on the main chain"
        return a["checkpoint_height"], a["checkpoint_pending"]

    def mine(self, blocks, address):
        while blocks:
            blocks -= len(self.rpc("generateblocks", amount_of_blocks=min(blocks, 50), wallet_address=address)["blocks"])
        return self

    def alarms(self):
        return text(self.log).count("CHECKPOINT ALARM")

    def connected_to(self, node):
        return any(c["address"].endswith(f":{node.p2p}") for c in self.rpc("get_connections").get("connections", []))

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=120)
        return self


def refuses(*options):
    """What ombred says when it does not start with these options."""
    command = [f"{BIN}/ombred", "--data-dir", f"{TMP}/refused", "--offline", "--non-interactive", "--no-zmq", *options]
    r = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60, env=ENV)
    return r.returncode != 0 and re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", r.stdout + r.stderr)


def tests(name, program, sources, command, passed):
    if not os.path.isfile(program):
        return check(name, False, f"{program} not found: build it first")
    if os.path.getmtime(program) < max(map(os.path.getmtime, sources)):
        return check(name, False, f"{program} is older than the source files: build it again")
    os.makedirs(f"{TMP}/tests/data", exist_ok=True)
    r = subprocess.run(
        [program, *command],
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


if not os.path.isfile(CLASS):
    sys.exit(f"{CLASS} not found: run this from the Ombre source folder")
TMP = tempfile.mkdtemp(prefix="ombre-3.22-")
SIGNERS = [Signer(i) for i in range(10)]

try:
    # 1. Source
    problems = [
        f"{path}: {n} times instead of once: {s.strip()[:50]!r}"
        for path, wanted in CHANGES.items()
        for s in wanted
        if (n := text(path).count(s)) != 1
    ]
    check(f"source: the {len(CHANGES)} files that matter most are as they should be", not problems, "; ".join(problems[:3]))
    ombred = f"{BIN}/ombred"
    built = os.path.isfile(ombred) and os.path.getmtime(ombred) > max(map(os.path.getmtime, CHANGES))
    check("ombred is built, after the last change to these files", built, ombred)

    # 2. The unit tests and the core tests
    options = f"--data-dir={TMP}/tests/data", f"--gtest_filter={UNIT_TESTS}"
    tests("the unit tests of this commit pass", UNIT, UNIT_FILES, options, r"\[       OK \] (\S+)")
    options = "--generate_and_play_test_data", f"--filter={CORE_TESTS}"
    tests("the core tests of this commit pass", CORE, CORE_FILES, options, r"#TEST# Succeeded (\w+)")

    # 3. Options
    said = refuses("--testnet", *list_option())
    check("a list from the command line works with --regtest only", said and "works with --regtest only" in said)
    said = refuses("--regtest", "--test-signer-list", "1:0:1:3:abc")
    check("a wrong list is refused", said and "Wrong format of --test-signer-list" in said)
    said = refuses("--regtest", "--no-notary", "--checkpoint-signer")
    check("so are --no-notary and --checkpoint-signer together", said and "contradict each other" in said)

    # Two chains: 1 to 10 in common, then an honest one up to 40, and another one up to 80 with more work
    # ombred mines without peers when it is offline
    base = Node("base").start("--offline", *list_option()).mine(10, HONEST)
    ok = base.checkpoint() == (0, 0) and base.rpc("get_checkpoint")["record"] == ""
    base.stop()
    honest = Node("honest", base).start("--offline", *list_option()).mine(30, HONEST)
    good, tip = {h: honest.block(h) for h in range(10, 41)}, honest.top()
    evil = Node("evil", base).start("--offline", "--no-notary").mine(70, EVIL)
    false_tip = evil.top()
    evil.stop()
    plain = Node("plain", base).start()
    said = plain.rpc("get_checkpoint")
    ok = ok and plain.checkpoint() == (0, 0) and said["app_id"] == 0 and not said["record"]
    check("without a list, or without signatures, there is no checkpoint", ok, said)
    plain.stop()
    check("and nothing is written", not os.path.exists(f"{plain.dir}/fake/signed_checkpoints.bin"))

    # 4. One node, and its peers. `watcher` sees what the node passes on.
    honest.stop().start(*list_option())
    watcher, sender = Peer(honest), Peer(honest, "127.0.0.3")
    check("a node without a checkpoint says so in the handshake", watcher.stated == 0, watcher.stated)
    message = body(good[15], good[10])
    for signers, together in (((0,), (0,)), ((3,), (0, 3))):
        sender.send(record(message, *signers))
        ok = watcher.gets(record(message, *together)) and honest.checkpoint() == (0, 0)
        check(f"signature {signers[0]} is passed on, with all that are known: {list(together)}", ok)
    sender.send(record(message, 1))
    whole = record(message, 0, 1, 3)
    ok = watcher.gets(whole) and until(lambda: honest.checkpoint() == (15, 0), 10)
    check("the third one makes it complete, and the checkpoint is final", ok, honest.checkpoint())
    said = honest.rpc("get_checkpoint")
    check("get_checkpoint has its record and the contract", said["record"] == whole.hex() and said["app_id"] == APP_ID + 1)
    late = Peer(honest, "127.0.0.4")
    check("a peer that has no checkpoint gets it with the handshake", late.stated == 15 and late.gets(whole))
    late = Peer(honest, "127.0.0.4", checkpoint=15)
    sender.send(record(message, 4))
    sender.send(record(body(good[10], honest.block(5)), 0, 1, 2))
    sender.send(record(body((41, tip[1]), good[15]), 0))
    time.sleep(2)
    check("nobody gets what is older, above the last block, or already there", not watcher.received + late.received)

    # one stolen key: two blocks for one height. Later, the good block gets its three signatures
    wrong = (20, "77" * 32)
    sender.send(record(body(wrong, good[15]), 2))
    ok = watcher.gets(record(body(wrong, good[15]), 2)) and honest.alarms() == 0
    for block in ((20, "66" * 32), (20, "55" * 32), good[20]):
        sender.send(record(body(block, good[15]), 2))
    ok = ok and until(lambda: honest.alarms(), 10)
    time.sleep(1)
    check("two blocks for one height raise one alarm, and go no further", ok and honest.alarms() == 1 and not watcher.received)
    whole = record(body(good[20], good[15]), 0, 1, 2)
    sender.send(whole)
    ok = watcher.gets(whole) and until(lambda: honest.checkpoint() == (20, 0), 10)
    check("a complete checkpoint counts all the same, and is passed on", ok, honest.checkpoint())

    # three stolen keys: the chain that they sign lacks the last final checkpoint
    sender.send(record(body((25, "44" * 32), (18, "33" * 32)), 2, 3, 4))
    ok = until(lambda: honest.alarms() == 2, 10) and honest.checkpoint() == (20, 0)
    check("one that contradicts the last final one is refused, with an alarm", ok, honest.checkpoint())
    late = Peer(honest, "127.0.0.4")
    check("and nobody gets it from here", late.stated == 20 and late.gets(whole) and not late.received)
    watcher.received.clear()
    whole = record(body(good[30], good[20]), 1, 2, 3)
    sender.send(whole)
    ok = watcher.gets(whole) and until(lambda: honest.checkpoint() == (30, 0), 10)
    check("the next good one is final", ok, honest.checkpoint())

    # peers that do not keep to the rules
    bad = Peer(honest, "127.0.0.5")
    bad.send(whole[:-1])
    ok = until(lambda: bad.closed, 10) and Peer(honest, "127.0.0.5")
    check("a record in a wrong format closes the connection, and no more than that", ok)
    bad = Peer(honest, "127.0.0.6")
    sent = sum(bad.send(whole) for _ in range(60))
    time.sleep(1)
    ok = sent == 60 and not bad.closed
    bad.send(whole)
    check("so does the 61st record within a minute", ok and until(lambda: bad.closed, 10), f"{sent} before")
    bad, spoiled = Peer(honest, "127.0.0.7"), bytearray(record(body(good[35], good[30]), 0))
    spoiled[120] ^= 1
    bad.send(bytes(spoiled))
    until(lambda: bad.closed, 10)
    bans = {b["host"]: b["seconds"] for b in honest.rpc("get_bans").get("bans", [])}
    ok = bad.closed and list(bans) == ["127.0.0.7"] and DAY - 60 < bans["127.0.0.7"] <= DAY
    check("a wrong signature blocks the peer for a day", ok, bans)
    ok = honest.info()["status"] == "OK" and not watcher.closed and not sender.closed
    check("the honest peers are still connected", ok)

    command = [f"{BIN}/ombred", "--data-dir", f"{TMP}/status", "--rpc-bind-port", str(honest.port), "status"]
    said = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60, env=ENV).stdout
    check("ombred status names the last checkpoint", ", checkpoint 30, " in said, said.strip().splitlines()[-1][-50:])

    # 5. A chain with more work
    honest.stop()
    node = Node("control", honest)
    os.remove(f"{node.dir}/fake/signed_checkpoints.bin")
    evil.start("--no-notary")
    node.start(*list_option(), to=[evil])
    ok = until(lambda: node.top() == false_tip, 60)
    check("without a checkpoint, the chain with more work wins", ok, node.top()[0])
    node.stop()

    # the same, but the checkpoint comes while the blocks of the other chain are on their way
    node = Node("race", honest)
    os.remove(f"{node.dir}/fake/signed_checkpoints.bin")
    node.start(*list_option())
    late = Peer(node, "127.0.0.4", blocks_of=evil)
    ok = until(lambda: late.wanted, 20)
    Peer(node).send(record(body(good[20], good[10]), 1, 2, 3))
    ok = ok and until(lambda: node.checkpoint() == (20, 0), 10)
    late.hand_over()
    time.sleep(3)
    ok = ok and not late.closed and node.top() == tip and node.info()["alt_blocks_count"] == 0
    check("a checkpoint overtakes blocks of another chain: they are ignored, and their sender is not punished", ok, node.top()[0])
    node.stop()

    honest.start(*list_option(), to=[evil])
    check("the last checkpoint is final right after a restart", honest.checkpoint() == (30, 0), honest.checkpoint())
    ok = until(lambda: honest.connected_to(evil), 60)
    time.sleep(10)
    ok = ok and honest.top() == tip and honest.connected_to(evil) and honest.info()["alt_blocks_count"] == 0
    check("a node with a final checkpoint does not even ask for the blocks of the other chain", ok, honest.top()[0])
    ok = evil.top() == false_tip and evil.checkpoint() == (0, 0)
    check("one with --no-notary goes by the work alone", ok, evil.top()[0])

    # a node on the wrong chain hears of the checkpoint first, and of the right chain later
    other = Node("other", evil.stop())
    evil.start("--no-notary")
    honest.stop()
    other.start(*list_option(), to=[honest])
    Peer(other).send(whole)
    ok = until(lambda: other.checkpoint() == (0, 30), 10)
    time.sleep(3)
    ok = ok and other.checkpoint() == (0, 30) and other.top() == false_tip
    check("a checkpoint whose block is not there is pending, and the node keeps its chain", ok, other.checkpoint())
    other.stop().start(*list_option(), to=[honest])
    check("it still is after a restart", other.checkpoint() == (0, 30), other.checkpoint())
    honest.start(*list_option(), to=[evil])
    began = time.monotonic()
    ok = until(lambda: other.top() == tip and other.checkpoint() == (30, 0), 90)
    took = f"from block {false_tip[0]} back to {other.top()[0]}, {time.monotonic() - began:.0f} s after the first contact"
    check("when a peer has the block, the node switches to its chain, with less work", ok, took)
    ok = "signed checkpoint is found in alternative chain on height 30" in text(other.log)
    check("its log says why", ok)
    other.stop()

    # a node on the wrong chain that hears of both at once, and an empty one that has a false friend
    second = Node("second", evil.stop()).start(*list_option(), to=[honest])
    evil.start("--no-notary")
    fresh = Node("fresh").start(*list_option(), to=[evil, honest])
    for node, what in ((second, "one that meets the right chain and the checkpoint at once"), (fresh, "a new one with a false friend")):
        ok = until(lambda: node.top() == tip and node.checkpoint() == (30, 0), 120)
        check(f"{what} follows it, too", ok, f"block {node.top()[0]}, checkpoint {node.checkpoint()}")
    second.stop()
    evil.stop()
    fresh.stop()

    # 6. Three signers, each with a node, and `honest` as somebody else's
    a, b, c = (Node(f"signer-{i}", honest.stop()) for i in range(3))
    a.start(*list_option(), "--checkpoint-signer")
    b.start(*list_option(), "--checkpoint-signer", to=[a])
    c.start(*list_option(), "--checkpoint-signer", to=[a, b])
    honest.start(*list_option(), to=[c])
    until(lambda: honest.connected_to(c) and c.connected_to(a) and c.connected_to(b) and b.connected_to(a), 60)
    watcher = Peer(a, checkpoint=30)
    message = body(good[35], good[30])
    decision = record(message).hex()
    said = honest.error("submit_checkpoint", record=decision)
    check("submit_checkpoint needs --checkpoint-signer", "without --checkpoint-signer" in said, said)
    said = a.error("submit_checkpoint", port=a.restricted, record=decision)
    check("and does not exist on a restricted port", "Method not found" in said, said)
    said = [a.error("submit_checkpoint", record=r) for r in ("zz", decision[:-2], body(good[35], good[30], 2).hex() + "00")]
    ok = said[0] == said[1] == "This is not the record of a checkpoint" and "not in force" in said[2]
    check("it takes nothing but records under the right list", ok, "; ".join(said))
    said = a.rpc("submit_checkpoint", record=decision)
    ok = (said["state"], said["signatures"]) == ("final", 0) and a.checkpoint() == (35, 0)
    ok = ok and a.rpc("get_checkpoint")["record"] == decision and Peer(a, "127.0.0.3", checkpoint=30).stated == 30
    check("a decision is final for the signer's own node at once, but not complete", ok, said)
    said = a.rpc("submit_checkpoint", record=record(body((37, "22" * 32), good[35]), 0).hex())
    time.sleep(1)
    ok = (said["state"], said["signatures"]) == ("pending", 0) and not watcher.received
    check("a signature for a block that this node does not have goes nowhere", ok, said)
    said = a.error("submit_checkpoint", record=record(message, 0, keys=5).hex())
    check("neither does a wrong one", "Wrong signature" in said, said)
    counts = []
    for i, node in enumerate((a, b, c)):
        until(lambda: node.rpc("submit_checkpoint", record=decision)["signatures"] == i, 10)
        counts.append(node.rpc("submit_checkpoint", record=record(message, i).hex())["signatures"])
    whole, everybody = record(message, 0, 1, 2), (a, b, c, honest)
    ok = until(lambda: all(n.rpc("get_checkpoint")["record"] == whole.hex() for n in everybody), 10)
    ok = ok and counts == [1, 2, 3] and watcher.gets(whole)
    check("their signatures come together on all nodes", ok, f"{counts}, {[n.checkpoint() for n in everybody]}")
    watcher.received.clear()
    message = body(good[40], good[35])
    a.rpc("submit_checkpoint", record=record(message, 0).hex())
    ok = watcher.gets(record(message, 0))
    said = a.rpc("submit_checkpoint", record=record(message, 0).hex())
    check("a signer may send his signature again, and it is passed on again", ok and watcher.gets(record(message, 0)), said)
    for node in (a, b, c):
        node.stop()

    # 7. The old list ended below the stored checkpoint, which is somebody's false one, for example
    honest.stop()
    honest.start(*list_option(), *list_option(2, 34, 5))
    ok = honest.checkpoint() == (0, 0) and "does not count any more" in text(honest.log)
    check("a stored checkpoint of an old list does not count where the new one is in force", ok, honest.checkpoint())
    sender = Peer(honest, "127.0.0.3")
    sender.send(record(body(good[40], good[35], 2), 1, 2, 4, keys=5))
    ok = until(lambda: honest.checkpoint() == (40, 0), 10) and honest.rpc("get_checkpoint")["app_id"] == APP_ID + 2
    check("the new signers' checkpoint does", ok, honest.checkpoint())
    gone = Node("gone", honest.stop()).start("--offline", *list_option(), *list_option(2, 34, 5), keep=False)
    ok = gone.top()[0] == 0 and gone.checkpoint() == (0, 0)
    check("without --keep-fakechain, a private chain starts again, and without a checkpoint", ok, gone.checkpoint())
    gone.stop()
    honest.start(*list_option(), *list_option(2, 34, 5))

    # three stolen keys sign 400 checkpoints at once, and eight peers send them
    friend = Node("friend", base).start(*list_option(), *list_option(2, 34, 5), to=[honest])
    until(lambda: friend.top() == tip and friend.checkpoint() == (40, 0), 60)
    flood = [record(body((h, f"{h:064x}"), good[40], 2), 0, 1, 2, keys=5) for h in range(100, 500)]
    crowd = [Peer(honest, f"127.0.0.{20 + i}") for i in range(8)]
    for i, blob in enumerate(flood):
        crowd[i // 50].send(blob)
    until(lambda: honest.checkpoint() == (40, 499), 20)
    time.sleep(3)
    ok = honest.checkpoint() == (40, 499) and honest.top() == tip and friend.connected_to(honest)
    said = f"{honest.checkpoint()}, {friend.checkpoint()}, connected: {friend.connected_to(honest)}"
    check("a flood of complete checkpoints does not part two honest nodes", ok and friend.checkpoint()[1] >= 100, said)
    ok = honest.mine(1, HONEST) and until(lambda: friend.top() == honest.top() == (41, honest.top()[1]), 60)
    check("and their chain goes on", ok, friend.top()[0])
    ok = until(lambda: friend.checkpoint() == (40, 499), 90)
    check("the 60-second sync brings the last of them", ok, friend.checkpoint())
except Exception as e:
    check("test run completed", False, f"{type(e).__name__}: {e}, line {e.__traceback__.tb_lineno}")
finally:
    for peer in peers:
        peer.close()
    for node in nodes:
        try:
            node.stop()
        except subprocess.TimeoutExpired:
            node.proc.kill()

failed = results.count(False)
if failed:
    print(f"\n{failed} of {len(results)} checks FAILED. Logs kept in {TMP}")
    sys.exit(1)
shutil.rmtree(TMP, ignore_errors=True)
print(f"\nALL {len(results)} CHECKS PASSED")
