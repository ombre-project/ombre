#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.6 check, version 4 (uri.cpp and multisig.cpp say how many tests they have, because commit 3.19 adds three to
# uri.cpp's 31, and commit 3.21 one to multisig.cpp's 7; since version 2, when it stops unit_tests for running too long,
# it keeps what unit_tests printed on both of its streams).
# Standard library only; needs Python 3.15 or newer.
# Commit 3.6 fits two upstream unit tests to Ombre's testnet:
#   uri.cpp       the wallet reads only ombre: URIs, so every test URI says ombre: instead of monero:, and the test
#                 addresses carry upstream's keys (and payment id) with Ombre's testnet prefixes, 85 and 86 for the
#                 integrated address. bad_scheme also refuses monero: with a good Ombre address. Before 3.6, 14 of the
#                 31 tests of that time failed, and 13 refusals passed only because the scheme was wrong.
#   multisig.cpp  the five test wallets' addresses carry upstream's keys with Ombre's testnet prefix 85.
# The check decodes every test address with its own base58 and Keccak-256, checks its checksum and prefix, and
# compares the keys it carries with those in upstream's addresses. Then it runs the tests with the unit_tests
# program in build/tests, with its own home and data folders in a temporary folder.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.6-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.6-check.py build/release/bin)
# The argument is the folder of the release programs, as for every check; this check does not need them.
# --unit-tests PATH runs another unit_tests program.
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import argparse, os, re, shutil, subprocess, tempfile, time
from collections import Counter

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs (not used by this check)")
p.add_argument("--unit-tests", default="build/tests/tests/unit_tests/unit_tests")
args = p.parse_args()
UNIT = os.path.abspath(args.unit_tests)
URI, MULTISIG, CONFIG = "tests/unit_tests/uri.cpp", "tests/unit_tests/multisig.cpp", "src/cryptonote_config.h"
for path in (URI, MULTISIG, CONFIG):
    if not os.path.isfile(path):
        sys.exit(f"{path} not found: run this from the Ombre source folder")
# upstream's test addresses: Monero's testnet, prefix 53, and 54 for the integrated address
UPSTREAM_URI = ("9tTLtauaEKSj7xoVXytVH32R1pLZBk4VV4mZFGEh4wkXhDWqw1soPyf3fGixf1kni31VznEZkWNEza9d5TvjWwq5PaohYHC",
                "A4A1uPj4qaxj7xoVXytVH32R1pLZBk4VV4mZFGEh4wkXhDWqw1soPyf3fGixf1kni31VznEZkWNEza9d5TvjWwq5acaPMJfMbn3Re"
                "TsBpp")
UPSTREAM_MULTISIG = [
    ("9uvjbU54ZJb8j7Dcq1h3F1DnBRkxXdYUX4pbJ7mE3ghM8uF3fKzqRKRNAKYZXcNLqMg7MxjVVD2wKC2PALUwEveGSC3YSWD",
     "2dd6e34a234c3e8b5d29a371789e4601e96dee4ea6f7ef79224d1a2d91164c01"),
    ("9ywDBAyDbb6QKFiZxDJ4hHZqZEQXXCR5EaYNcndUpqPDeE7rEgs6neQdZnhcDrWbURYK8xUjhuG2mVjJdmknrZbcG7NnbaB",
     "fac47aecc948ce9d3531aa042abb18235b1df632087c55a361b632ffdd6ede0c"),
    ("9t6Hn946u3eah5cuncH1hB5hGzsTUoevtf4SY7MHN5NgJZh2SFWsyVt3vUhuHyRKyrCQvr71Lfc1AevG3BXE11PQFoXDtD8",
     "bbd3175ef9fd9f5eefdc43035f882f74ad14c4cf1799d8b6f9001bc197175d02"),
    ("9zmAWoNyNPbgnYSm3nJNpAKHm6fCcs3MR94gBWxp9MCDUiMUhyYFfyQETUDLPF7DP6ZsmNo6LRxwPP9VmhHNxKrER9oGigT",
     "f2efae45bef1917a7430cda8fcffc4ee010e3178761aa41d4628e23b1fe2d501"),
    ("9ue8NJMg3WzKxTtmjeXzWYF5KmU6dC7LHEt9wvYdPn2qMmoFUa8hJJHhSHvJ46UEwpDyy5jSboNMRaDBKwU54NT42YcNUp5",
     "a4cef54ed3fd61cd78a2ceb82ecf85a903ad2db9a86fb77ff56c35c56016280a")]
PAYMENT_ID = "f612cac0b6cb1cda"
ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
SIZES = [0, 2, 3, 5, 6, 7, 9, 10, 11]                 # base58 length of a block of 0..8 bytes
TMP = tempfile.mkdtemp(prefix="ombre-3.6-")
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
    prefix = shift = i = 0
    while True:
        prefix |= (body[i] & 0x7F) << shift
        shift += 7
        i += 1
        if body[i - 1] < 0x80:
            return prefix, body[i:]

