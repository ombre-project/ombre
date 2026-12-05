#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.5 check, version 2 (when it stops unit_tests for running too long, it keeps what unit_tests printed on both
# of its streams, where version 1 kept only standard output). Standard library only; needs Python 3.15 or newer.
# Commit 3.5 changes three upstream unit tests:
#   base58.cpp           get_account_address_as_str.works_correctly and get_account_address_from_str
#                        .handles_valid_address use the address of their 64 key bytes on Ombre's mainnet (prefix 7,
#                        an address starting with 2) instead of Monero's (prefix 18, starting with 4).
#   block_reward.cpp     block_reward_and_already_generated_coins.handles_first_values expects Ombre's rewards: what is
#                        left of the 10^18 atomic units, divided by 50,000,000.
#   output_selection.cpp select_outputs.gamma takes the median of 1,000,000 picks instead of 100,000. The expected
#                        median, about 1.332 days, was only 2.3 standard errors above the test's lower bound of 1.3
#                        days, so about one run in 100 failed, in Monero too.
# The check works out the address (its own Keccak-256 and base58), the rewards (from cryptonote_config.h) and the
# gamma test's expected median and standard error (from the gamma distribution, with its own incomplete gamma
# function) on its own and compares them with the tests. Then it runs the tests with the unit_tests program in
# build/tests, with its own home and data folders in a temporary folder.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.5-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.5-check.py build/release/bin)
# The argument is the folder of the release programs, as for every check; this check does not need them.
# --unit-tests PATH runs another unit_tests program.
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import argparse, math, os, re, shutil, subprocess, tempfile, time

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs (not used by this check)")
p.add_argument("--unit-tests", default="build/tests/tests/unit_tests/unit_tests")
args = p.parse_args()
UNIT = os.path.abspath(args.unit_tests)
FILES = {name: f"tests/unit_tests/{name}.cpp" for name in ("base58", "block_reward", "output_selection")}
CONFIG, WALLET = "src/cryptonote_config.h", "src/wallet/wallet2.cpp"
for path in (*FILES.values(), CONFIG, WALLET):
    if not os.path.isfile(path):
        sys.exit(f"{path} not found: run this from the Ombre source folder")
# upstream's address of the same key bytes, with Monero's prefix 18: the check's own Keccak and base58 must give it
MONERO_ADDRESS = ("4AzKEX4gXdJdNeM6dfiBFL7kqund3HYGvMBF3ttsNd9SfzgYB6L7ep1Yg1osYJzLdaKAYSLVh6e6jKnAuzj3bw1oG"
                  "y9kXCb")
GAMMA_RUNS = 5
TMP = tempfile.mkdtemp(prefix="ombre-3.5-")
results = []

def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))

def body(text, test):
    """The source of one test: from its TEST( or TEST_F( line to the next such line or the end of the file."""
    m = re.search(rf"^\s*TEST(?:_F)?\({re.escape(test)}\)(.*?)(?=^\s*TEST(?:_F)?\(|\Z)", text, re.S | re.M)
    return m[1] if m else ""

def define(text, name):
    """The value of a #define holding a number, a cast number or a parenthesised fraction such as (1/1.61)."""
    m = re.search(rf"^#define {name}\s+\(?(?:\(uint64_t\))?\(?([0-9.]+)(?:\s*/\s*([0-9.]+))?\)?", text, re.M)
    if not m:
        return None
    number = lambda s: int(s) if s.isdigit() else float(s)
    return number(m[1]) / number(m[2]) if m[2] else number(m[1])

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

def address(prefix, keys):
    """A CryptoNote address: varint prefix, the keys and 4 bytes of their Keccak-256, in base58 blocks of 8 bytes."""
    alphabet, sizes = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz", [0, 2, 3, 5, 6, 7, 9, 10, 11]
    head = bytearray()
    while prefix >= 0x80:
        head.append((prefix & 0x7F) | 0x80)
        prefix >>= 7
    blob = bytes(head) + bytes([prefix]) + keys
    blob += keccak256(blob)[:4]
    out = ""
    for off in range(0, len(blob), 8):
        block = blob[off:off + 8]
        n, chars = int.from_bytes(block, "big"), ""
        for _ in range(sizes[len(block)]):
            n, rest = divmod(n, 58)
            chars = alphabet[rest] + chars
        out += chars
    return out

