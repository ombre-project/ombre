#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.16 check, version 3 (version 2 waits until ombred can put the first payment into a block; version 3 leaves
# out the tests that commit 3.30 added at the end of wallet_pool.cpp). Standard library only; needs Python 3.15 or newer.
# Commit 3.16 brings four wallet fixes by woodser to Ombre. Monero's 0.18 releases up to v0.18.5.5 do not have them;
# its master has the first three, by pull requests #11428, #11381 and #11603, and the fourth is proposed as #11665:
#   - the reader of old wallet caches (and of the peer list) checks the length that a file gives for its signature
#     before it makes room for it. A damaged cache could make the wallet fill gigabytes of memory first;
#   - the amount and fee of an outgoing transaction are corrected when the wallet learns of more of its spent inputs,
#     as a view-only wallet does when key images are imported in parts. And when a refresh fails after the node has
#     listed its pool, the wallet asks for the whole pool again: until then it asked only for what was new since that
#     list, and did not see the pool's transactions until they were mined;
#   - when a sent transaction fails, an input that another, mined transaction has spent stays spent. Two wallets with
#     one seed can spend the same output; the one whose transaction failed then showed too much money;
#   - a wallet restored above a checkpoint asks the node whether it has the checkpoint before it starts from it. Ombre
#     has no checkpoints yet, so this changes nothing until the first one is added.
# The check:
#   1. source: the four fixes are in place, wallet_pool.cpp is woodser's file but for the version of its blocks (Ombre
#      runs version 16 from block 1), and the unit tests' CMakeLists.txt has both new test files; the programs are
#      built after them;
#   2. the unit tests wallet_pool.* (woodser's) and wallet_refresh.* (Ombre's, for the last two fixes) pass;
#   3. ombre-wallet-rpc refuses a wallet whose cache was changed to claim a signature of 1 GiB, without using the
#      memory for it, and then opens a good wallet;
#   4. on regtest, a view-only wallet imports the key image of one of a transaction's two inputs, then of both: the
#      transaction's amount and fee become those that the sender's wallet shows;
#   5. a wallet refreshes through a proxy that damages one block in one of the node's answers, while a payment to it is
#      in the pool: the refresh tries again, and the wallet reports the payment before it is mined.
# The daemon runs on regtest, offline, with RPC port 47944 and P2P port 47943; the two wallet RPCs use ports 47945 and
# 47946, and the proxy 47947.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.16-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.16-check.py build/release/bin)
# --build FOLDER is the test build folder that holds unit_tests (default build/tests).
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import argparse, hashlib, http.client, http.server, json, os, re, shutil, subprocess, tempfile, threading, time
import urllib.request

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs")
p.add_argument("--build", default="build/tests", help="test build folder (default build/tests)")
args = p.parse_args()
BIN = os.path.abspath(args.bin)
UNIT = os.path.abspath(os.path.join(args.build, "tests", "unit_tests", "unit_tests"))
ARCHIVE = "external/boost/archive/portable_binary_iarchive.hpp"
WALLET2, WALLET2_H = "src/wallet/wallet2.cpp", "src/wallet/wallet2.h"
UNIT_CMAKE = "tests/unit_tests/CMakeLists.txt"
POOL_TEST, REFRESH_TEST = "tests/unit_tests/wallet_pool.cpp", "tests/unit_tests/wallet_refresh.cpp"
if not os.path.isfile(WALLET2):
    sys.exit(f"{WALLET2} not found: run this from the Ombre source folder")
WOODSER_POOL_TEST = "c6a1b9f9bc7ff04781769a9232be10e6beb5d16a"      # its git blob id in woodser/monero 6d241ad
UPSTREAM_BLOCK = "        block.major_version = 1;\n        block.minor_version = 1;\n"
OMBRE_BLOCK = ("        // Ombre runs version 16 from block 1, and its wallet refuses a block 1 of any other version\n"
               "        block.major_version = 16;\n        block.minor_version = 16;\n")
# what commit 3.30 added to that file: three tests from this line on, and a function for one of them
LATER_TESTS = "\n// Ombre: the wallet checks a whole answer before it changes anything."
LATER_FUNCTION = (
    "    static std::vector<crypto::hash> chain(const tools::wallet2 &wallet)\n    {\n"
    "        std::vector<crypto::hash> hashes;\n"
    "        for (size_t height = wallet.m_blockchain.offset(); height < wallet.m_blockchain.size(); ++height)\n"
    "            hashes.push_back(wallet.m_blockchain[height]);\n        return hashes;\n    }\n\n")
