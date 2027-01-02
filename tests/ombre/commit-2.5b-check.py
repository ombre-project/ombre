#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 2.5b check. Standard library only; needs Python 3.15 or newer. Its clock is ahead of testnet's launch (clock.py).
# Checks block 1, the claims block, from the tool to the wallets:
# - utils/ombre/block1.py: the synthetic test manifest reproduces testnet's BLOCK1_CLAIMS_TX_HASH, the transaction
#   has the documented format, and bad manifests are refused (addresses, line format, total, block size).
# - Consensus on testnet with --fixed-difficulty 1 (any nonce meets it): an ordinary block 1, and block 1s whose
#   transaction differs in an output key, an amount or R, are rejected; the claims block is accepted and pays the
#   claims outside the emission formula; block 1s on side chains are checked before they are stored; a
#   reorganization onto another claims block works.
# - End to end on testnet: the tool mines and submits block 1 at difficulty 1,000; block 2 pays 16.999999600 OMB;
#   the 4 test wallets, restored from their keys, each find exactly their claim among the 9,004 outputs; one spends
#   it; a side-chain block 1 that adds the pooled transaction is rejected; a second node syncs block 1 peer to peer.
# - Mainnet, stagenet (no claims hash yet) and regtest keep an ordinary block 1.
# Run from the source folder:
#   python3.15 tests/ombre/commit-2.5b-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-2.5b-check.py build/release/bin)
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import importlib.util, json, os, re, shutil, subprocess, tempfile, threading, time, urllib.request

BIN = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "build/release/bin")
TOOL = "utils/ombre/block1.py"
if not os.path.exists(TOOL):
    sys.exit(f"{TOOL} not found: run this from the Ombre source folder, at commit 2.5b or later")
sys.dont_write_bytecode = True                            # no __pycache__ in the source folder
import clock                                              # tests/ombre/clock.py
clock.after_launch()
_spec = importlib.util.spec_from_file_location("block1", TOOL)
b1 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(b1)

VERSION = re.search(r'#define DEF_MONERO_VERSION "([^"]+)"', open("src/version.cpp.in").read())[1]
M, D, COIN = 10**18, 50_000_000, 10**9
GENESIS_REWARD = M // D                                   # 20 OMB
NET = {n: b1.network_config(n) for n in b1.NETWORKS}
TESTNET = NET["testnet"]
PORT = TESTNET["rpc_port"]                                # 29744
L = TESTNET["launch"]                                     # testnet's launch time
WALLET_PORT = 29746
P2P_A, P2P_B, RPC_B = 29790, 29791, 29792                 # the peer-to-peer sync test, on 127.0.0.1 only
WORKERS = 2                                               # ombred's RPC server runs 2 threads
BURN = bytes.fromhex("8130f91ac529e0fc9813944348461b1446de347c70b5f92417e1305542c4d029")  # a key nobody holds
NOT_CLAIMS = "does not carry the claims transaction"
BESIDES = "besides the claims transaction"
ENV = {**os.environ, "LANG": "en"}        # the programs pick their translation from LANG; keep them in English
TMP = tempfile.mkdtemp(prefix="ombre-2.5b-")
procs, results = [], []

def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))

def post(port, path, payload):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/{path}", json.dumps(payload).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.load(r)

def rpc(port, method, params=None):
    return post(port, "json_rpc", {"jsonrpc": "2.0", "id": "0", "method": method, "params": params or {}})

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

def daemon(net, name, *extra, port=None, offline=True):
    flags = {"mainnet": (), "testnet": ("--testnet",), "stagenet": ("--stagenet",), "regtest": ("--regtest",)}[net]
    p = start([f"{BIN}/ombred", *flags, *(("--offline",) if offline else ()), "--non-interactive", "--no-zmq",
               "--data-dir", f"{TMP}/{name}", "--log-file", f"{TMP}/{name}.log", "--log-level", "0,verify:INFO",
               *extra], name)
    wait_rpc(port or NET["mainnet" if net == "regtest" else net]["rpc_port"], "get_info")
    return p

