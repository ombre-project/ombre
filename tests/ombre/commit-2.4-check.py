#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 2.4 check (v5: runs before and after commit 3.14, from which on the daemon no longer logs the number of its
# seed nodes; v4: runs before and after the renames of commit 2.5a). Standard library only; needs Python 3.15 or newer.
# Checks that no Monero network service is left: no seed nodes, DNS seeds, Tor/I2P seeds, MoneroPulse domains,
# update addresses, donation address, checkpoints or precomputed block hashes inside any program in the bin
# folder; that mainnet block 1 is accepted now that Monero's height-1 checkpoint is gone, while block 2 still
# cannot be made before the (placeholder) launch time; that a mainnet daemon running online finds no seed node,
# opens no connection, and runs its update check without any DNS query; and that the wallet's donate command
# is gone.
# Run from the source folder:
#   python3.15 tests/ombre/commit-2.4-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-2.4-check.py build/release/bin)
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import hashlib, json, os, re, shutil, struct, subprocess, tempfile, threading, time, urllib.request

BIN = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "build/release/bin")
# From commit 2.5a on, the programs are ombred and ombre-* and the version is Ombre's own (src/version.cpp.in).
# This check takes both from the bin folder and the source, so it runs before and after that commit.
def program(name):
    new = "ombred" if name == "monerod" else name.replace("monero-", "ombre-", 1)
    return new if os.path.exists(f"{BIN}/{new}") else name
VERSION = re.search(r'#define DEF_MONERO_VERSION "([^"]+)"', open("src/version.cpp.in").read())[1]
PROGRAMS = tuple(map(program, ("monerod", "monero-wallet-cli", "monero-wallet-rpc")))
MAINNET_RPC, MAINNET_LAUNCH = 19744, 4102444800
# Monero endpoints and data compiled into the programs until this commit (compared in lower case).
# donate.getmonero.org is not listed: the embedded translations still quote it until they are removed.
MONERO_TEXT = frozendict(
    moneropulse="moneropulse",                       # DNS checkpoints, update records, blocklist, DNSSEC probe
    moneroseeds="moneroseeds",                       # DNS seed domains
    downloads="downloads.getmonero.org",             # update download address
    updates="updates.getmonero.org",
    donation="888tnkzrpn6jsegekjmnabu4tbzc2dt29epavkrxbansanjypbb3iq1ybrk1uxcdrsikc9dhwmvgn5s9cquiyoogdavup3h",
    seed_ip_1="176.9.0.187", seed_ip_2="88.198.163.90", seed_ip_3="192.99.8.110",
    seed_ip_4="37.187.74.171", seed_ip_5="88.99.195.15", seed_ip_6="5.104.84.64",
    tor_1="zbjkbsxc5munw3qusl7j2hpcmikhqocdf4pqhnhtpzw5nt5jrmofptid",
    tor_2="plowsof3t5hogddwabaeiyrno25efmzfxyro2vligremt7sxpsclfaid",
    tor_3="plowsoffjexmxalw73tkjmf422gq6575fc7vicuu4javzn2ynnte6tyd",
    tor_4="plowsofe6cleftfmk2raiw5h2x66atrik3nja4bfd3zrfa2hdlgworad",
    tor_5="aclc4e2jhhtr44guufbnwk5bzwhaecinax4yip4wr4tjn27sjsfg6zqd",
    tor_6="lykcas4tus7mkm4bhsgqe4drtd4awi7gja24goscc47xfgzj54yofyqd",
    i2p_1="uqj3aphckqtjsitz7kxx5flqpwjlq5ppr3chazfued7xucv3nheq",
    i2p_2="vdmnehdjkpkg57nthgnjfuaqgku673r5bpbqg56ix6fyqoywgqrq",
    i2p_3="ugnlcdciyhghh2zert7c3kl4biwkirc43ke33jiy5slnd3mv2trq",
    checkpoint_mainnet_1="771fbcd656ec1464d3a02ead5e18644030007a0fc664c0a964d30922821a8148",
    checkpoint_mainnet_3784000="d2962a542632343fc953760e3e26cc5bb219eb4ed65f5b2e7c6a67251b9a05df",
    checkpoint_testnet_0="48ca7cd3c8de5b6a4d53d2861fbdaedca141553559f9be9520068053cda8430b",
    checkpoint_testnet_1450000="87562ca6786f41556b8d5b48067303a57dc5ca77155b35199aedaeca1550f5a0",
    checkpoint_stagenet_0="76ee3cc98646292206cd3e86f74d88b4dcc1d937088645e9b0cbca84b7ce74eb",
    checkpoint_stagenet_550000="409f68cddd8e74b37469b41c1e61250d81c5776b42264f416d5d27c4626383ed",
)
# the first and last of Monero's 7,390 precomputed block hashes (src/blocks/checkpoints.dat), compared as raw bytes
MONERO_BLOCK_HASHES = frozendict(
    precomputed_first=bytes.fromhex("1adffbaf832784406018009e07d3dc3a39da7edb6632523c119ed8acb32eb934"),
    precomputed_last=bytes.fromhex("17b7b8f896f26c2b2a544a8ce0cb03175962b2fe60f4c23ecc30d2703b7c20c0"),
)
WORKERS = 2                                               # monerod's RPC server runs 2 threads
ENV = {**os.environ, "LANG": "en"}        # the programs pick their translation from LANG; keep them in English
TMP = tempfile.mkdtemp(prefix="ombre-2.4-")
RINGDB = ["--shared-ringdb-dir", f"{TMP}/ringdb"]   # keep the test wallets' ring data out of ~/.shared-ringdb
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