# file: (what the fixes put there, what they removed)
FIXES = {
    ARCHIVE: (("        std::size_t l;\n        load(l);\n"
               "        if(l == std::strlen(boost::archive::BOOST_ARCHIVE_SIGNATURE())){\n"
               "            file_signature.resize(l);\n",),
              ("        * this >> file_signature;\n",)),
    WALLET2: (("  else if (spent > entry.first->second.m_amount_in)\n",
               "size_t read_pool_txs(const cryptonote::COMMAND_RPC_GET_TRANSACTIONS::request &req,",
               "void wallet2::reset_pool_info_query_time()\n",
               "  complete = resolved == added_pool_txids.size();\n",
               "      // a pool-only query can precede the wallet noticing a reorg\n"
               "      reset_pool_info_query_time();\n",
               "      if (check_pool)\n        reset_pool_info_query_time();\n      if(try_count < 3)\n",
               "      pool_processed = refresh_running();\n",
               "      if (!spent && td.m_spent_height > 0)\n        continue; // spent by a confirmed tx, which "
               "this tx failing does not release\n",
               "  bool anchor = (stop_height > checkpoint_height && m_blockchain.size()-1 < checkpoint_height) && "
               "!force;\n  if (anchor)\n"
               "    short_chain_history.push_front(m_checkpoints.get_points().at(checkpoint_height));\n",
               "      if (blocks_start_height == checkpoint_height)\n"),
              ("\nvoid read_pool_txs(", "if ((stop_height > checkpoint_height && m_blockchain.size()-1 < "
               "checkpoint_height) && !force)")),
    WALLET2_H: (("    void reset_pool_info_query_time();\n", "    friend class ::wallet_pool_test;\n",
                 "    friend class ::wallet_refresh_test;\n"), ()),
    UNIT_CMAKE: (("  wallet_pool.cpp\n", "  wallet_refresh.cpp\n"), ()),
}
RPC, P2P, WALLET_1, WALLET_2, PROXY = 47944, 47943, 47945, 47946, 47947
COIN = 10**9
MAGIC = b"ombre wallet cache"                            # how the text of a wallet cache starts
CLAIMED = 1 << 30                                        # the length that the changed cache gives for its signature
SPARE = 200 << 20                                        # what opening it may add to the program's peak memory
SEND = 30 * COIN                                         # more than one block reward: a transaction with two inputs
PAYMENT = 1 * COIN
TOUCH = shutil.which("touch") or "/usr/bin/touch"
ENV = {**os.environ, "LANG": "en"}
TMP = tempfile.mkdtemp(prefix="ombre-3.16-")
procs, results = [], []

# ---------------------------------------------------------------- helpers
def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))

def text(path):
    return open(path, encoding="utf-8", errors="replace").read()

def blob_id(data):
    """The id that git gives a file with these bytes."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()

def omb(amount):
    return f"{amount // COIN}.{amount % COIN:09d}"

def post(port, path, payload, timeout=600):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/{path}", json.dumps(payload).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)

def call(port, method, params=None):
    """The whole JSON-RPC answer: "result" or "error"."""
    return post(port, "json_rpc", {"jsonrpc": "2.0", "id": "0", "method": method, "params": params or {}})

def rpc(port, method, params=None):
    r = call(port, method, params)
    if "error" in r:
        raise RuntimeError(f"{method}: {r['error'].get('message')}")
    return r["result"]

def wait_rpc(proc, port, method, secs=180):
    end = time.time() + secs
    while time.time() < end:
        if proc.poll() is not None:
            raise RuntimeError(f"no RPC answer on port {port}: the program stopped with exit code {proc.returncode}")
        try:
            return rpc(port, method)
        except Exception:
            time.sleep(1)
    raise RuntimeError(f"no RPC answer on port {port} within {secs} s")

def wait_for_pool():
    """ombred puts a payment into a block only once it has passed it on, a moment after it got it: this waits."""
    end = time.time() + 30
    while not all(tx["relayed"] for tx in post(RPC, "get_transaction_pool", {}).get("transactions", [])):
        if time.time() > end:
            raise RuntimeError("ombred did not pass on a payment of its pool within 30 s")
        time.sleep(0.05)

def start(cmd, log):
    with open(log, "w") as f:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, env=ENV)
    procs.append(proc)
    return proc

def start_wallet(name, port, daemon_port, *options):
    folder = f"{TMP}/{name}"
    os.makedirs(folder)
    proc = start([f"{BIN}/ombre-wallet-rpc", "--daemon-address", f"127.0.0.1:{daemon_port}", "--trusted-daemon",
                  "--rpc-bind-port", str(port), "--disable-rpc-login", "--wallet-dir", folder, "--log-file",
                  f"{TMP}/{name}.log", "--shared-ringdb-dir", f"{TMP}/{name}-ringdb", "--non-interactive", *options],
                 f"{TMP}/{name}.txt")
    wait_rpc(proc, port, "get_version")
    rpc(port, "auto_refresh", {"enable": False})         # it refreshes only when this check says so
    return proc

def peak_memory(proc):
    """The program's highest use of memory so far, in bytes."""
    return int(re.search(r"^VmHWM:\s+(\d+) kB", text(f"/proc/{proc.pid}/status"), re.M)[1]) * 1024

