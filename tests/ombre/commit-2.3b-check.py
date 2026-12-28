#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 2.3b check, version 4. Standard library only; needs Python 3.15 or newer.
# Version 2 ran before and after the renames of commit 2.5a. Version 3 also runs before and after commit 2.5b: once
# testnet has a claims block (BLOCK1_CLAIMS_TX_HASH), block 1 is the claims block built by utils/ombre/block1.py,
# and the wallet's balance counts the rewards from block 2 on. Version 4 knows the launch time of commit 3.24, and has
# a clock that is ahead of it (clock.py).
# Checks: program versions; utils/ombre/genesis.py; the launch values in cryptonote_config.h; on all three
# networks the hard-fork table, the 60-second target and the launch minimum difficulty. On testnet,
# hand-made blocks (nonces found with the daemon's calc_pow) test the launch-time rule and the 10-minute
# future limit on the main chain and on a side chain, the difficulty window (blocks 0 and 1 left out) and
# the minimum, a daemon restart, a reorganization onto the side chain, an independent Python recomputation
# of every difficulty, and a wallet that follows it all without --allow-mismatched-daemon-version.
# Regtest must keep upstream rules.
# Run from the source folder:
#   python3.15 tests/ombre/commit-2.3b-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-2.3b-check.py build/release/bin)
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import importlib.util, json, os, re, shutil, struct, subprocess, tempfile, threading, time, urllib.request
sys.dont_write_bytecode = True                            # no __pycache__ in the source folder
import clock                                              # tests/ombre/clock.py
clock.after_launch()

BIN = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "build/release/bin")
# From commit 2.5a on, the programs are ombred and ombre-* and the version is Ombre's own (src/version.cpp.in).
# This check takes both from the bin folder and the source, so it runs before and after that commit.
def program(name):
    new = "ombred" if name == "monerod" else name.replace("monero-", "ombre-", 1)
    return new if os.path.exists(f"{BIN}/{new}") else name
VERSION = re.search(r'#define DEF_MONERO_VERSION "([^"]+)"', open("src/version.cpp.in").read())[1]
M, D, COIN = 10**18, 50_000_000, 10**9
GENESIS_REWARD = M // D                                   # 20 OMB
TARGET, WINDOW, LAG, CUT = 60, 720, 15, 60                # DIFFICULTY_TARGET_V2, _WINDOW, _LAG, _CUT
BLOCKS_COUNT = WINDOW + LAG                               # DIFFICULTY_BLOCKS_COUNT
LAUNCH_HEIGHT = 2                                         # OMBRE_LAUNCH_HEIGHT
NETS = frozendict(
    mainnet=frozendict(flags=(), rpc=19744, launch=4102444800, min_diff=60_000),
    testnet=frozendict(flags=("--testnet",), rpc=29744, launch=1798970400, min_diff=1_000),
    stagenet=frozendict(flags=("--stagenet",), rpc=39744, launch=1793491200, min_diff=60_000),
)
TESTNET = NETS["testnet"]
L = TESTNET["launch"]                                     # 2027-01-03 10:00 UTC
WALLET_PORT = 29746
# From commit 2.5b on, testnet's block 1 must be the claims block; utils/ombre/block1.py builds it.
CLAIMS = os.path.exists("utils/ombre/block1.py") and 'BLOCK1_CLAIMS_TX_HASH = "' in open("src/cryptonote_config.h").read()
if CLAIMS:
    _spec = importlib.util.spec_from_file_location("block1", "utils/ombre/block1.py")
    block1 = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(block1)
    CLAIMS = block1.network_config("testnet")["claims_tx_hash"] != ""
WORKERS = 2                                               # monerod's RPC server runs 2 threads
ENV = {**os.environ, "LANG": "en"}        # the programs pick their translation from LANG; keep them in English
TMP = tempfile.mkdtemp(prefix="ombre-2.3b-")
procs, results = [], []

def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))

def rpc(port, method, params=None):
    body = json.dumps({"jsonrpc": "2.0", "id": "0", "method": method, "params": params or {}}).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/json_rpc", body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.load(r)

def result(port, method, params=None):
    r = rpc(port, method, params)
    if "error" in r:
        raise RuntimeError(f"{method}: {r['error']}")
    return r["result"]