def testnet(name):
    """A constant of the testnet namespace in cryptonote_config.h."""
    part = re.search(r"namespace testnet\s*\{(.*?)\n  \}", open(CONFIG).read(), re.S)
    m = re.search(rf"{name} = (\d+);", part[1]) if part else None
    return int(m[1]) if m else None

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
    uri, multisig = open(URI).read(), open(MULTISIG).read()
    standard, integrated = testnet("CRYPTONOTE_PUBLIC_ADDRESS_BASE58_PREFIX"), \
        testnet("CRYPTONOTE_PUBLIC_INTEGRATED_ADDRESS_BASE58_PREFIX")

    # 1. The program and the two test files
    newest = max(os.path.getmtime(URI), os.path.getmtime(MULTISIG))
    built = os.path.getmtime(UNIT) if os.path.isfile(UNIT) else 0
    check("unit_tests is built, after the last change to the two test files", built > newest,
          UNIT if built else f"{UNIT} not found")

    # 2. The addresses carry upstream's keys with Ombre's testnet prefixes
    up_std, up_int = decode(UPSTREAM_URI[0]), decode(UPSTREAM_URI[1])
    m_std = re.search(r'^#define TEST_ADDRESS "(\w+)"', uri, re.M)
    m_int = re.search(r'^#define TEST_INTEGRATED_ADDRESS "(\w+)"', uri, re.M)
    new_std = decode(m_std[1]) if m_std else None
    new_int = decode(m_int[1]) if m_int else None
    check(f"source: uri's test addresses carry upstream's keys with Ombre's testnet prefixes {standard} and "
          f"{integrated}; the integrated one keeps payment id {PAYMENT_ID}",
          (standard, integrated) == (85, 86) and up_std is not None and up_int is not None
          and (up_std[0], up_int[0]) == (53, 54) and new_std == (standard, up_std[1])
          and new_int == (integrated, up_int[1]) and up_int[1][64:].hex() == PAYMENT_ID,
          f"standard {new_std[0] if new_std else 'not an address'}, integrated "
          f"{new_int[0] if new_int else 'not an address'}; same keys: "
          f"{bool(new_std and up_std and new_std[1] == up_std[1])}")

    pairs = re.findall(r'\{\s*"(\w+)",\s*"([0-9a-f]{64})"\s*\}', multisig)
    wrong = []
    for n, ((address, spendkey), (old_address, old_spendkey)) in enumerate(zip(pairs, UPSTREAM_MULTISIG), 1):
        new, old = decode(address), decode(old_address)
        if not (new and old and old[0] == 53 and new == (standard, old[1]) and spendkey == old_spendkey):
            wrong.append(f"wallet {n}: {address[:10]}...")
    check(f"source: multisig's 5 test wallets keep their spend keys, and their addresses carry upstream's keys with "
          f"Ombre's testnet prefix {standard}",
          len(pairs) == len(UPSTREAM_MULTISIG) and not wrong, f"{len(pairs)} wallets" + (f"; {', '.join(wrong)}"
                                                                                         if wrong else ""))

    # every PARSE_URI call but the empty URI: its scheme, with a leading space or no colon kept
    schemes = Counter(f"{space}{word}{colon}" for space, word, colon in re.findall(r'PARSE_URI\("( ?)(\w+)(:?)', uri))
    want = Counter({"ombre:": 27, " ombre:": 1, "ombre": 1, "http:": 1, "monero:": 1})
    bad_scheme = re.search(r"^TEST\(uri, bad_scheme\)(.*?)^\}", uri, re.S | re.M)
    check("source: every test URI says ombre:, except one in bad_scheme that says monero: with the test address and "
          "must be refused; no Monero address is left",
          schemes == want and bad_scheme is not None and 'PARSE_URI("monero:" TEST_ADDRESS, false);' in bad_scheme[1]
          and not re.search(r'"(?:9|A)\w{94,105}"', uri + multisig),
          ", ".join(f"{n} '{s}'" for s, n in sorted(schemes.items())))

    # 3. The tests
    if built:
        os.makedirs(f"{TMP}/home")
        os.makedirs(f"{TMP}/data")
        rc, n, failed = run("uri.*")
        total = len(re.findall(r"^TEST\(uri, ", uri, re.M))
        check(f"uri: all {total} tests pass; before 3.6, 14 of the first 31 failed",
              rc == 0 and n == total and total >= 31 and not failed,
              f"exit {rc}, {n} passed" + (f", failed {failed}" if failed else ""))
        rc, n, failed = run("multisig.*")
        total = len(re.findall(r"^TEST\(multisig, ", multisig, re.M))
        check(f"multisig: all {total} tests pass; before 3.6, the 6 make_ tests failed",
              rc == 0 and n == total and total >= 7 and not failed,
              f"exit {rc}, {n} passed" + (f", failed {failed}" if failed else ""))
except Exception as e:
    check("test run completed", False, f"{type(e).__name__}: {e}")

passed = sum(results)
if passed != len(results):
    print(f"\n{len(results) - passed} of {len(results)} checks FAILED. Logs kept in {TMP}")
    sys.exit(1)
shutil.rmtree(TMP)
print(f"\nALL {passed} CHECKS PASSED")