def gamma_p(a, x):
    """The regularized lower incomplete gamma function P(a, x): a series below a + 1, a continued fraction above."""
    if x <= 0:
        return 0.0
    front = math.exp(-x + a * math.log(x) - math.lgamma(a))
    if x < a + 1:
        term = total = 1 / a
        n = a
        while abs(term) > abs(total) * 1e-15:
            n += 1
            term *= x / n
            total += term
        return total * front
    b, c, d = x + 1 - a, 1e300, 1 / (x + 1 - a)
    h = d
    for i in range(1, 10000):
        an = -i * (i - a)
        b += 2
        d = 1 / (an * d + b or 1e-300)
        c = b + an / c or 1e-300
        h *= d * c
        if abs(d * c - 1) < 1e-15:
            break
    return 1 - front * h

def gamma_median(shape, scale, target, n_blocks, picks):
    """select_outputs.gamma's expected median age in seconds, and its standard error for `picks` picks. The picker
    draws ln(age) from Gamma(shape, scale); ages beyond the chain, exp(g) >= (n - 9) * target + 10 * target, are
    drawn again; ages are rounded down to whole blocks."""
    top = (n_blocks - 9) * target + 10 * target
    kept = gamma_p(shape, math.log(top) / scale)
    lo, hi = 0.0, math.log(top)                            # ln of the median: P = kept / 2
    for _ in range(100):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if gamma_p(shape, mid / scale) < kept / 2 else (lo, mid)
    y = (lo + hi) / 2
    pdf = math.exp((shape - 1) * math.log(y) - y / scale - math.lgamma(shape) - shape * math.log(scale))
    density = pdf / math.exp(y) / kept                     # of the kept ages, per second, at the median
    return math.exp(y) - target / 2, 1 / (2 * density * math.sqrt(picks))

def run(flt, repeat=1, env=None):
    """Runs unit_tests with a filter, with its own home and data folders; returns (exit code, tests passed, tests
    failed, seconds, output); exit code None when it was still running after 120 s and was stopped."""
    t0 = time.monotonic()
    cmd = [UNIT, "--data-dir", f"{TMP}/data", "--gtest_color=no", f"--gtest_filter={flt}"]
    if repeat > 1:
        cmd.append(f"--gtest_repeat={repeat}")
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=120,
                           env={**os.environ, "LANG": "en", "HOME": f"{TMP}/home", **(env or {})})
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
    return rc, passed, failed, time.monotonic() - t0, out