def wait_rpc(port, method, secs=180):
    end = time.time() + secs
    while time.time() < end:
        try:
            return rpc(port, method)
        except Exception:
            time.sleep(1)
    raise RuntimeError(f"no RPC answer on port {port} within {secs} s")

def start(args, name):
    p = subprocess.Popen(args, stdin=subprocess.DEVNULL, env=ENV,
                         stdout=open(f"{TMP}/{name}.out", "a"), stderr=subprocess.STDOUT)
    procs.append(p)
    return p

def stop(p):
    p.terminate()
    try:
        p.wait(timeout=60)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()

def daemon(net, name, *extra):
    cfg = NETS[net] if net in NETS else NETS["mainnet"]
    flags = cfg["flags"] if net in NETS else ("--regtest",)
    p = start([f"{BIN}/{program('monerod')}", *flags, "--offline", "--non-interactive", "--no-zmq",
               "--data-dir", f"{TMP}/{name}", "--log-file", f"{TMP}/{name}.log", "--log-level", "0,verify:INFO",
               *extra], name)
    wait_rpc(cfg["rpc"], "get_info")
    return p

def omb(atomic):
    return f"{atomic // COIN}.{atomic % COIN:09d}"

def varint(n):
    out = bytearray()
    while n >= 0x80:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n)
    return bytes(out)

# Keccak-256 with the original Keccak padding (CryptoNote's cn_fast_hash); hashlib's sha3_256 pads differently.
RC = (0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
      0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
      0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
      0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
      0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
      0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008)
ROT = ((0, 36, 3, 41, 18), (1, 44, 10, 45, 2), (62, 6, 43, 15, 61), (28, 55, 25, 21, 56), (27, 20, 39, 8, 14))
MASK = (1 << 64) - 1