def wallet_cli(wallet, *args):
    r = subprocess.run([f"{BIN}/{program('monero-wallet-cli')}", "--offline", *RINGDB, "--wallet-file", wallet, "--password", "",
                        "--log-file", f"{TMP}/cli.log", *args],
                       input="\n", capture_output=True, text=True, timeout=120, env=ENV)
    return r.stdout + r.stderr

try:
    # 1. Versions
    head = subprocess.run(["git", "rev-parse", "--short=9", "HEAD"],
                          capture_output=True, text=True, check=True).stdout.strip()
    for b in PROGRAMS:
        out = subprocess.run([f"{BIN}/{b}", "--version"], capture_output=True, text=True, env=ENV).stdout.strip()
        check(f"{b} --version is v{VERSION}-{head}", f"(v{VERSION}-{head})" in out, out)

    # 2. No Monero endpoint, checkpoint or precomputed block hash inside any program
    programs = sorted(f for f in os.listdir(BIN) if os.path.isfile(f"{BIN}/{f}") and os.access(f"{BIN}/{f}", os.X_OK))
    hits = {}
    for b in programs:
        raw = open(f"{BIN}/{b}", "rb").read()
        low = raw.lower()
        found = [name for name, text in MONERO_TEXT.items() if text.encode() in low]
        found += [name for name, data in MONERO_BLOCK_HASHES.items() if data in raw]
        if found:
            hits[b] = found
    check(f"no program in the bin folder contains a Monero seed, domain, address, checkpoint or block hash",
          set(PROGRAMS) <= set(programs) and not hits,
          "; ".join(f"{b}: {', '.join(f)}" for b, f in hits.items())
          or f"{len(programs)} programs, {len(MONERO_TEXT) + len(MONERO_BLOCK_HASHES)} patterns")
    dats = {f: os.path.getsize(f"src/blocks/{f}") for f in sorted(os.listdir("src/blocks")) if f.endswith(".dat")}
    expected = re.search(r'expected_block_hashes_hash\[\] = "([0-9a-f]{64})"',
                         open("src/cryptonote_core/blockchain.cpp").read())
    check("src/blocks: all three .dat files are empty, and blockchain.cpp expects the empty file's SHA-256",
          len(dats) == 3 and not any(dats.values())
          and expected is not None and expected[1] == hashlib.sha256(b"").hexdigest(), dats)

    # 3. Mainnet: block 1 is accepted now; block 2 cannot be made before the launch time.
    #    --fixed-difficulty 1 is monerod's test option; with it every block needs only one hash.
    burn = bytes.fromhex("8130f91ac529e0fc9813944348461b1446de347c70b5f92417e1305542c4d029")
    addr = address(7, burn, burn)
    mlog = f"{TMP}/mainnet.log"
    p = start([f"{BIN}/{program('monerod')}", "--offline", "--non-interactive", "--no-zmq", "--fixed-difficulty", "1",
               "--data-dir", f"{TMP}/mainnet", "--log-file", mlog, "--log-level", "0,verify:INFO"], "mainnet")
    wait_rpc(MAINNET_RPC, "get_info")
    blob, _, _ = make_block(MAINNET_RPC, addr, int(time.time()))
    check("mainnet: block 1 is accepted (Monero's checkpoint at height 1 is gone)",
          submit(MAINNET_RPC, blob) and result(MAINNET_RPC, "get_info")["height"] == 2)
    blob, _, _ = make_block(MAINNET_RPC, addr, int(time.time()))
    check("mainnet: block 2 dated now is rejected: before the launch time 4102444800 (placeholder)",
          rejected(MAINNET_RPC, blob, mlog, f"is before the launch time {MAINNET_LAUNCH} at height 2"))
    blob, _, _ = make_block(MAINNET_RPC, addr, MAINNET_LAUNCH)
    check("mainnet: block 2 dated at the launch time is rejected: more than 10 minutes ahead",
          rejected(MAINNET_RPC, blob, mlog, "bigger than local time + 10 minutes")
          and result(MAINNET_RPC, "get_info")["height"] == 2)
    stop(p)

    # 4. Mainnet daemon online (P2P on 127.0.0.1 only; UPnP is off by default): no seed node, no connection,
    #    and the update check runs without any DNS query (the DNS resolver logs every query it makes)
    olog = f"{TMP}/online.log"
    p = start([f"{BIN}/{program('monerod')}", "--non-interactive", "--no-zmq", "--p2p-bind-ip", "127.0.0.1",
               "--data-dir", f"{TMP}/online", "--log-file", olog,
               "--log-level", "0,net.p2p:DEBUG,net.dns:DEBUG,updates:DEBUG"], "online")
    wait_rpc(MAINNET_RPC, "get_info")
    # The daemon logs every seed node it knows ("Seed node: ..."), and "Failed to connect to any, trying seeds"
    # each time it has no peer to connect to and turns to them. Until commit 3.14 it also logged their number.
    counted, turned_to_seeds, updates_checked = [], False, False
    for _ in range(120):
        text = open(olog, errors="replace").read()
        counted = re.findall(r"Number of seed nodes: (\d+)", text)
        turned_to_seeds = "Failed to connect to any, trying seeds" in text
        updates_checked = re.search(r"Checking for a new (monero|ombre) version", text) is not None
        if turned_to_seeds and updates_checked:
            break
        time.sleep(0.5)
    time.sleep(5)
    info = result(MAINNET_RPC, "get_info")
    conns = result(MAINNET_RPC, "get_connections").get("connections", [])
    stop(p)
    text = open(olog, errors="replace").read()
    check("mainnet online: the daemon turns to its seed nodes and has none; no DNS seed lookup, no connection",
          turned_to_seeds and set(counted) <= {"0"} and "Seed node:" not in text and "seed peers" not in text
          and info["outgoing_connections_count"] == 0 and not conns,
          f"turned to seeds: {turned_to_seeds}, seed nodes logged: {text.count('Seed node:')}, "
          f"outgoing {info['outgoing_connections_count']}, connections {len(conns)}")
    check("mainnet online: the update check runs and makes no DNS query",
          updates_checked and "Performing DNSSEC" not in text,
          f"update check {'ran' if updates_checked else 'did not run'}, "
          f"DNS queries {text.count('Performing DNSSEC')}")

    # 5. Wallet: the donate command is gone
    wallet = f"{TMP}/wallet"
    subprocess.run([f"{BIN}/{program('monero-wallet-cli')}", "--offline", *RINGDB, "--generate-new-wallet", wallet, "--password", "",
                    "--mnemonic-language", "English", "--log-file", f"{TMP}/cli.log", "version"],
                   input="\n", capture_output=True, text=True, timeout=120, env=ENV, check=True)
    donate = wallet_cli(wallet, "donate", "1")
    helptext = wallet_cli(wallet, "help") + wallet_cli(wallet, "help", "all")
    check("wallet: `donate` is an unknown command, and neither `help` nor `help all` lists it",
          re.search(r"Unknown command\W+donate\b", donate) is not None and "donate" not in helptext.lower()
          and "transfer" in helptext,
          donate.strip().splitlines()[-1] if donate.strip() else "no output")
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