def claim_long_signature(path):
    """Changes a wallet's cache file so that its decrypted text starts as an archive whose signature is CLAIMED bytes
    long. The file is an 8-byte IV, the length of the rest as a varint, and the text encrypted with ChaCha20. ChaCha20
    XORs the text with a key stream, and the text's first bytes are known, so others can be put in their place
    without the key: damage to the file does the same by chance."""
    data = bytearray(open(path, "rb").read())
    pos, length, shift = 8, 0, 0
    while True:
        byte = data[pos]
        pos += 1
        length |= (byte & 0x7F) << shift
        shift += 7
        if byte < 0x80:
            break
    if length != len(data) - pos:
        raise RuntimeError(f"{path} is not a wallet cache as this check knows it")
    want = b"\x04" + CLAIMED.to_bytes(4, "little")       # an integer of 4 bytes: the signature's length
    for i, (a, b) in enumerate(zip(MAGIC, want)):
        data[pos + i] ^= a ^ b
    with open(path, "wb") as f:
        f.write(data)

class Proxy(http.server.BaseHTTPRequestHandler):
    """Hands the wallet's requests to the daemon, and its answers back. While `damage` holds a block, the next answer
    to getblocks.bin that has it gets 0xff bytes in the block's place."""
    protocol_version = "HTTP/1.1"
    damage, damaged, asked = None, 0, 0

    def forward(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        daemon = http.client.HTTPConnection("127.0.0.1", RPC, timeout=600)
        daemon.request(self.command, self.path, body, {"Content-Type": self.headers.get("Content-Type", "")})
        answer = daemon.getresponse()
        data = answer.read()
        daemon.close()
        if self.path == "/getblocks.bin":
            Proxy.asked += 1
            if Proxy.damage and Proxy.damage in data:
                data = data.replace(Proxy.damage, b"\xff" * len(Proxy.damage))
                Proxy.damage, Proxy.damaged = None, Proxy.damaged + 1
        self.send_response(answer.status)
        self.send_header("Content-Type", answer.getheader("Content-Type", "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = forward

    def log_message(self, *a):
        pass

def unit_tests_of(path):
    return [".".join(m) for m in re.findall(r"^TEST\((\w+), (\w+)\)", text(path), re.M)]

try:
    # 1. Source
    for path, (added, removed) in FIXES.items():
        source = text(path)
        problems = ([f"missing: {s.strip()[:60]!r}" for s in added if source.count(s) != 1]
                    + [f"still there: {s.strip()[:60]!r}" for s in removed if s in source])
        check(f"source: {path} has the fixes" if path != UNIT_CMAKE else f"source: {path} lists the two new test files",
              not problems, "; ".join(problems[:3]))
    resets = [m[1] for part in text(WALLET2).split("\n//-----")
              if "m_pool_info_query_time = 0;" in part and (m := re.search(r"wallet2::(\w+)\(", part))]
    check("source: the time of the last pool list goes back to 0 only in set_daemon and reset_pool_info_query_time, "
          "which lock the node's connection", resets == ["set_daemon", "reset_pool_info_query_time"], ", ".join(resets))
    pool_test = open(POOL_TEST, "rb").read()
    first = pool_test.split(LATER_TESTS.encode())[0].replace(LATER_FUNCTION.encode(), b"")
    blob = blob_id(first.replace(OMBRE_BLOCK.encode(), UPSTREAM_BLOCK.encode()))
    check(f"source: {POOL_TEST} is woodser's file, with only its blocks' version changed to Ombre's, and later tests behind it",
          first.count(OMBRE_BLOCK.encode()) == 1 and blob == WOODSER_POOL_TEST, f"without the changes: {blob[:12]}")
    fixed = (ARCHIVE, WALLET2, WALLET2_H)
    for path, files in ((f"{BIN}/ombre-wallet-rpc", fixed), (f"{BIN}/ombre-wallet-cli", fixed),
                        (UNIT, (*fixed, POOL_TEST, REFRESH_TEST))):
        check(f"{os.path.basename(path)} is built, after the last change to the files of the fixes",
              os.path.isfile(path) and os.path.getmtime(path) > max(map(os.path.getmtime, files)), path)

    # 2. The unit tests
    wanted = unit_tests_of(POOL_TEST) + unit_tests_of(REFRESH_TEST)
    if not os.path.isfile(UNIT):
        check(f"the {len(wanted)} unit tests pass", False, f"{UNIT} not found: build unit_tests first")
    else:
        os.makedirs(f"{TMP}/unit/home")
        begun = time.monotonic()
        r = subprocess.run([UNIT, "--gtest_color=no", "--gtest_filter=wallet_pool.*:wallet_refresh.*"],
                           capture_output=True, text=True, errors="replace", timeout=900, cwd=f"{TMP}/unit",
                           env={**ENV, "HOME": f"{TMP}/unit/home", "TMPDIR": f"{TMP}/unit"})
        out = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", r.stdout + r.stderr)
        with open(f"{TMP}/unit_tests.txt", "w") as f:
            f.write(out)
        ok = set(re.findall(r"^\[       OK \] (\S+) \(", out, re.M))
        bad = [name for name in wanted if name not in ok]
        pool = sum(name.startswith("wallet_pool.") for name in wanted)
        check(f"the unit tests of the fixes pass: {pool} wallet_pool.* and {len(wanted) - pool} wallet_refresh.*",
              r.returncode == 0 and pool > 0 and len(wanted) > pool and not bad,
              (f"exit code {r.returncode}; not passed: {', '.join(bad)}" if bad or r.returncode else
               f"{time.monotonic() - begun:.1f} s"))

    # 3. A cache that claims a signature of 1 GiB
    daemon = start([f"{BIN}/ombred", "--regtest", "--offline", "--fixed-difficulty", "1", "--no-zmq",
                    "--non-interactive", "--data-dir", f"{TMP}/daemon", "--rpc-bind-port", str(RPC),
                    "--p2p-bind-port", str(P2P), "--log-level", "0"], f"{TMP}/ombred.txt")
    wait_rpc(daemon, RPC, "get_info")
    wallet_1 = start_wallet("wallet-1", WALLET_1, RPC)
    for name in ("sender", "damaged"):
        rpc(WALLET_1, "create_wallet", {"filename": name, "password": "", "language": "English"})
        rpc(WALLET_1, "close_wallet")
    claim_long_signature(f"{TMP}/wallet-1/damaged")
    before = peak_memory(wallet_1)
    begun = time.monotonic()
    r = call(WALLET_1, "open_wallet", {"filename": "damaged", "password": ""})
    seconds, grown = time.monotonic() - begun, peak_memory(wallet_1) - before
    check("ombre-wallet-rpc refuses a wallet whose cache claims a signature of 1 GiB", "error" in r,
          f"{r.get('error', {}).get('message', 'it opened')[:80]}; {seconds:.1f} s")
    check(f"it does not make room for that signature: its peak memory grows by less than {SPARE >> 20} MB",
          grown < SPARE, f"{grown >> 20} MB")
    r = call(WALLET_1, "open_wallet", {"filename": "sender", "password": ""})
    check("it opens a good wallet after that", "result" in r, r.get("error", {}).get("message", ""))
    sender = rpc(WALLET_1, "get_address")["address"]
    view_key = rpc(WALLET_1, "query_key", {"key_type": "view_key"})["key"]

    # 4. A view-only wallet learns of a transaction's inputs in two steps
    http.server.ThreadingHTTPServer.daemon_threads = True
    proxy = http.server.ThreadingHTTPServer(("127.0.0.1", PROXY), Proxy)
    threading.Thread(target=proxy.serve_forever, daemon=True).start()
    seen = f"{TMP}/reported"                             # wallet 2 makes a file here for each transaction it reports
    os.makedirs(seen)
    wallet_2 = start_wallet("wallet-2", WALLET_2, PROXY, "--tx-notify", f"{TOUCH} {seen}/%s")
    rpc(WALLET_2, "create_wallet", {"filename": "receiver", "password": "", "language": "English"})
    receiver = rpc(WALLET_2, "get_address")["address"]
    rpc(RPC, "generateblocks", {"amount_of_blocks": 3, "wallet_address": sender})
    rpc(RPC, "generateblocks", {"amount_of_blocks": 100, "wallet_address": receiver})
    rpc(WALLET_1, "refresh")
    tx = rpc(WALLET_1, "transfer", {"destinations": [{"address": receiver, "amount": SEND}]})
    wait_for_pool()
    rpc(RPC, "generateblocks", {"amount_of_blocks": 1, "wallet_address": receiver})
    rpc(WALLET_1, "refresh")
    images = rpc(WALLET_1, "export_key_images", {"all": True})["signed_key_images"]
    outputs = rpc(WALLET_1, "incoming_transfers", {"transfer_type": "all", "verbose": True})["transfers"]
    spent = {o["key_image"] for o in outputs if o["spent"]}
    places = [n for n, image in enumerate(images) if image["key_image"] in spent]
    rpc(WALLET_1, "close_wallet")
    check("regtest: the sender's transaction spends two outputs", len(places) == 2,
          f"outputs {places} of {len(images)}; {omb(tx['amount'])} OMB, fee {omb(tx['fee'])}")
    rpc(WALLET_1, "generate_from_keys", {"filename": "view-only", "password": "", "restore_height": 0,
                                         "address": sender, "viewkey": view_key})
    rpc(WALLET_1, "refresh")
    shown = []
    for part in (images[:places[0] + 1], images):
        rpc(WALLET_1, "import_key_images", {"offset": 0, "signed_key_images": part})
        out = [t for t in rpc(WALLET_1, "get_transfers", {"out": True}).get("out", []) if t["txid"] == tx["tx_hash"]]
        shown.append((out[0]["amount"], out[0]["fee"]) if out else None)
    check("a view-only wallet with the key image of one of the two inputs shows a smaller amount",
          shown[0] is not None and shown[0][0] < tx["amount"], f"{omb(shown[0][0])} OMB" if shown[0] else "not shown")
    check("with both key images it shows the amount and the fee that the sender's wallet does",
          shown[1] == (tx["amount"], tx["fee"]),
          f"{omb(shown[1][0])} OMB, fee {omb(shown[1][1])}" if shown[1] else "not shown")
    rpc(WALLET_1, "close_wallet")

    # 5. A refresh that fails once while a payment is in the pool
    rpc(WALLET_1, "open_wallet", {"filename": "sender", "password": ""})
    rpc(WALLET_1, "refresh")
    rpc(WALLET_2, "refresh")
    rpc(RPC, "generateblocks", {"amount_of_blocks": 1, "wallet_address": sender})
    height = rpc(RPC, "get_info")["height"] - 1
    payment = rpc(WALLET_1, "transfer", {"destinations": [{"address": receiver, "amount": PAYMENT}]})["tx_hash"]
    time.sleep(3)                                        # the node counts the pool's times in whole seconds
    asked = Proxy.asked
    Proxy.damage = bytes.fromhex(rpc(RPC, "get_block", {"height": height})["blob"])
    r = call(WALLET_2, "refresh")
    check("a refresh in which the node's first answer has a damaged block tries again and succeeds",
          "result" in r and Proxy.damaged == 1 and Proxy.asked - asked == 2,
          r.get("error", {}).get("message", f"{Proxy.asked - asked} requests, {Proxy.damaged} damaged answer, "
                                 f"{r.get('result', {}).get('blocks_fetched')} block"))
    end = time.time() + 10
    while not os.path.exists(f"{seen}/{payment}") and time.time() < end:
        time.sleep(0.2)
    in_pool = post(RPC, "get_transactions", {"txs_hashes": [payment]})["txs"][0]["in_pool"]
    check("the wallet reports the payment that was in the pool, before it is mined",
          os.path.exists(f"{seen}/{payment}") and in_pool,
          f"{'reported' if os.path.exists(f'{seen}/{payment}') else 'not reported'}, "
          f"{'in the pool' if in_pool else 'mined'}")
    rpc(RPC, "generateblocks", {"amount_of_blocks": 1, "wallet_address": sender})
    rpc(WALLET_2, "refresh")
    got = [t["amount"] for t in rpc(WALLET_2, "get_transfers", {"in": True}).get("in", []) if t["txid"] == payment]
    check("mined, the payment is in the wallet once, with its amount", got == [PAYMENT], ", ".join(map(omb, got)))
    proxy.shutdown()
except Exception as e:
    check("test run completed", False, f"{type(e).__name__}: {e}")
finally:
    for proc in reversed(procs):
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()

passed = sum(results)
if passed != len(results):
    print(f"\n{len(results) - passed} of {len(results)} checks FAILED. Logs kept in {TMP}")
    sys.exit(1)
shutil.rmtree(TMP)
print(f"\nALL {passed} CHECKS PASSED")