def keccak256(data):
    rate = 136
    padded = bytearray(data) + b"\x01"
    padded += b"\x00" * (-len(padded) % rate)
    padded[-1] |= 0x80
    s = [0] * 25
    for off in range(0, len(padded), rate):
        for i, word in enumerate(struct.unpack_from("<17Q", padded, off)):
            s[i] ^= word
        for rc in RC:
            c = [s[x] ^ s[x + 5] ^ s[x + 10] ^ s[x + 15] ^ s[x + 20] for x in range(5)]
            d = [c[(x - 1) % 5] ^ (((c[(x + 1) % 5] << 1) | (c[(x + 1) % 5] >> 63)) & MASK) for x in range(5)]
            s = [s[i] ^ d[i % 5] for i in range(25)]
            b = [0] * 25
            for x in range(5):
                for y in range(5):
                    r, v = ROT[x][y], s[x + 5 * y]
                    b[y + 5 * ((2 * x + 3 * y) % 5)] = ((v << r) | (v >> (64 - r))) & MASK if r else v
            s = [b[i] ^ (~b[(i % 5 + 1) % 5 + 5 * (i // 5)] & b[(i % 5 + 2) % 5 + 5 * (i // 5)]) for i in range(25)]
            s[0] ^= rc
    return struct.pack("<4Q", *s[:4])

# Monero base58: 8-byte blocks become 11 characters; a shorter last block uses fewer.
B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
B58_SIZES = (0, 2, 3, 5, 6, 7, 9, 10, 11)

def address(prefix, spend_pub, view_pub):
    data = varint(prefix) + spend_pub + view_pub
    data += keccak256(data)[:4]
    out = []
    for i in range(0, len(data), 8):
        block = data[i:i + 8]
        n, chars = int.from_bytes(block, "big"), []
        for _ in range(B58_SIZES[len(block)]):
            n, r = divmod(n, 58)
            chars.append(B58[r])
        out.append("".join(reversed(chars)))
    return "".join(out)

# Monero's next_difficulty (src/cryptonote_basic/difficulty.cpp), for the independent recomputation
def next_difficulty(timestamps, cumulative_difficulties, target=TARGET):
    timestamps, cumulative_difficulties = timestamps[:WINDOW], cumulative_difficulties[:WINDOW]
    n = len(timestamps)
    if n <= 1:
        return 1
    ts = sorted(timestamps)
    if n <= WINDOW - 2 * CUT:
        cut_begin, cut_end = 0, n
    else:
        cut_begin = (n - (WINDOW - 2 * CUT) + 1) // 2
        cut_end = cut_begin + (WINDOW - 2 * CUT)
    time_span = ts[cut_end - 1] - ts[cut_begin] or 1
    total_work = cumulative_difficulties[cut_end - 1] - cumulative_difficulties[cut_begin]
    return (total_work * target + time_span - 1) // time_span

def expected_difficulty(height, headers, first, min_diff):
    """Difficulty of the block at `height`, given headers of blocks 0 .. height-1 (a list of dicts)."""
    if height == 0:
        return 1
    window = headers[max(first, height - BLOCKS_COUNT):height]
    diff = next_difficulty([h["timestamp"] for h in window], [h["cum"] for h in window])
    if min_diff and height < LAUNCH_HEIGHT + BLOCKS_COUNT and diff:
        diff = max(diff, min_diff)
    return diff

def chain_headers(port, top):
    hs = result(port, "get_block_headers_range", {"start_height": 0, "end_height": top})["headers"]
    return [{"timestamp": h["timestamp"], "cum": int(h["wide_cumulative_difficulty"], 16),
             "diff": int(h["wide_difficulty"], 16), "hash": h["hash"]} for h in hs]

def header_timestamp_span(blob):
    """Start and end offsets of the timestamp varint in a block header (after the two version varints)."""
    i = 0
    for _ in range(3):
        start = i
        while blob[i] & 0x80:
            i += 1
        i += 1
    return start, i

def make_block(port, wallet_address, timestamp, prev=None):
    """A block from the daemon's template with our timestamp and a nonce that meets the template's
    difficulty (found with the daemon's calc_pow). Returns (blob hex, block hash hex, difficulty)."""
    params = {"wallet_address": wallet_address, "reserve_size": 0}
    if prev:
        params["prev_block"] = prev
    t = result(port, "get_block_template", params)
    blob, hblob = bytes.fromhex(t["blocktemplate_blob"]), bytes.fromhex(t["blockhashing_blob"])
    s, e = header_timestamp_span(blob)
    if blob[:e] != hblob[:e]:
        raise RuntimeError("template blob and hashing blob have different headers")
    ts = varint(timestamp)
    blob, hblob = bytearray(blob[:s] + ts + blob[e:]), bytearray(hblob[:s] + ts + hblob[e:])
    nonce_at = s + len(ts) + 32
    diff = int(t["wide_difficulty"], 16)
    major = blob[0]

    def pow_ok(nonce):
        hb = bytearray(hblob)
        hb[nonce_at:nonce_at + 4] = nonce.to_bytes(4, "little")
        h = result(port, "calc_pow", {"major_version": major, "height": t["height"],
                                      "block_blob": hb.hex(), "seed_hash": t["seed_hash"]})
        return int.from_bytes(bytes.fromhex(h), "little") * diff < 2**256

    found, errors, done = [], [], threading.Event()

    def worker(nonce):
        try:
            while not done.is_set():
                if pow_ok(nonce):
                    found.append(nonce)
                    done.set()
                nonce += WORKERS
        except Exception as e:
            errors.append(e)
            done.set()

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(WORKERS)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    if not found:
        raise RuntimeError(f"nonce search failed: {errors[0] if errors else 'no nonce found'}")
    blob[nonce_at:nonce_at + 4] = found[0].to_bytes(4, "little")
    hblob[nonce_at:nonce_at + 4] = found[0].to_bytes(4, "little")
    return blob.hex(), keccak256(varint(len(hblob)) + bytes(hblob)).hex(), diff

def submit(port, blob_hex):
    r = rpc(port, "submit_block", [blob_hex])
    return "error" not in r and r.get("result", {}).get("status") == "OK"

def log_count(path, text):
    with open(path, errors="replace") as f:
        return f.read().count(text)

def rejected(port, blob_hex, log, text):
    """True if the daemon refuses the block and its log gains one more line containing `text`."""
    before = log_count(log, text)
    if submit(port, blob_hex):
        return False
    for _ in range(40):
        if log_count(log, text) == before + 1:
            return True
        time.sleep(0.25)
    return False

def rewards(n, generated=GENESIS_REWARD):
    out, a = [], generated
    for _ in range(n):
        r = (M - a) // D
        out.append(r)
        a += r
    return out

try:
    assert keccak256(b"").hex() == "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"

    # 1. Versions, genesis.py, launch values in the source
    head = subprocess.run(["git", "rev-parse", "--short=9", "HEAD"],
                          capture_output=True, text=True, check=True).stdout.strip()
    # a commit with a tag like v2.0.0-p2 goes by that name, see cmake/GitVersion.cmake
    tag_names = subprocess.run(["git", "tag", "-l", "--sort=version:refname", "--points-at", "HEAD"],
                               capture_output=True, text=True, check=True).stdout
    tag_names = re.findall(r"^v[0-9.]+(?:-((?:p|rc)\d\d?))?$", tag_names, re.M)
    head = "release" if "" in tag_names else tag_names[-1] if tag_names else head
    for b in map(program, ("monerod", "monero-wallet-cli", "monero-wallet-rpc")):
        out = subprocess.run([f"{BIN}/{b}", "--version"], capture_output=True, text=True, env=ENV).stdout.strip()
        check(f"{b} --version is v{VERSION}-{head}", f"(v{VERSION}-{head})" in out, out)
    config = open("src/cryptonote_config.h").read()
    g = subprocess.run([sys.executable, "utils/ombre/genesis.py"], capture_output=True, text=True, env=ENV)
    m = re.search(r"^GENESIS_TX\s*:\s*([0-9a-f]+)$", g.stdout, re.M)
    in_config = re.findall(r'GENESIS_TX = "([0-9a-f]+)";', config)
    check("utils/ombre/genesis.py runs and prints the GENESIS_TX of all three networks",
          g.returncode == 0 and m is not None and in_config == [m[1]] * 3
          and "atomic units = 20.000000000 OMB" in g.stdout, f"exit {g.returncode}")
    launch_in_config = re.findall(r"LAUNCH_TIMESTAMP = (\d+);", config)
    min_in_config = re.findall(r"LAUNCH_MIN_DIFFICULTY = (\d+);", config)
    want = [str(NETS[n]["launch"]) for n in ("mainnet", "testnet", "stagenet")]
    check("cryptonote_config.h launch times: mainnet 4102444800 (2100 placeholder), testnet 1798970400, stagenet "
          "1793491200", launch_in_config == want, launch_in_config)
    check("cryptonote_config.h launch minimum difficulties: mainnet 60000, testnet 1000, stagenet 60000",
          min_in_config == [str(NETS[n]["min_diff"]) for n in ("mainnet", "testnet", "stagenet")], min_in_config)

    # 2. Every network: hard-fork table, target, minimum difficulty for block 1
    for net, cfg in NETS.items():
        p = daemon(net, f"{net}-fresh")
        forks = [(f["hf_version"], f["height"]) for f in result(cfg["rpc"], "get_version")["hard_forks"]]
        check(f"{net}: hard-fork table is version 1 from height 0, version 16 from height 1",
              forks == [(1, 0), (16, 1)], forks)
        info, hf = result(cfg["rpc"], "get_info"), result(cfg["rpc"], "hard_fork_info")
        check(f"{net}: version 16 from block 1, block target 60 s",
              hf["version"] == 16 and hf["earliest_height"] == 1 and info["target"] == TARGET,
              f"version {hf['version']}, earliest {hf['earliest_height']}, target {info['target']}")
        check(f"{net}: difficulty for block 1 is the launch minimum {cfg['min_diff']:,}",
              int(info["wide_difficulty"], 16) == cfg["min_diff"], info["wide_difficulty"])
        stop(p)

    # 3. Testnet: hand-made blocks on the main chain and on a side chain, with a wallet following along
    port = TESTNET["rpc"]
    tlog = f"{TMP}/testnet.log"
    launch_msg = f"is before the launch time {L} at height 2"
    future_msg = "bigger than local time + 10 minutes"
    p = daemon("testnet", "testnet")
    os.makedirs(f"{TMP}/wallets")
    start([f"{BIN}/{program('monero-wallet-rpc')}", "--testnet", "--daemon-address", f"127.0.0.1:{port}",
           "--rpc-bind-port", str(WALLET_PORT), "--disable-rpc-login", "--wallet-dir", f"{TMP}/wallets",
           "--log-file", f"{TMP}/wallet.log", "--shared-ringdb-dir", f"{TMP}/ringdb"], "wallet")
    wait_rpc(WALLET_PORT, "get_version")
    # A new wallet skips blocks dated more than a day before its creation (upstream wallet2::should_skip_block),
    # and the hand-made blocks here are dated around the launch time. A restored wallet skips nothing, so the
    # test wallet is restored, from height 0, with the seed of a freshly created one.
    result(WALLET_PORT, "create_wallet", {"filename": "seed-source", "password": "", "language": "English"})
    seed = result(WALLET_PORT, "query_key", {"key_type": "mnemonic"})["key"]
    result(WALLET_PORT, "close_wallet")
    result(WALLET_PORT, "restore_deterministic_wallet", {"filename": "t", "password": "", "seed": seed,
                                                         "restore_height": 0, "language": "English"})
    result(WALLET_PORT, "auto_refresh", {"enable": False})      # refresh once, at the end
    addr = result(WALLET_PORT, "get_address", {"account_index": 0})["address"]

    def height():
        return result(port, "get_info")["height"]

    def next_diff():
        return int(result(port, "get_info")["wide_difficulty"], 16)

    if CLAIMS:
        claims_tx = block1.claims_transaction(block1.synthetic_testnet_manifest(), "testnet")   # about 20 s
        blob, b1 = block1.mine(f"127.0.0.1:{port}", claims_tx, addr, L - 1, WORKERS)
        blob, b1, what = blob.hex(), b1.hex(), "the claims block from utils/ombre/block1.py"
    else:
        blob, b1, _ = make_block(port, addr, L - 1)
        what = "an ordinary block"
    check(f"block 1, {what}, dated 1 s before launch is accepted (height 1 is exempt from the launch time)",
          submit(port, blob) and height() == 2)
    check("difficulty for block 2 is the minimum 1,000 (no inputs yet)", next_diff() == 1000, next_diff())
    blob, _, _ = make_block(port, addr, L - 1)
    check("block 2 dated 1 s before launch is rejected (main chain)",
          rejected(port, blob, tlog, launch_msg) and height() == 2)
    blob, b2, _ = make_block(port, addr, L)
    check("block 2 dated exactly at launch is accepted", submit(port, blob) and height() == 3)
    check("difficulty for block 3 is 1,000: block 1 is left out (with it, the 1 s gap would give 60,000)",
          next_diff() == 1000, next_diff())
    blob, _, _ = make_block(port, addr, int(time.time()) + 1200)
    check("block 3 dated 20 minutes ahead is rejected (main chain; Monero allowed 2 hours)",
          rejected(port, blob, tlog, future_msg) and height() == 3)
    blob, b3, _ = make_block(port, addr, L + 30)
    check("block 3 dated 30 s after block 2 is accepted", submit(port, blob) and height() == 4)
    check("difficulty for block 4 is 2,000 = 1,000 x 60 s / 30 s (60 s target, window from block 2)",
          next_diff() == 2000, next_diff())

    before = (height(), result(port, "get_last_block_header")["block_header"]["hash"], next_diff())
    stop(p)
    p = daemon("testnet", "testnet")
    after = (height(), result(port, "get_last_block_header")["block_header"]["hash"], next_diff())
    check("after a daemon restart: same height, top block and next difficulty", after == before, after)

    blob, _, _ = make_block(port, addr, L - 1, prev=b1)
    check("side chain: block 2 dated 1 s before launch is rejected",
          rejected(port, blob, tlog, launch_msg) and height() == 4)
    blob, a2, _ = make_block(port, addr, L + 5, prev=b1)
    ok = submit(port, blob)
    check("side chain: block 2 dated after launch is accepted as an alternative block",
          ok and height() == 4
          and result(port, "get_block_header_by_hash", {"hash": a2})["block_header"]["orphan_status"])
    t = result(port, "get_block_template", {"wallet_address": addr, "reserve_size": 0, "prev_block": a2})
    check("side chain: difficulty for block 3 is 1,000 (with block 1, the 6 s gap would give 10,000)",
          int(t["wide_difficulty"], 16) == 1000, t["wide_difficulty"])
    blob, a3, _ = make_block(port, addr, L + 65, prev=a2)
    check("side chain: block 3 is accepted; equal work, so the main chain stays",
          submit(port, blob) and height() == 4
          and result(port, "get_last_block_header")["block_header"]["hash"] == b3)
    blob, _, _ = make_block(port, addr, int(time.time()) + 1200, prev=a3)
    check("side chain: block 4 dated 20 minutes ahead is rejected",
          rejected(port, blob, tlog, future_msg) and height() == 4)
    blob, a4, _ = make_block(port, addr, int(time.time()) + 300, prev=a3)
    ok = submit(port, blob)
    chain = chain_headers(port, height() - 1)
    check("side chain: block 4 dated 5 minutes ahead is accepted and the chain reorganizes onto it",
          ok and [h["hash"] for h in chain[1:]] == [b1, a2, a3, a4]
          and result(port, "get_block_header_by_hash", {"hash": b2})["block_header"]["orphan_status"],
          f"height {len(chain)}")

    expected = [expected_difficulty(h, chain, LAUNCH_HEIGHT, TESTNET["min_diff"]) for h in range(len(chain) + 1)]
    stored = [h["diff"] for h in chain] + [next_diff()]
    cums_ok = all(chain[h]["cum"] == chain[h - 1]["cum"] + chain[h]["diff"] for h in range(1, len(chain)))
    check("every stored difficulty and the next one match a Python recomputation of the Ombre rules",
          stored == expected and cums_ok, stored)

    r = rpc(WALLET_PORT, "refresh")
    wh = result(WALLET_PORT, "get_height")["height"]
    check("wallet, without --allow-mismatched-daemon-version, scans blocks 0-4 (versions 1 and 16)",
          "error" not in r and wh == len(chain), r.get("error", f"wallet height {wh}"))
    bal = result(WALLET_PORT, "get_balance", {"account_index": 0})["balance"]
    if CLAIMS:      # block 1 pays the test claims; the wallet mined blocks 2 on
        want_bal, first = sum(rewards(len(chain) - 2, GENESIS_REWARD + claims_tx["total"])), 2
    else:
        want_bal, first = sum(rewards(len(chain) - 1)), 1
    check(f"wallet balance equals the rewards of blocks {first}-{len(chain) - 1} of the final chain",
          bal == want_bal, f"{omb(bal)} (expected {omb(want_bal)})")
    for q in procs:
        if q.poll() is None:
            stop(q)

    # 4. Regtest keeps upstream rules: no launch time, no minimum difficulty, block 1 counts
    burn = bytes.fromhex("8130f91ac529e0fc9813944348461b1446de347c70b5f92417e1305542c4d029")
    p = daemon("regtest", "regtest")
    rport = NETS["mainnet"]["rpc"]
    check("regtest: difficulty for block 1 is 1 (no launch minimum)",
          int(result(rport, "get_info")["wide_difficulty"], 16) == 1)
    result(rport, "generateblocks", {"amount_of_blocks": 2, "wallet_address": address(7, burn, burn)})
    rinfo = result(rport, "get_info")
    check("regtest: block 2, dated before mainnet's launch placeholder, is accepted (no launch rule)",
          rinfo["height"] == 3)
    rchain = chain_headers(rport, 2)
    check("regtest: next difficulty is upstream's (window includes block 1, no minimum)",
          int(rinfo["wide_difficulty"], 16) == expected_difficulty(3, rchain, 1, 0) > 1, rinfo["wide_difficulty"])
    stop(p)
except Exception as e:
    check("test run completed", False, f"{type(e).__name__}: {e}")
finally:
    for p in procs:
        if p.poll() is None:
            stop(p)

passed = sum(results)
if passed != len(results):
    print(f"\n{len(results) - passed} of {len(results)} checks FAILED. Logs kept in {TMP}")
    sys.exit(1)
shutil.rmtree(TMP)
print(f"\nALL {passed} CHECKS PASSED")
