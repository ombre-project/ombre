#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.7 check, version 3 (wallet_storage.cpp says how many tests it has, because commit 3.21 adds one to its 6;
# since version 2, when it stops unit_tests for running too long, it keeps what unit_tests printed on both of its
# streams). Standard library only; needs Python 3.15 or newer.
# Commit 3.7 converts upstream's two test wallets in tests/data for Ombre, and fits the tests that read them:
#   wallet_9svHk1     testnet wallet, old cache format; Serialization.portability_wallet reads it
#   wallet_00fd416a   mainnet wallet, newer cache format; the wallet_storage tests copy, store and re-password it
# Each wallet keeps its keys, password, settings and history. Only what Ombre reads differently changes: the decimal
# point in the keys files (12 becomes 9), the genesis hash in the caches, and the newer cache's magic ("monero wallet
# cache" becomes "ombre wallet cache"). Each file is encrypted again with its own key, cipher and IV.
# serialization.cpp expects Ombre's testnet genesis, and upstream's addresses with Ombre's testnet prefix 85;
# wallet_storage.cpp expects upstream's address with Ombre's mainnet prefix 7. The transaction files are unchanged.
# The check reads upstream's files from git by their blob ids, decrypts them and the new files with its own ChaCha
# and Keccak-256, and compares them byte for byte. Then it runs the tests with the unit_tests program in build/tests,
# with their own home and data folders in a temporary folder.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.7-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.7-check.py build/release/bin)
# The argument is the folder of the release programs, as for every check; this check does not need them.
# --unit-tests PATH runs another unit_tests program.
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import argparse, os, re, shutil, struct, subprocess, tempfile

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs (not used by this check)")
p.add_argument("--unit-tests", default="build/tests/tests/unit_tests/unit_tests")
args = p.parse_args()
UNIT = os.path.abspath(args.unit_tests)
SER, WS = "tests/unit_tests/serialization.cpp", "tests/unit_tests/wallet_storage.cpp"
CONFIG, WALLET2_H, DATA = "src/cryptonote_config.h", "src/wallet/wallet2.h", "tests/data"
for path in (SER, WS, CONFIG, WALLET2_H, DATA):
    if not os.path.exists(path):
        sys.exit(f"{path} not found: run this from the Ombre source folder")
# upstream's files, as git stores them: their blob ids
UPSTREAM_BLOB = {"wallet_9svHk1": "a49b6b50ef8766f77da46798cf7c66f8418dd8a0",
                 "wallet_9svHk1.keys": "945283f001cf277d40361865268e06249c9c3100",
                 "wallet_00fd416a": "a1b7898e63cd7dc62cf0ea45d8bdb0aedc0341a0",
                 "wallet_00fd416a.keys": "6908cce1b8228f5632d6d985d523d2d4a595ad36",
                 "unsigned_monero_tx": "4e644bc450c98a5ef03a99a0cf44742346815cbd",
                 "signed_monero_tx": "f1aa1ee8a6c466f253b695fb478e1c05a4df48b8",
                 "outputs": "abb351c29380a2daeb258675886cded6ad96738b"}
# The wallets' ChaCha keys: cn_slow_hash (CryptoNight variant 0) of the password, as wallet2 makes them with
# kdf_rounds 1, from the tests' passwords "test" and "beepbeep". wallet_9svHk1's cache, of the old format, has the
# older key: cn_slow_hash of the wallet's view secret key, spend secret key and the byte 0x8c. The check confirms
# each key: with it, upstream's file decrypts to what that kind of file starts with.
KEY_TEST = bytes.fromhex("405aabf5cee12bbb675f292e821e59c7376f549e998c4c01cc608a58e5160e6d")
KEY_BEEPBEEP = bytes.fromhex("a759132d1fff88682d0a6c2a4b3e0faf45fe8a5acc16f76f61b34f79753745cb")
KEY_9SVHK1_CACHE = bytes.fromhex("9fae5bd984501af90934d45404bf7e6e6087b07d9ed46d74e36333ea98e70d70")
MONERO_GENESIS = {"testnet": bytes.fromhex("48ca7cd3c8de5b6a4d53d2861fbdaedca141553559f9be9520068053cda8430b"),
                  "mainnet": bytes.fromhex("418015bb9ae982a1975da7d79277c2705727a56894ba0fb246adaabb1f4632e3")}
