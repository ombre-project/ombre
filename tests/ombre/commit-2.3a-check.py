#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 2.3a check, version 5 (runs before and after the renames of commit 2.5a; version 5 names the programs in
# its results as they are named in the bin folder). Standard library only; needs Python 3.15 or newer.
# Checks: program versions; genesis transaction, unit names and fee message in the binaries; block 0 on all
# three networks, with each genesis hash also recomputed in pure Python (Keccak-256); 200 regtest blocks
# against (M - A) / 50,000,000; coinbase sum and 9-decimal printing; fee scale; wallet balance; and the
# wallet's `set unit` command accepting the four Ombre units and rejecting Monero's.
# Run from the source folder:
#   python3.15 tests/ombre/commit-2.3a-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-2.3a-check.py build/release/bin)
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import importlib.util, json, os, re, shutil, struct, subprocess, tempfile, time, urllib.request

BIN = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "build/release/bin")
# From commit 2.5a on, the programs are ombred and ombre-* and the version is Ombre's own (src/version.cpp.in).
# This check takes both from the bin folder and the source, so it runs before and after that commit.
def program(name):
    new = "ombred" if name == "monerod" else name.replace("monero-", "ombre-", 1)
    return new if os.path.exists(f"{BIN}/{new}") else name
VERSION = re.search(r'#define DEF_MONERO_VERSION "([^"]+)"', open("src/version.cpp.in").read())[1]
M, D, COIN = 10**18, 50_000_000, 10**9
GENESIS_REWARD = M // D                                   # 20 OMB
REGTEST_BLOCKS = 200
NETS = frozendict(
    mainnet=frozendict(flags=(), rpc=19744, nonce=10000,
                       hash="2332d5cb4390d0b05b54181b2ee43784092ec963cb417d5c291df69e68832a26"),
    testnet=frozendict(flags=("--testnet",), rpc=29744, nonce=10001,
                       hash="d482cf7fd283590e41da304e6b5c539be31449a59e1c8dcdbf44287eb87f0a1b"),
    stagenet=frozendict(flags=("--stagenet",), rpc=39744, nonce=10002,
                        hash="2c6413edda8886b2d0ee333c9bd5ea126d29686421a0725edc82299831973044"),
)
OMBRE_UNITS = ("milliombre", "microombre", "nanoombre", "ombre")   # "ombre" last, so it is a real change
MONERO_UNITS = ("monero", "millinero", "piconero")
ENV = {**os.environ, "LANG": "en"}        # the programs pick their translation from LANG; keep them in English
TMP = tempfile.mkdtemp(prefix="ombre-2.3a-")
RINGDB = ["--shared-ringdb-dir", f"{TMP}/ringdb"]   # keep the test wallets' ring data out of ~/.shared-ringdb
procs, results = [], []

def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""))
    results.append(bool(ok))

def rpc(port, method, params=None):
    body = json.dumps({"jsonrpc": "2.0", "id": "0", "method": method, "params": params or {}}).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/json_rpc", body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.load(r)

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
                         stdout=open(f"{TMP}/{name}.out", "w"), stderr=subprocess.STDOUT)
    procs.append(p)
    return p

def stop(p):
    p.terminate()
    try:
        p.wait(timeout=60)
    except subprocess.TimeoutExpired:
        p.kill()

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

def genesis_block_hash(tx_hex, nonce):
    blob = (varint(1) + varint(0) + varint(0) + bytes(32) + struct.pack("<I", nonce)   # header: v1.0, time 0
            + keccak256(bytes.fromhex(tx_hex)) + varint(1))                           # merkle root, 1 tx
    return keccak256(varint(len(blob)) + blob).hex()

def wallet_cli(wallet, *args):
    r = subprocess.run([f"{BIN}/{program('monero-wallet-cli')}", "--offline", *RINGDB, "--wallet-file", wallet, "--password", "",
                        "--log-file", f"{TMP}/cli.log", *args],
                       input="\n", capture_output=True, text=True, timeout=120, env=ENV)
    return r.stdout + r.stderr