try:
    src = {name: open(path).read() for name, path in FILES.items()}
    config, wallet = open(CONFIG).read(), open(WALLET).read()

    # 1. The program and the three test files
    newest = max(os.path.getmtime(path) for path in FILES.values())
    built = os.path.getmtime(UNIT) if os.path.isfile(UNIT) else 0
    check("unit_tests is built, after the last change to the three test files", built > newest,
          UNIT if built else f"{UNIT} not found")

    # 2. What the tests expect, worked out on its own
    prefix = int(re.search(r"CRYPTONOTE_PUBLIC_ADDRESS_BASE58_PREFIX = (\d+);", config)[1])     # mainnet's first
    m = re.search(r"test_serialized_keys = MAKE_STR\((.*?)\);", src["base58"], re.S)
    keys = bytes(int(h, 16) for h in re.findall(r"\\x([0-9a-f]{2})", m[1])) if m else b""
    in_test = re.search(r'test_keys_addr_str = "(\w+)";', src["base58"])
    ombre = address(prefix, keys)
    check("source: the base58 tests' address is the mainnet address of their 64 key bytes with Ombre's prefix "
          f"{prefix}; the same code gives upstream's address with Monero's prefix 18",
          len(keys) == 64 and prefix == 7 and in_test is not None and in_test[1] == ombre
          and address(18, keys) == MONERO_ADDRESS,
          f"{ombre[:12]}...{ombre[-6:]}; prefix 18 gives upstream's: {address(18, keys) == MONERO_ADDRESS}")

    supply, divisor = define(config, "MONEY_SUPPLY"), define(config, "OMBRE_EMISSION_DIVISOR")
    first = body(src["block_reward"], "block_reward_and_already_generated_coins, handles_first_values")
    cases = re.findall(r"TEST_ALREADY_GENERATED_COINS\((m_block_reward|0|UINT64_C\(\d+\)), UINT64_C\((\d+)\)\);", first)
    wrong, previous = [], None
    for generated, want in cases:
        a = previous if generated == "m_block_reward" else int(re.fullmatch(r"(?:UINT64_C\()?(\d+)\)?", generated)[1])
        reward = (supply - a) // divisor if a < supply else 0
        if reward != int(want):
            wrong.append(f"after {a:,}: the test expects {int(want):,}, Ombre's rule gives {reward:,}")
        previous = int(want)
    check("source: handles_first_values expects (10^18 - generated) / 50,000,000 atomic units: 20 ombre, then "
          "19.9999996 ombre, then 13.333333333 ombre after a third of the supply",
          supply == 10**18 and divisor == 50_000_000 and len(cases) == 3 and not wrong
          and [int(w) for g, w in cases] == [20_000_000_000, 19_999_999_600, 13_333_333_333],
          f"{len(cases)} cases" + (f"; {'; '.join(wrong)}" if wrong else ""))

    gamma = body(src["output_selection"], "select_outputs, gamma")
    picks = re.search(r"std::vector<double> ages\((\d+)\);", gamma)
    shape, scale = define(wallet, "GAMMA_SHAPE"), define(wallet, "GAMMA_SCALE")
    target = define(config, "DIFFICULTY_TARGET_V2")
    n_blocks = 300000 * 120 // target if target else 0
    median = se = se_before = 1.0
    if picks and shape and scale and target:
        median, se = gamma_median(shape, scale, target, n_blocks, int(picks[1]))
        median, se_before = gamma_median(shape, scale, target, n_blocks, 100_000)
    sigmas, sigmas_before = (median - 1.3 * 86400) / se, (median - 1.3 * 86400) / se_before
    check("source: select_outputs.gamma takes 1,000,000 picks; its expected median, 1.332 days, is then at least 6 "
          "standard errors above the lower bound of 1.3 days (2.3 with upstream's 100,000)",
          picks is not None and int(picks[1]) == 1_000_000 and sigmas >= 6 and 1.33 < median / 86400 < 1.335
          and "ASSERT_GE(median, 1.3 * 86400);" in gamma and "ASSERT_LE(median, 1.4 * 86400);" in gamma,
          f"{int(picks[1]) if picks else 0:,} picks; expected median {median / 86400:.4f} days, standard error "
          f"{se:.0f} s; 1.3 days is {sigmas:.2f} of them below it ({sigmas_before:.2f} with 100,000 picks)")

    # 3. The tests
    if built:
        os.makedirs(f"{TMP}/home")
        os.makedirs(f"{TMP}/data")
        three = ("get_account_address_as_str.works_correctly:get_account_address_from_str.handles_valid_address:"
                 "block_reward_and_already_generated_coins.handles_first_values")
        rc, n, failed, dt, out = run(three)
        check("the address tests and handles_first_values pass; before 3.5 all three failed",
              rc == 0 and n == 3 and not failed, f"exit {rc}, {n} passed" + (f", failed {failed}" if failed else ""))
        rc, n, failed, dt, out = run("select_outputs.gamma", repeat=GAMMA_RUNS, env={"OMBRE_LOGS": "*:DEBUG"})
        medians = [float(x) for x in re.findall(r"median age: ([0-9.]+) days", out)]
        check(f"select_outputs.gamma passes {GAMMA_RUNS} times in a row; each median is within 6 standard errors of "
              "the expected 1.332 days", rc == 0 and n == GAMMA_RUNS and not failed and len(medians) == GAMMA_RUNS
              and all(abs(x * 86400 - median) < 6 * se for x in medians),
              f"exit {rc}, {n} of {GAMMA_RUNS} passed in {dt:.1f} s; medians "
              + ", ".join(f"{x:.4f}" for x in medians) + " days")
except Exception as e:
    check("test run completed", False, f"{type(e).__name__}: {e}")

passed = sum(results)
if passed != len(results):
    print(f"\n{len(results) - passed} of {len(results)} checks FAILED. Logs kept in {TMP}")
    sys.exit(1)
shutil.rmtree(TMP)
print(f"\nALL {passed} CHECKS PASSED")