def omb(atomic):
    return f"{atomic // COIN:,}.{atomic % COIN:09d}"

def submit_id(port, blob_hex):
    """The block id if the daemon accepts the block (on the main chain or as an alternative block), else None."""
    r = rpc(port, "submit_block", [blob_hex])
    ok = "error" not in r and r.get("result", {}).get("status") == "OK"
    return r["result"].get("block_id") if ok else None

def log_count(path, text):
    with open(path, errors="replace") as f:
        return f.read().count(text)

def rejected(port, blob_hex, log, text):
    """True if the daemon refuses the block and its log gains one more line containing `text`."""
    before = log_count(log, text)
    if submit_id(port, blob_hex):
        return False
    for _ in range(40):
        if log_count(log, text) == before + 1:
            return True
        time.sleep(0.25)
    return False

def header(port, height):
    return result(port, "get_block_header_by_height", {"height": height})["block_header"]

def wait_for_pool():
    """ombred puts a payment into a block only once it has passed it on, a moment after it got it: this waits."""
    end = time.time() + 30
    while not all(tx["relayed"] for tx in post(PORT, "get_transaction_pool", {}).get("transactions", [])):
        if time.time() > end:
            raise RuntimeError("ombred did not pass on a payment of its pool within 30 s")
        time.sleep(0.05)

def template(port, wallet_address, prev=None):
    params = {"wallet_address": wallet_address, "reserve_size": 0}
    if prev:
        params["prev_block"] = prev
    return result(port, "get_block_template", params)

def make_block(port, wallet_address, timestamp):
    """A block from the daemon's template with our timestamp and a nonce that meets the template's difficulty
    (found with the daemon's calc_pow). Returns (blob hex, block id hex, difficulty)."""
    t = template(port, wallet_address)
    blob, hblob = bytes.fromhex(t["blocktemplate_blob"]), bytes.fromhex(t["blockhashing_blob"])
    i = 0
    for _ in range(3):                                    # major version, minor version, timestamp
        s = i
        while blob[i] & 0x80:
            i += 1
        i += 1
    ts = b1.varint(timestamp)
    blob, hblob = bytearray(blob[:s] + ts + blob[i:]), bytearray(hblob[:s] + ts + hblob[i:])
    nonce_at, diff = s + len(ts) + 32, int(t["wide_difficulty"], 16)
    found, errors, done = [], [], threading.Event()

    def worker(nonce):
        try:
            while not done.is_set():
                hb = bytearray(hblob)
                hb[nonce_at:nonce_at + 4] = nonce.to_bytes(4, "little")
                h = result(port, "calc_pow", {"major_version": blob[0], "height": t["height"],
                                              "block_blob": hb.hex(), "seed_hash": t["seed_hash"]})
                if int.from_bytes(bytes.fromhex(h), "little") * diff < 2**256:
                    found.append(nonce)
                    done.set()
                nonce += WORKERS
        except Exception as e:
            errors.append(e)
            done.set()

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(WORKERS)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    if not found:
        raise RuntimeError(f"nonce search failed: {errors[0] if errors else 'no nonce found'}")
    for b in (blob, hblob):
        b[nonce_at:nonce_at + 4] = found[0].to_bytes(4, "little")
    return blob.hex(), b1.keccak256(b1.varint(len(hblob)) + bytes(hblob)).hex(), diff

def block1(tx_blob, timestamp, prev_id, tx_hashes=()):
    """A block 1 with nonce 0 (enough under --fixed-difficulty 1) carrying `tx_blob` as its miner transaction."""
    return (b1.block_header(16, 16, timestamp, prev_id, 0) + tx_blob
            + b1.varint(len(tx_hashes)) + b"".join(tx_hashes))