try:
    assert keccak256(b"").hex() == "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"

    # 1. Binaries: versions, genesis transaction, unit names, fee message
    head = subprocess.run(["git", "rev-parse", "--short=9", "HEAD"],
                          capture_output=True, text=True, check=True).stdout.strip()
    for b in map(program, ("monerod", "monero-wallet-cli", "monero-wallet-rpc")):
        out = subprocess.run([f"{BIN}/{b}", "--version"], capture_output=True, text=True, env=ENV).stdout.strip()
        check(f"{b} --version is v{VERSION}-{head}", f"(v{VERSION}-{head})" in out, out)
    spec = importlib.util.spec_from_file_location("genesis", "utils/ombre/genesis.py")
    genesis = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(genesis)
    genesis_hex, _, _ = genesis.genesis_tx(genesis.read_phrase("utils/ombre/genesis-phrase.txt"))
    monerod_bytes = open(f"{BIN}/{program('monerod')}", "rb").read()
    check(f"{program('monerod')} contains the GENESIS_TX that utils/ombre/genesis.py derives from the phrase",
          genesis_hex.encode() + b"\x00" in monerod_bytes, genesis_hex[:24] + "...")
    cli_bytes = open(f"{BIN}/{program('monero-wallet-cli')}", "rb").read()
    check(f"{program('monero-wallet-cli')} contains the four Ombre unit names",
          all(u.encode() + b"\x00" in cli_bytes for u in OMBRE_UNITS))
    rpc_bytes = open(f"{BIN}/{program('monero-wallet-rpc')}", "rb").read()
    check(f"{program('monero-wallet-rpc')} fee message says nanoombre, not piconero",
          b" nanoombre per byte and " in rpc_bytes and b" piconero per byte and " not in rpc_bytes)

    # 2. Genesis block on each network: hash recomputed in pure Python, then checked against monerod
    for net, cfg in NETS.items():
        check(f"{net}: genesis hash recomputed independently (Keccak-256)",
              genesis_block_hash(genesis_hex, cfg["nonce"]) == cfg["hash"])
        p = start([f"{BIN}/{program('monerod')}", *cfg["flags"], "--offline", "--non-interactive",
                   "--data-dir", f"{TMP}/{net}", "--log-file", f"{TMP}/{net}.log"], f"daemon-{net}")
        info = wait_rpc(cfg["rpc"], "get_info")["result"]
        h0 = rpc(cfg["rpc"], "get_block_header_by_height", {"height": 0})["result"]["block_header"]
        check(f"{net}: genesis block accepted (height 1)", info.get("height") == 1, info.get("height"))
        check(f"{net}: {program('monerod')} reports the same genesis hash", h0["hash"] == cfg["hash"], h0["hash"])
        check(f"{net}: block 0 pays exactly 20 OMB", h0["reward"] == GENESIS_REWARD, omb(h0["reward"]))
        stop(p)

    # 3. Regtest: 200 blocks mined to a wallet, every reward checked against (M - A) / D
    start([f"{BIN}/{program('monerod')}", "--regtest", "--offline", "--non-interactive", "--fixed-difficulty", "1",
           "--data-dir", f"{TMP}/regtest", "--log-file", f"{TMP}/regtest.log"], "daemon-regtest")
    wait_rpc(19744, "get_info")
    os.makedirs(f"{TMP}/wallets")
    start([f"{BIN}/{program('monero-wallet-rpc')}", "--daemon-address", "127.0.0.1:19744", "--rpc-bind-port", "19746",
           "--disable-rpc-login", "--wallet-dir", f"{TMP}/wallets", "--log-file", f"{TMP}/wallet.log",
           "--shared-ringdb-dir", f"{TMP}/ringdb",
           # the wallet still has Monero's hard-fork heights until Commit 2.3b replaces them
           "--allow-mismatched-daemon-version"], "wallet-regtest")
    wait_rpc(19746, "get_version")
    r = rpc(19746, "create_wallet", {"filename": "t", "password": "", "language": "English"})
    if "error" in r:
        raise RuntimeError(f"create_wallet: {r['error']}")
    addr = rpc(19746, "get_address", {"account_index": 0})["result"]["address"]
    g = rpc(19744, "generateblocks", {"amount_of_blocks": REGTEST_BLOCKS, "wallet_address": addr})
    if "error" in g:
        raise RuntimeError(f"generateblocks: {g['error']}")

    expected, a = [GENESIS_REWARD], GENESIS_REWARD
    for _ in range(REGTEST_BLOCKS):
        reward = (M - a) // D
        expected.append(reward)
        a += reward
    headers = rpc(19744, "get_block_headers_range",
                  {"start_height": 0, "end_height": REGTEST_BLOCKS})["result"]["headers"]
    actual = [h["reward"] for h in headers]
    bad = [h for h in range(len(expected)) if h >= len(actual) or actual[h] != expected[h]]
    check(f"blocks 0-{REGTEST_BLOCKS}: every reward equals (M - A) / 50,000,000 exactly", not bad,
          f"first mismatch at height {bad[0]}" if bad else f"block 1 = {omb(actual[1])}, block {REGTEST_BLOCKS} = {omb(actual[-1])}")
    cts = rpc(19744, "get_coinbase_tx_sum", {"height": 0, "count": REGTEST_BLOCKS + 1})["result"]
    check("coinbase sum of blocks 0-200 equals the tracked supply", cts["emission_amount"] == a, omb(cts["emission_amount"]))
    # As a client of the running daemon, monerod still creates its data folder and log: keep both in TMP.
    printed = subprocess.run([f"{BIN}/{program('monerod')}", "--rpc-bind-port", "19744", "--data-dir", f"{TMP}/print",
                              "--log-file", f"{TMP}/print.log", "print_coinbase_tx_sum", "0", str(REGTEST_BLOCKS + 1)],
                             capture_output=True, text=True, env=ENV).stdout
    check(f"{program('monerod')} prints amounts with 9 decimals", f" {omb(a)} " in printed, omb(a))
    fee = rpc(19744, "get_fee_estimate")["result"]
    check("fee quantization mask is 10 (9 decimals)", fee.get("quantization_mask") == 10, fee.get("quantization_mask"))
    check("lowest fee per byte is in the expected range (100-5,000 atomic units)", 100 <= fee.get("fee", 0) <= 5000, fee.get("fee"))
    rpc(19746, "refresh")
    bal = rpc(19746, "get_balance", {"account_index": 0})["result"]["balance"]
    check("wallet balance equals the sum of rewards of blocks 1-200", bal == a - GENESIS_REWARD, omb(bal))

    # 4. monero-wallet-cli `set unit`: the command and its arguments must be separate words
    cli_wallet = f"{TMP}/cli-wallet"
    subprocess.run([f"{BIN}/{program('monero-wallet-cli')}", "--offline", *RINGDB, "--generate-new-wallet", cli_wallet,
                    "--password", "", "--mnemonic-language", "English", "--log-file", f"{TMP}/cli.log", "version"],
                   input="\n", capture_output=True, text=True, timeout=120, env=ENV, check=True)
    for unit in OMBRE_UNITS:
        out = wallet_cli(cli_wallet, "set", "unit", unit)
        listing = wallet_cli(cli_wallet, "set")
        shown = [line.strip() for line in listing.splitlines() if line.strip().startswith("unit = ")]
        check(f"wallet accepts `set unit {unit}`", "Error" not in out and shown == [f"unit = {unit}"],
              shown[0] if shown else "no 'unit =' line")
    for unit in MONERO_UNITS:
        out = wallet_cli(cli_wallet, "set", "unit", unit)
        check(f"wallet rejects `set unit {unit}`", "Error: invalid unit" in out)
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