# upstream's addresses in the two tests: two of Monero's testnet (prefix 53), one of its mainnet (prefix 18)
UPSTREAM_TESTNET = ("9svHk1wHPo3ULf2AZykghzcye6sitaRE4MaDjPC6uanTHCynHjJHZaiAb922PojE1GexhhRt1LVf5DC43feyrRZMLXQr3mk",
                    "9xnhrMczQkPeoGi6dyu6BgKAYX4tZsDs6KHCkyTStDBKL4M4pM1gfCR3utmTAcSaKHGa1R5o266FbdnubErmij3oMdLyYgA")
UPSTREAM_MAINNET = "45p2SngJAPSJbqSiUvYfS3BfhEdxZmv8pDt25oW1LzxrZv9Uq6ARagiFViMGUE3gJk5VPWingCXVf1p2tyAy6SUeSHPhbve"
DECIMAL_OLD, DECIMAL_NEW = b'"default_decimal_point":12,', b'"default_decimal_point":9,'
ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
SIZES = [0, 2, 3, 5, 6, 7, 9, 10, 11]                 # base58 length of a block of 0..8 bytes
TMP = tempfile.mkdtemp(prefix="ombre-3.7-")
results = []

def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))

def keccak256(data):
    """Keccak-256 with the original padding (0x01 ... 0x80), as CryptoNote uses; not NIST SHA3-256."""
    rc = [0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000, 0x000000000000808B,
          0x0000000080000001, 0x8000000080008081, 0x8000000000008009, 0x000000000000008A, 0x0000000000000088,
          0x0000000080008009, 0x000000008000000A, 0x000000008000808B, 0x800000000000008B, 0x8000000000008089,
          0x8000000000008003, 0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
          0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008]
    rot = [[0, 36, 3, 41, 18], [1, 44, 10, 45, 2], [62, 6, 43, 15, 61], [28, 55, 25, 21, 56], [27, 20, 39, 8, 14]]
    mask, rate = (1 << 64) - 1, 136
    pad = rate - len(data) % rate
    msg = bytes(data) + (b"\x81" if pad == 1 else b"\x01" + b"\x00" * (pad - 2) + b"\x80")
    s = [[0] * 5 for _ in range(5)]
    for off in range(0, len(msg), rate):
        for i in range(rate // 8):
            s[i % 5][i // 5] ^= int.from_bytes(msg[off + 8 * i:off + 8 * i + 8], "little")
        for r in range(24):
            c = [s[x][0] ^ s[x][1] ^ s[x][2] ^ s[x][3] ^ s[x][4] for x in range(5)]
            d = [c[(x - 1) % 5] ^ (((c[(x + 1) % 5] << 1) | (c[(x + 1) % 5] >> 63)) & mask) for x in range(5)]
            s = [[s[x][y] ^ d[x] for y in range(5)] for x in range(5)]
            b = [[0] * 5 for _ in range(5)]
            for x in range(5):
                for y in range(5):
                    v, n = s[x][y], rot[x][y]
                    b[y][(2 * x + 3 * y) % 5] = ((v << n) | (v >> (64 - n))) & mask if n else v
            s = [[b[x][y] ^ ((~b[(x + 1) % 5][y]) & b[(x + 2) % 5][y]) for y in range(5)] for x in range(5)]
            s[0][0] ^= rc[r]
    return b"".join(s[i % 5][i // 5].to_bytes(8, "little") for i in range(4))

def chacha(rounds, data, key, iv):
    """The original ChaCha of src/crypto/chacha.c: 8-byte IV, 64-bit block counter from 0. It encrypts and decrypts."""
    m32 = 0xFFFFFFFF
    k, n = struct.unpack("<8I", key), struct.unpack("<2I", iv)
    stream = bytearray()
    for blk in range((len(data) + 63) // 64):
        st = [0x61707865, 0x3320646E, 0x79622D32, 0x6B206574, *k, blk & m32, blk >> 32, *n]
        x = st[:]
        for _ in range(rounds // 2):
            for a, b, c, d in ((0, 4, 8, 12), (1, 5, 9, 13), (2, 6, 10, 14), (3, 7, 11, 15),
                               (0, 5, 10, 15), (1, 6, 11, 12), (2, 7, 8, 13), (3, 4, 9, 14)):
                x[a] = (x[a] + x[b]) & m32; t = x[d] ^ x[a]; x[d] = ((t << 16) | (t >> 16)) & m32
                x[c] = (x[c] + x[d]) & m32; t = x[b] ^ x[c]; x[b] = ((t << 12) | (t >> 20)) & m32
                x[a] = (x[a] + x[b]) & m32; t = x[d] ^ x[a]; x[d] = ((t << 8) | (t >> 24)) & m32
                x[c] = (x[c] + x[d]) & m32; t = x[b] ^ x[c]; x[b] = ((t << 7) | (t >> 25)) & m32
        stream += struct.pack("<16I", *((x[i] + st[i]) & m32 for i in range(16)))
    size = len(data)
    return (int.from_bytes(data, "little") ^ int.from_bytes(stream[:size], "little")).to_bytes(size, "little")

def varint(b, i):
    v = shift = 0
    while True:
        v |= (b[i] & 0x7F) << shift
        shift += 7
        i += 1
        if b[i - 1] < 0x80:
            return v, i

def enc_varint(n):
    out = bytearray()
    while n >= 0x80:
        out.append(n & 0x7F | 0x80)
        n >>= 7
    return bytes(out + bytes([n]))

def split(blob):
    """A wallet keys or cache file: 8-byte IV, then the ciphertext as a string (varint length, bytes)."""
    n, i = varint(blob, 8)
    if i + n != len(blob):
        raise ValueError(f"length {n} at byte 8 does not match the file's {len(blob)} bytes")
    return blob[:8], blob[i:]

def decode(address):
    """(prefix, the bytes after it) of a CryptoNote address, or None when it is not base58 of the right shape or its
    checksum is wrong."""
    try:
        raw = b""
        for off in range(0, len(address), 11):
            chunk, n = address[off:off + 11], 0
            for ch in chunk:
                n = n * 58 + ALPHABET.index(ch)
            raw += n.to_bytes(SIZES.index(len(chunk)), "big")
    except (ValueError, OverflowError):
        return None
    body, checksum = raw[:-4], raw[-4:]
    if len(body) < 2 or keccak256(body)[:4] != checksum:
        return None
    prefix, i = varint(body, 0)
    return prefix, body[i:]

def config(name, net):
    """A constant of cryptonote_config.h: mainnet's comes before namespace testnet, testnet's from inside it."""
    text = open(CONFIG).read()
    if net == "testnet":
        m = re.search(r"namespace testnet\s*\{(.*?)\n  \}", text, re.S)
        text = m[1] if m else ""
    else:
        text = text[:text.find("namespace testnet")]
    m = re.search(rf'\b{name} = "?(\w+)"?;', text)
    return m[1] if m else None

def genesis_hash(net):
    """The genesis block's hash, from GENESIS_TX and GENESIS_NONCE: header version 1.0, timestamp 0, no previous
    block, then the Merkle root of the one transaction (its hash) and the transaction count."""
    tx, nonce = config("GENESIS_TX", net), config("GENESIS_NONCE", net)
    blob = (enc_varint(1) + enc_varint(0) + enc_varint(0) + bytes(32) + struct.pack("<I", int(nonce))
            + keccak256(bytes.fromhex(tx)) + enc_varint(1))
    return keccak256(enc_varint(len(blob)) + blob)

def upstream(name):
    """Upstream's file, from git by its blob id."""
    r = subprocess.run(["git", "cat-file", "blob", UPSTREAM_BLOB[name]], capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(f"upstream's {name} (blob {UPSTREAM_BLOB[name]}) is not in this repository")
    return r.stdout

def blob_id(path):
    """The id git gives the file: SHA-1 of "blob <size>", a zero byte and the content."""
    import hashlib
    data = open(path, "rb").read()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()

def run(flt):
    """Runs the tests a filter selects, with their own home and data folders; returns (exit code, tests passed, tests
    failed); exit code None when it was still running after 120 s and was stopped."""
    cmd = [UNIT, "--data-dir", f"{TMP}/data", "--gtest_color=no", f"--gtest_filter={flt}"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=120,
                           env={**os.environ, "LANG": "en", "HOME": f"{TMP}/home"})
        out, rc = r.stdout + r.stderr, r.returncode
    except subprocess.TimeoutExpired as e:          # subprocess.run has stopped the program
        # what it printed on both of its streams; bytes here, whatever text=True asked for
        out = "".join(part.decode(errors="replace") if isinstance(part, bytes) else part
                      for part in (e.stdout, e.stderr) if part)
        rc = None
    out = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", out)            # the log lines' colour codes
    with open(f"{TMP}/run.log", "a") as log:
        log.write(f"=== {' '.join(cmd)}\n{out}\n")
    passed = len(re.findall(r"^\[       OK \] ", out, re.M))
    failed = sorted(set(re.findall(r"^\[  FAILED  \] (\S+?)(?:,| \()", out, re.M)))
    return rc, passed, failed

try:
    ser, ws = open(SER).read(), open(WS).read()
    mainnet_prefix = int(config("CRYPTONOTE_PUBLIC_ADDRESS_BASE58_PREFIX", "mainnet"))
    testnet_prefix = int(config("CRYPTONOTE_PUBLIC_ADDRESS_BASE58_PREFIX", "testnet"))
    genesis = {net: genesis_hash(net) for net in ("mainnet", "testnet")}

    # 1. The program and the two test files
    newest = max(os.path.getmtime(SER), os.path.getmtime(WS))
    built = os.path.getmtime(UNIT) if os.path.isfile(UNIT) else 0
    check("unit_tests is built, after the last change to the two test files", built > newest,
          UNIT if built else f"{UNIT} not found")

    # 2. The tests' sources
    m = re.search(r'pod_to_hex\(w\.m_blockchain\[0\]\) == "([0-9a-f]{64})"', ser)
    check(f"source: portability_wallet expects Ombre's testnet genesis, which this check computes from GENESIS_TX and "
          f"GENESIS_NONCE in cryptonote_config.h", m is not None and m[1] == genesis["testnet"].hex(),
          f"{m[1][:16] if m else 'not found'}...; computed {genesis['testnet'].hex()[:16]}...")

    found = re.findall(r'get_account_address_as_str\(nettype, false, [\w.\[\]]+\) == "(\w+)"', ser)
    keys = [decode(a) for a in UPSTREAM_TESTNET]
    counts = [sum(decode(a) == (testnet_prefix, k[1]) for a in found) for k in keys]
    unchanged = [name for name in ("unsigned_monero_tx", "signed_monero_tx", "outputs")
                 if blob_id(f"{DATA}/{name}") == UPSTREAM_BLOB[name]]
    check(f"source: the transaction tests expect upstream's two testnet addresses with Ombre's testnet prefix "
          f"{testnet_prefix}, 5 times each; the transaction and output files are upstream's, unchanged",
          testnet_prefix == 85 and len(found) == 10 and counts == [5, 5] and len(unchanged) == 3,
          f"{len(found)} addresses, {counts[0]} and {counts[1]} of them upstream's keys with prefix {testnet_prefix}; "
          f"unchanged: {', '.join(unchanged) or 'none'}")

    m = re.search(r'WALLET_00fd416a_PRIMARY_ADDRESS\[\] =\s*"(\w+)"', ws)
    new = decode(m[1]) if m else None
    long_strings = re.findall(r'"([1-9A-HJ-NP-Za-km-z]{95,106})"', ser + ws)
    prefixes = sorted({d[0] for d in map(decode, long_strings) if d} | {-1 for s in long_strings if not decode(s)})
    check(f"source: wallet_storage expects upstream's mainnet address with Ombre's mainnet prefix {mainnet_prefix}; "
          f"no other prefix is left in the two test files",
          mainnet_prefix == 7 and new == (mainnet_prefix, decode(UPSTREAM_MAINNET)[1])
          and prefixes == sorted({mainnet_prefix, testnet_prefix}),
          f"{m[1][:12] + '...' if m else 'not found'}, prefix {new[0] if new else 'none'}; prefixes in the files: "
          f"{prefixes}")

    # 3. The wallet files: upstream's, decrypted, against the new ones
    notes, oks = [], []
    for name, key in (("wallet_9svHk1.keys", KEY_TEST), ("wallet_00fd416a.keys", KEY_BEEPBEEP)):
        (iv0, ct0), (iv1, ct1) = split(upstream(name)), split(open(f"{DATA}/{name}", "rb").read())
        old, new = chacha(20, ct0, key, iv0), chacha(20, ct1, key, iv1)
        oks.append(old.startswith(b'{"key_data":') and old.count(DECIMAL_OLD) == 1 and iv0 == iv1
                   and new == old.replace(DECIMAL_OLD, DECIMAL_NEW))
        notes.append(f"{name}: {'decimal point 12 -> 9' if oks[-1] else 'DIFFERS'}, {len(old):,} -> {len(new):,} bytes")
    check("tests/data: both keys files are upstream's with default_decimal_point 9 instead of 12, and nothing else "
          "changed: same IV and cipher (ChaCha20), same keys and settings", all(oks), "; ".join(notes))

    (iv0, ct0), (iv1, ct1) = split(upstream("wallet_9svHk1")), split(open(f"{DATA}/wallet_9svHk1", "rb").read())
    old, new = chacha(8, ct0, KEY_9SVHK1_CACHE, iv0), chacha(8, ct1, KEY_9SVHK1_CACHE, iv1)
    at = old.find(MONERO_GENESIS["testnet"])
    check("tests/data: wallet_9svHk1's cache (old format: a boost archive, ChaCha8, key from the wallet's secret keys) "
          "is upstream's with Ombre's testnet genesis in place of Monero's, in its one place, and nothing else changed",
          old.startswith(b"\x01\x16serialization::archive") and old.count(MONERO_GENESIS["testnet"]) == 1
          and iv0 == iv1 and new == old.replace(MONERO_GENESIS["testnet"], genesis["testnet"]),
          f"{len(new):,} bytes; byte {at}: {MONERO_GENESIS['testnet'].hex()[:8]}... -> "
          f"{new[at:at + 32].hex()[:8] if at >= 0 else 'not found'}...")

    magic = re.search(r'MAGIC_FIELD\("([^"]+)"\)', open(WALLET2_H).read())
    cache_key = keccak256(KEY_BEEPBEEP + bytes([int(config("HASH_KEY_WALLET_CACHE", "mainnet"), 16)]))
    (iv0, ct0), (iv1, ct1) = split(upstream("wallet_00fd416a")), split(open(f"{DATA}/wallet_00fd416a", "rb").read())
    old, new = chacha(20, ct0, cache_key, iv0), chacha(20, ct1, cache_key, iv1)
    upstream_magic = b"monero wallet cache"
    want = None
    if magic and old.startswith(upstream_magic) and old.count(MONERO_GENESIS["mainnet"]) == 1:
        want = (magic[1].encode() + old[len(upstream_magic):]).replace(MONERO_GENESIS["mainnet"], genesis["mainnet"])
    check(f"tests/data: wallet_00fd416a's cache (newer format, ChaCha20, key from the password) is upstream's with "
          f"wallet2.h's magic \"{magic[1] if magic else '?'}\" in place of \"monero wallet cache\" and Ombre's mainnet "
          f"genesis in place of Monero's, and nothing else changed", want is not None and iv0 == iv1 and new == want,
          f"{len(old):,} -> {len(new):,} bytes; {new[:len(magic[1]) if magic else 0]!r}; genesis "
          f"{genesis['mainnet'].hex()[:8]}... {'found' if genesis['mainnet'] in new else 'not found'}")

    # 4. The tests, with a copy of the files they read
    if built:
        os.makedirs(f"{TMP}/home")
        os.makedirs(f"{TMP}/data")
        for name in UPSTREAM_BLOB:
            shutil.copy(f"{DATA}/{name}", f"{TMP}/data/{name}")
        rc, n, failed = run("Serialization.portability_*")
        check("Serialization's 4 portability tests pass; before 3.7, portability_wallet, _unsigned_tx and _signed_tx "
              "failed", rc == 0 and n == 4 and not failed,
              f"exit {rc}, {n} passed" + (f", failed {failed}" if failed else ""))
        rc, n, failed = run("wallet_storage.*")
        total = len(re.findall(r"^TEST\(wallet_storage, ", open(WS).read(), re.M))
        check(f"wallet_storage's {total} tests pass; before 3.7, store_to_file2file and the two "
              "change_password_*_file tests failed", rc == 0 and n == total and total >= 6 and not failed,
              f"exit {rc}, {n} passed" + (f", failed {failed}" if failed else ""))
except Exception as e:
    check("test run completed", False, f"{type(e).__name__}: {e}")

passed = sum(results)
if passed != len(results):
    print(f"\n{len(results) - passed} of {len(results)} checks FAILED. Logs kept in {TMP}")
    sys.exit(1)
shutil.rmtree(TMP)
print(f"\nALL {passed} CHECKS PASSED")