def parse_prefix(prefix):
    """The fields of a claims transaction prefix, read independently of how block1.py writes them."""
    rv = b1.read_varint
    version, i = rv(prefix, 0)
    unlock, i = rv(prefix, i)
    inputs, i = rv(prefix, i)
    gen_tag = prefix[i]
    height, i = rv(prefix, i + 1)
    count, i = rv(prefix, i)
    outs = []
    for _ in range(count):
        amount, i = rv(prefix, i)
        outs.append((amount, prefix[i], prefix[i + 1:i + 33], prefix[i + 33]))
        i += 34
    size, i = rv(prefix, i)
    return {"version": version, "unlock": unlock, "inputs": inputs, "gen_tag": gen_tag, "height": height,
            "outs": outs, "extra": prefix[i:i + size], "end": i + size}

def build_prefix(t):
    v = b1.varint
    return (v(t["version"]) + v(t["unlock"]) + v(1) + b"\xff" + v(t["height"]) + v(len(t["outs"]))
            + b"".join(v(a) + bytes([kind]) + key + bytes([tag]) for a, kind, key, tag in t["outs"])
            + v(len(t["extra"])) + t["extra"])

def b58(data):
    out = []
    for i in range(0, len(data), 8):
        block = data[i:i + 8]
        n, chars = int.from_bytes(block, "big"), []
        for _ in range(b1.B58_SIZES[len(block)]):
            n, r = divmod(n, 58)
            chars.append(b1.B58[r])
        out.append("".join(reversed(chars)))
    return "".join(out)

def raw_address(prefix, spend, view, payment_id=b"", good_checksum=True):
    data = b1.varint(prefix) + spend + view + payment_id
    checksum = b1.keccak256(data)[:4]
    if not good_checksum:
        checksum = bytes([checksum[0] ^ 1]) + checksum[1:]
    return b58(data + checksum)

def refusal(manifest_text):
    """block1.py's reason for refusing a manifest, or None if it accepts it."""
    try:
        b1.claims_transaction(manifest_text.encode(), "testnet")
    except ValueError as e:
        return str(e)
    return None

try:
    assert b1.keccak256(b"").hex() == "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"

    # 1. Programs and the tool
    head = subprocess.run(["git", "rev-parse", "--short=9", "HEAD"],
                          capture_output=True, text=True, check=True).stdout.strip()
    # a commit with a tag like v2.0.0-p2 goes by that name, see cmake/GitVersion.cmake
    tag_names = subprocess.run(["git", "tag", "-l", "--sort=version:refname", "--points-at", "HEAD"],
                               capture_output=True, text=True, check=True).stdout
    tag_names = re.findall(r"^v[0-9.]+(?:-((?:p|rc)\d\d?))?$", tag_names, re.M)
    head = "release" if "" in tag_names else tag_names[-1] if tag_names else head
    for prog in ("ombred", "ombre-wallet-rpc"):
        out = subprocess.run([f"{BIN}/{prog}", "--version"], capture_output=True, text=True, env=ENV).stdout.strip()
        check(f"{prog} --version is v{VERSION}-{head}", f"(v{VERSION}-{head})" in out, out)

    keys = b1.synthetic_testnet_keys()
    manifest = b1.synthetic_testnet_manifest()
    tx = b1.claims_transaction(manifest, "testnet")                 # about 20 s in pure Python
    P, want_hash = tx["total"], tx["hash"].hex()
    want2 = (M - GENESIS_REWARD - P) // D                          # block 2's reward
    config = open("src/cryptonote_config.h").read()
    in_config = re.findall(r'BLOCK1_CLAIMS_TX_HASH = "([0-9a-f]*)";', config)
    lines = manifest.decode().splitlines()
    check("cryptonote_config.h: testnet's BLOCK1_CLAIMS_TX_HASH is the hash block1.py computes from the synthetic "
          "manifest (9,004 claims to 9,004 addresses, 150,000,000 OMB; test wallets 1-4 have 6,000, 12,000, "
          "18,000 and 24,000 OMB on lines 1, 3,002, 6,003 and 9,004); mainnet's and stagenet's are empty",
          in_config == ["", want_hash, ""] and tx["claims"] == len(lines) == 9_004 and P == 150_000_000 * COIN
          and len({line.split()[0] for line in lines}) == 9_004
          and [(w["line"], w["total"]) for w in keys] == [(1, 6_000 * COIN), (3_002, 12_000 * COIN),
                                                          (6_003, 18_000 * COIN), (9_004, 24_000 * COIN)]
          and all(lines[w["line"] - 1] == f"{w['address']} {w['total']}" for w in keys),
          f"{want_hash}, manifest SHA-256 {tx['manifest_sha256']}")

    t = parse_prefix(tx["prefix"])
    amounts = [int(line.split()[1]) for line in manifest.decode().splitlines()]
    check("block1.py's transaction: version 2, unlock height 61, one txin_gen at height 1, 9,004 distinct tagged "
          "outputs with the manifest's amounts in order, extra holding only R, no RingCT data",
          t["version"] == 2 and t["unlock"] == 61 and t["inputs"] == 1 and t["gen_tag"] == 0xFF and t["height"] == 1
          and [o[0] for o in t["outs"]] == amounts and all(o[1] == 0x03 for o in t["outs"])
          and len({o[2] for o in t["outs"]}) == 9_004 and t["extra"] == b"\x01" + tx["tx_pub"]
          and t["end"] == len(tx["prefix"]) and build_prefix(t) == tx["prefix"]
          and tx["blob"] == tx["prefix"] + b"\x00", f"{len(tx['blob']):,} bytes")

    good = keys[0]["address"]
    spend_pub, view_pub = b1.decode_address(good, TESTNET)
    y = 2
    while b1.pt_decode(y.to_bytes(32, "little")) is not None:
        y += 1
    off_curve = y.to_bytes(32, "little")
    address_cases = [
        ("bad checksum", raw_address(TESTNET["standard"], spend_pub, view_pub, good_checksum=False),
         "bad address checksum"),
        ("mainnet address", raw_address(NET["mainnet"]["standard"], spend_pub, view_pub), "is not this network's"),
        ("integrated address", raw_address(TESTNET["integrated"], spend_pub, view_pub, bytes(8)),
         "integrated address"),
        ("subaddress", raw_address(TESTNET["subaddress"], spend_pub, view_pub), "subaddress"),
        ("key not on the curve", raw_address(TESTNET["standard"], off_curve, view_pub), "not a curve point"),
        ("an address already on line 1", good, "the same address as line 1"),
    ]
    wrong = []
    for name, addr, why in address_cases:
        reason = refusal(f"{good} {COIN}\n{addr} {COIN}\n") or "accepted"
        if not (reason.startswith("line 2: ") and why in reason):
            wrong.append(f"{name}: {reason}")
    with open(f"{TMP}/bad.txt", "w") as f:
        f.write(f"{good} {COIN}\n{address_cases[0][1]} {COIN}\n")
    cli = subprocess.run([sys.executable, TOOL, "hash", "--network", "testnet", "--manifest", f"{TMP}/bad.txt"],
                         capture_output=True, text=True, env=ENV)
    check("block1.py refuses, naming the line: a bad checksum, another network's address, an integrated address, "
          "a subaddress, a key that is not a curve point, an address already on an earlier line (claims to one "
          "address must be merged); the command exits with an error",
          raw_address(TESTNET["standard"], spend_pub, view_pub) == good and not wrong and cli.returncode != 0
          and "manifest refused: line 2: bad address checksum" in cli.stderr, wrong or cli.stderr.strip())

    format_cases = [
        ("amount 0", f"{good} 0\n", "line 1: not '<address> <amount>'"),
        ("amount with a leading zero", f"{good} 01\n", "line 1: not '<address> <amount>'"),
        ("two spaces", f"{good}  1\n", "line 1: not '<address> <amount>'"),
        ("CR LF line end", f"{good} 1\r\n", "line 1: not '<address> <amount>'"),
        ("empty line", f"{good} 1\n\n", "line 2: not '<address> <amount>'"),
        ("no line feed at the end", f"{good} 1", "the manifest must end with a line feed"),
    ]
    wrong = [name for name, text, why in format_cases if not (refusal(text) or "").startswith(why)]
    check("block1.py refuses: amount 0, an amount with a leading zero, two spaces, a CR LF line end, an empty line, "
          "no line feed at the end", not wrong, wrong)

    at_limit = b1.claims_transaction(f"{good} {M - GENESIS_REWARD}\n".encode(), "testnet")
    over = refusal(f"{good} {M - GENESIS_REWARD - COIN}\n{keys[1]['address']} {COIN + 1}\n")
    check("block1.py accepts a total of exactly 10^18 - 20 OMB (what consensus allows) and refuses 1 atomic unit more",
          at_limit["total"] == M - GENESIS_REWARD and (over or "").startswith("line 2: the total exceeds"), over)

    n = 13_331                                            # 6 amounts take 6 bytes as a varint, the rest 5
    size = 43 + 5 + len(b1.varint(n)) + 6 * (6 + 34) + (n - 6) * (5 + 34) + (1 + 33) + 1 + 1
    msg = refusal(f"{good} {2**35}\n" * 6 + f"{good} {COIN}\n" * (n - 6))
    check(f"block1.py refuses a block 1 of {size:,} bytes: the limit is 520,000 (submit_block's 1 MiB request "
          f"limit, the block in hex)", size == 520_001
          and msg == "block 1 would be 520,001 bytes, above the 520,000-byte limit", msg)

    with open(f"{TMP}/other.txt", "w") as f:
        f.write(f"{good} {COIN}\n")
    cli = subprocess.run([sys.executable, TOOL, "mine", "--network", "testnet", "--manifest", f"{TMP}/other.txt",
                          "--daemon", "127.0.0.1:1"], capture_output=True, text=True, env=ENV)
    check("block1.py mine stops, before contacting any daemon, when the manifest's hash is not the network's "
          "BLOCK1_CLAIMS_TX_HASH", cli.returncode != 0 and "not mining:" in cli.stderr, cli.stderr.strip()[-200:])

    # 2. Consensus on testnet, with --fixed-difficulty 1 so that nonce 0 always meets the difficulty
    alog = f"{TMP}/testnet-a.log"
    p = daemon("testnet", "testnet-a", "--fixed-difficulty", "1")
    genesis = header(PORT, 0)["hash"]
    gid = bytes.fromhex(genesis)

    def height(port=PORT):
        return result(port, "get_info")["height"]

    def top(port=PORT):
        return result(port, "get_last_block_header")["block_header"]["hash"]

    def alt_chains():
        return result(PORT, "get_alternate_chains").get("chains", [])

    def orphan(block_id):
        return result(PORT, "get_block_header_by_hash", {"hash": block_id})["block_header"]["orphan_status"]

    t1 = template(PORT, good)
    check("an ordinary block 1 from the daemon's template is rejected: it does not carry the claims transaction",
          t1["height"] == 1 and rejected(PORT, t1["blocktemplate_blob"], alog, NOT_CLAIMS) and height() == 1)

    o0 = t["outs"][0]
    g_point = b1.pt_encode(b1.G)                          # a valid point that no claim uses
    variants = [
        ("an output key", {"outs": [(o0[0], 3, g_point, o0[3])] + t["outs"][1:]}),
        ("an amount (1 atomic unit more)", {"outs": [(o0[0] + 1, 3, o0[2], o0[3])] + t["outs"][1:]}),
        ("the transaction public key R", {"extra": b"\x01" + g_point}),
    ]
    for what, change in variants:
        blob = build_prefix({**t, **change}) + b"\x00"
        check(f"a block 1 whose claims transaction differs in {what} is rejected",
              rejected(PORT, block1(blob, L - 1, gid).hex(), alog, NOT_CLAIMS) and height() == 1)

    hdr = b1.block_header(16, 16, L - 1, gid, 0)
    main1 = b1.block_id(hdr, tx["hash"]).hex()
    got = submit_id(PORT, b1.block_blob(hdr, tx["blob"]).hex())
    h1 = header(PORT, 1) if height() == 2 else {}
    check("the claims block 1 is accepted: the daemon reports block1.py's block id, the compiled miner transaction "
          "hash, no other transaction and reward P",
          got == main1 and h1.get("hash") == main1 and h1.get("miner_tx_hash") == want_hash
          and h1.get("num_txes") == 0 and h1.get("reward") == P,
          f"{h1['miner_tx_hash']}, reward {omb(h1['reward'])}" if h1 else "not accepted")
    if not h1:
        raise RuntimeError("the claims block was not accepted; the remaining checks need it")

    s = result(PORT, "get_coinbase_tx_sum", {"height": 0, "count": 2})
    t2 = template(PORT, good)
    check("generated coins are 20 + 150,000,000 OMB, so the template for block 2 offers (10^18 - 20 OMB - P) / "
          "50,000,000 = 16.999999600 OMB",
          s["emission_amount"] == GENESIS_REWARD + P and t2["height"] == 2 and t2["expected_reward"] == want2
          and want2 == 16_999_999_600, f"{omb(s['emission_amount'])}; block 2: {omb(t2['expected_reward'])}")

    t1 = template(PORT, good, prev=genesis)
    check("side chain: an ordinary block 1 is rejected before it is stored (no alternative chain appears)",
          t1["height"] == 1 and rejected(PORT, t1["blocktemplate_blob"], alog, NOT_CLAIMS)
          and height() == 2 and alt_chains() == [])

    hdr = b1.block_header(16, 16, L - 2, gid, 0)
    alt1 = b1.block_id(hdr, tx["hash"]).hex()
    got = submit_id(PORT, b1.block_blob(hdr, tx["blob"]).hex())
    chains = alt_chains()
    check("side chain: a second claims block 1 (same transaction, another timestamp) is stored as an alternative "
          "block; the main chain stays",
          got == alt1 and height() == 2 and top() == main1 and orphan(alt1)
          and [c["block_hash"] for c in chains] == [alt1], [c["block_hash"][:16] for c in chains])

    t2 = template(PORT, good, prev=alt1)
    alt2 = submit_id(PORT, t2["blocktemplate_blob"])
    hs = [header(PORT, h)["hash"] for h in range(height())]
    check("a block 2 on it makes that side chain longer: the chain reorganizes onto it (the claims block passes "
          "the reward rule again) and block 2 pays 16.999999600 OMB",
          alt2 is not None and hs == [genesis, alt1, alt2] and orphan(main1) and t2["expected_reward"] == want2
          and header(PORT, 2)["reward"] == want2, f"height {len(hs)}")
    stop(p)

    # 3. End to end on testnet: block1.py mines block 1 at the real minimum difficulty, the wallets find the claims
    blog = f"{TMP}/testnet-b.log"
    p = daemon("testnet", "testnet-b")
    mf = f"{TMP}/testnet-claims.txt"
    gen = subprocess.run([sys.executable, TOOL, "synthetic-testnet", "--out", mf],
                         capture_output=True, text=True, env=ENV)
    run = subprocess.run([sys.executable, TOOL, "mine", "--network", "testnet", "--manifest", mf,
                          "--daemon", f"127.0.0.1:{PORT}", "--timestamp", str(L - 1),
                          "--out", f"{TMP}/block1.hex", "--submit"], capture_output=True, text=True, env=ENV)
    mined = re.search(r"^block 1\s+: ([0-9a-f]{64}) \(([\d,]+) bytes", run.stdout, re.M)
    h1 = header(PORT, 1) if height() == 2 else {"hash": "", "wide_difficulty": "0x0", "timestamp": 0}
    written = os.path.getsize(f"{TMP}/block1.hex") // 2 if os.path.exists(f"{TMP}/block1.hex") else 0
    check("block1.py mine --submit: its hash matches cryptonote_config.h, and block 1, dated 1 s before launch and "
          "mined through calc_pow at testnet's minimum difficulty 1,000, is accepted",
          gen.returncode == 0 and open(mf, "rb").read() == manifest and run.returncode == 0
          and f"{want_hash}  (matches)" in run.stdout and re.search(r"^submit_block\s+: OK$", run.stdout, re.M)
          and mined and mined[1] == h1["hash"] and height() == 2 and int(h1["wide_difficulty"], 16) == 1000
          and h1["timestamp"] == L - 1 and written == tx["block_size"] == int(mined[2].replace(",", "")),
          run.stderr.strip()[-300:] or (mined[0] if mined else run.stdout[-300:]))
    if height() != 2:
        raise RuntimeError("block1.py's block 1 was not accepted; the remaining checks need it")
    check(f"block 1 weighs {len(tx['blob']):,} bytes, above the 300,000-byte penalty-free zone, and is paid in full: "
          f"reward P",
          h1["block_weight"] == len(tx["blob"]) > 300_000 and h1["reward"] == P,
          f"weight {h1['block_weight']:,}, reward {omb(h1['reward'])}")

    burn = b1.address(TESTNET["standard"], BURN, BURN)
    blob, b2, diff2 = make_block(PORT, burn, L)
    ok = submit_id(PORT, blob) == b2
    check("block 2, dated at launch and mined at difficulty 1,000, is accepted and pays exactly 16.999999600 OMB",
          ok and diff2 == 1000 and header(PORT, 2)["reward"] == want2, omb(header(PORT, 2)["reward"]) if ok else "")

    # Blocks 3-62 at difficulty 1, so that block 1's outputs unlock (unlock height 61)
    stop(p)
    p = daemon("testnet", "testnet-b", "--fixed-difficulty", "1")
    while height() < 63:
        tn = template(PORT, burn)
        if not submit_id(PORT, tn["blocktemplate_blob"]):
            raise RuntimeError(f"block {tn['height']} was not accepted")

    os.makedirs(f"{TMP}/wallets")
    start([f"{BIN}/ombre-wallet-rpc", "--testnet", "--daemon-address", f"127.0.0.1:{PORT}",
           "--rpc-bind-port", str(WALLET_PORT), "--disable-rpc-login", "--wallet-dir", f"{TMP}/wallets",
           "--log-file", f"{TMP}/wallet.log", "--shared-ringdb-dir", f"{TMP}/ringdb"], "wallet")
    wait_rpc(WALLET_PORT, "get_version")

    def wallet(k, create=False):
        """Opens test wallet k (1-4), creating it from its keys with restore height 0, and refreshes it."""
        w = keys[k - 1]
        if create:
            result(WALLET_PORT, "generate_from_keys", {"restore_height": 0, "filename": f"w{k}", "password": "",
                                                       "address": w["address"], "spendkey": w["spend_secret"],
                                                       "viewkey": w["view_secret"]})
        else:
            result(WALLET_PORT, "open_wallet", {"filename": f"w{k}", "password": ""})
        result(WALLET_PORT, "auto_refresh", {"enable": False})
        result(WALLET_PORT, "refresh")
        return result(WALLET_PORT, "get_balance", {"account_index": 0})

    for k, w in enumerate(keys, 1):
        bal = wallet(k, create=True)
        inc = result(WALLET_PORT, "incoming_transfers", {"transfer_type": "all", "account_index": 0})
        inc = inc.get("transfers", [])
        check(f"test wallet {k}, restored from its keys (restore height 0, default refresh type), finds exactly its "
              f"claim among the 9,004 outputs of block 1: {omb(w['total'])} OMB, unlocked at height 63",
              [(x["block_height"], x["amount"], x["tx_hash"]) for x in inc] == [(1, w["total"], want_hash)]
              and bal["balance"] == bal["unlocked_balance"] == w["total"],
              f"{len(inc)} output(s), balance {omb(bal['balance'])}, unlocked {omb(bal['unlocked_balance'])}")
        result(WALLET_PORT, "close_wallet")

    wallet(1)
    sent = result(WALLET_PORT, "transfer", {"destinations": [{"amount": 1_000 * COIN, "address": keys[1]["address"]}],
                                            "account_index": 0, "priority": 0})
    result(WALLET_PORT, "close_wallet")
    txid = sent["tx_hash"]

    def pool():
        return post(PORT, "get_transaction_pool_hashes", {}).get("tx_hashes", [])

    check("test wallet 1 sends 1,000 OMB to test wallet 2 from its block-1 output; the transaction enters the pool",
          sent["amount"] == 1_000 * COIN and pool() == [txid], f"fee {omb(sent['fee'])}")

    check("side chain: a block 1 carrying the claims transaction plus that pooled transaction is rejected, and the "
          "transaction stays in the pool",
          rejected(PORT, block1(tx["blob"], L - 3, gid, [bytes.fromhex(txid)]).hex(), blog, BESIDES)
          and alt_chains() == [] and pool() == [txid] and height() == 63)

    wait_for_pool()
    tn = template(PORT, burn)
    ok = submit_id(PORT, tn["blocktemplate_blob"]) is not None
    in_block = result(PORT, "get_block", {"height": 63}).get("tx_hashes", []) if ok else []
    bal1 = wallet(1)
    result(WALLET_PORT, "close_wallet")
    bal2 = wallet(2)
    result(WALLET_PORT, "close_wallet")
    check("block 63 confirms the transaction: wallet 2 gains exactly 1,000 OMB, wallet 1 pays 1,000 OMB plus the fee",
          ok and in_block == [txid] and pool() == [] and bal2["balance"] == keys[1]["total"] + 1_000 * COIN
          and bal1["balance"] == keys[0]["total"] - 1_000 * COIN - sent["fee"],
          f"wallet 1 {omb(bal1['balance'])}, wallet 2 {omb(bal2['balance'])}")

    # A second node syncs blocks 0-63, block 1 included, from the first one over peer-to-peer (127.0.0.1 only)
    stop(p)
    local = ("--fixed-difficulty", "1", "--p2p-bind-ip", "127.0.0.1", "--allow-local-ip", "--igd", "disabled")
    p = daemon("testnet", "testnet-b", *local, "--p2p-bind-port", str(P2P_A),
               "--add-exclusive-node", f"127.0.0.1:{P2P_B}", offline=False)
    want_top = header(PORT, 63)["hash"]       # by height: a node that has no peer yet answers get_last_block_header "BUSY"
    q = daemon("testnet", "testnet-c", *local, "--p2p-bind-port", str(P2P_B), "--rpc-bind-port", str(RPC_B),
               "--add-exclusive-node", f"127.0.0.1:{P2P_A}", port=RPC_B, offline=False)
    end = time.time() + 180
    while (info := result(RPC_B, "get_info"))["height"] < 64 or not info["synchronized"]:
        if time.time() > end:
            break
        time.sleep(1)
    check("a second node syncs blocks 0-63 over peer-to-peer, with block 1 in full, and has the same top block",
          info["height"] == 64 and info["synchronized"] and header(RPC_B, 63)["hash"] == want_top
          and header(RPC_B, 1)["miner_tx_hash"] == want_hash,
          f"height {info['height']}, synchronized {info['synchronized']}")
    stop(q)
    stop(p)

    # 4. Mainnet and stagenet (no claims hash yet) and regtest (never one) keep an ordinary block 1
    ordinary = []
    for net in ("mainnet", "stagenet"):
        port = NET[net]["rpc_port"]
        p = daemon(net, net, "--fixed-difficulty", "1")
        tn = template(port, b1.address(NET[net]["standard"], BURN, BURN))
        ordinary.append(submit_id(port, tn["blocktemplate_blob"]) is not None and height(port) == 2)
        stop(p)
    check("mainnet and stagenet, whose BLOCK1_CLAIMS_TX_HASH is empty: an ordinary block 1 is accepted",
          ordinary == [True, True], ordinary)
    port = NET["mainnet"]["rpc_port"]
    p = daemon("regtest", "regtest")
    result(port, "generateblocks", {"amount_of_blocks": 2,
                                    "wallet_address": b1.address(NET["mainnet"]["standard"], BURN, BURN)})
    check("regtest, which uses mainnet's settings and keeps upstream rules: generateblocks mines blocks 1 and 2",
          height(port) == 3)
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
