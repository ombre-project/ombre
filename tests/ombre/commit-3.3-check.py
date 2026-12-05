#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.3 check, version 2 (when it stops unit_tests for running too long, it keeps what unit_tests printed on both
# of its streams, where version 1 kept only standard output). Standard library only; needs Python 3.15 or newer.
# Ombre amounts have 9 decimal places: 1 ombre is 10^9 atomic units. Three upstream tests were written for Monero's
# 12, so 20 of their tests failed. Commit 3.3 writes them for 9:
#   parse_amount.*       the 62 tests in tests/unit_tests/parse_amount.cpp: the smallest unit, 0.000000001; whole
#                        amounts; 18446744073.7 with 1 to 16 decimals; the largest amount, 18446744073.709551615
#                        (2^64 - 1 atomic units); 10 decimals, refused; 2^64 atomic units or more, refused.
#   validate_parse_amount_case.validate_parse_amount
#                        in tests/unit_tests/test_tx_utils.cpp: 0.0001, 100.0001 and 100 in 9-decimal atomic units.
#   fee_2021_scaling.rounding
#                        in tests/unit_tests/scaling_2021.cpp: amounts rounded up and printed with 9 decimals; the
#                        largest amount, 18446744073.709551615, overflows when rounded up.
# The check works out every amount in the three tests on its own, as a decimal number with 9 decimal places, and
# compares it with what the test expects. Then it runs the tests with the unit_tests program in build/tests, with
# its own home folder and data folder in a temporary folder.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.3-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.3-check.py build/release/bin)
# The argument is the folder of the release programs, as for every check; this check does not need them.
# --unit-tests PATH runs another unit_tests program.
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import argparse, os, re, shutil, subprocess, tempfile, time

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs (not used by this check)")
p.add_argument("--unit-tests", default="build/tests/tests/unit_tests/unit_tests")
args = p.parse_args()
UNIT = os.path.abspath(args.unit_tests)
PARSE = "tests/unit_tests/parse_amount.cpp"
TX_UTILS = "tests/unit_tests/test_tx_utils.cpp"
SCALING = "tests/unit_tests/scaling_2021.cpp"
CONFIG = "src/cryptonote_config.h"
FORMAT = "src/cryptonote_basic/cryptonote_format_utils.cpp"
for path in (PARSE, TX_UTILS, SCALING, CONFIG, FORMAT):
    if not os.path.isfile(path):
        sys.exit(f"{path} not found: run this from the Ombre source folder")
DECIMALS = 9
LARGEST = "18446744073.709551615"           # 2^64 - 1 atomic units
TMP = tempfile.mkdtemp(prefix="ombre-3.3-")
results = []

def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))

def amount(text):
    """The atomic units of an amount written as the wallet takes it: a decimal number with at most 9 decimal places,
    spaces around it allowed, below 2^64 atomic units. None when the text is not such an amount."""
    text = text.strip(" \t\n\v\f\r")
    m = re.fullmatch(r"([0-9]*)(?:\.([0-9]*))?", text)
    if m is None or not re.search(r"[0-9]", text):
        return None
    whole, fraction = m[1], (m[2] or "").rstrip("0")
    if len(fraction) > DECIMALS:
        return None
    units = int(whole or "0") * 10**DECIMALS + int(fraction.ljust(DECIMALS, "0"))
    return units if units < 2**64 else None

def rounded_up(text, digits):
    """What round_money_up(text, digits) should give: the amount rounded up to `digits` significant digits of its
    atomic units, printed with 9 decimals. None when it should throw: not an amount, 0 digits, or 2^64 or more."""
    units = amount(text)
    if units is None or digits == 0:
        return None
    step = 10 ** max(len(str(units)) - digits, 0)
    units = -(-units // step) * step
    return None if units >= 2**64 else f"{units // 10**DECIMALS}.{units % 10**DECIMALS:0{DECIMALS}d}"

def macro_tests(text):
    """The tests of parse_amount.cpp as (gtest name, the text the test parses, expected atomic units or None for
    refused, source line). The macros turn _ into . and drop ~, as do_pos_test and do_neg_test do."""
    tests = []
    for line in text.splitlines():
        if m := re.fullmatch(r"TEST_pos\((\d+),\s*(\S+)\);", line.strip()):
            tests.append((f"handles_pos_{m[2]}", m[2], int(m[1]), line.strip()))
        elif m := re.fullmatch(r"TEST_neg\((\S+)\);", line.strip()):
            tests.append((f"handles_neg_{m[1]}", m[1], None, line.strip()))
        elif m := re.fullmatch(r"TEST_neg_n\((\S+),\s*(\w+)\);", line.strip()):
            tests.append((f"handles_neg_{m[2]}", m[1], None, line.strip()))
    return [(name, token.replace("_", ".").replace("~", ""), want, line) for name, token, want, line in tests]

def body(text, test):
    """The source of one test: from its TEST( line to the next TEST( line or the end of the file."""
    m = re.search(rf"^TEST\({re.escape(test)}\)(.*?)(?=^TEST\(|\Z)", text, re.S | re.M)
    return m[1] if m else ""

def unit_tests(*options):
    """Runs unit_tests with its own home and data folders; returns (exit code, output, seconds); exit code None
    when it was still running after 120 s and was stopped."""
    t0 = time.monotonic()
    cmd = [UNIT, "--data-dir", f"{TMP}/data", "--gtest_color=no", *options]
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
    return rc, out, time.monotonic() - t0

def run(flt):
    """Runs the tests a filter selects; returns (exit code, tests passed, tests failed, seconds)."""
    rc, out, dt = unit_tests(f"--gtest_filter={flt}")
    passed = len(re.findall(r"^\[       OK \] ", out, re.M))
    failed = sorted(set(re.findall(r"^\[  FAILED  \] (\S+?)(?:,| \()", out, re.M)))
    return rc, passed, failed, dt

try:
    # 1. The program and the three test files
    newest = max(os.path.getmtime(path) for path in (PARSE, TX_UTILS, SCALING))
    built = os.path.getmtime(UNIT) if os.path.isfile(UNIT) else 0
    check("unit_tests is built, after the last change to the three test files", built > newest,
          UNIT if built else f"{UNIT} not found")

    config, fmt = open(CONFIG).read(), open(FORMAT).read()
    check("source: Ombre amounts have 9 decimal places (CRYPTONOTE_DISPLAY_DECIMAL_POINT 9, COIN 10^9), and "
          "parse_amount and print_money use them",
          re.search(r"^#define CRYPTONOTE_DISPLAY_DECIMAL_POINT\s+9\s*$", config, re.M) is not None
          and re.search(r"^#define COIN\s+\(\(uint64_t\)1000000000\)", config, re.M) is not None
          and "default_decimal_point(CRYPTONOTE_DISPLAY_DECIMAL_POINT)" in fmt)

    # 2. What the tests expect, worked out on its own
    src = open(PARSE).read()
    tests = macro_tests(src)
    accepted = [t for t in tests if t[2] is not None]
    wrong = [f"{line.rstrip(';')}: 9 decimals " + ("refuse it" if amount(text) is None else f"give {amount(text)}")
             for name, text, want, line in tests if amount(text) != want]
    macros = len(re.findall(r"^TEST_(?:pos|neg|neg_n)\(", src, re.M))
    check("source: all 62 parse_amount tests agree with 9 decimal places: 43 amounts with the expected atomic "
          "units, 19 refused",
          len(tests) == macros == 62 and len(accepted) == 43 and not wrong,
          f"{len(tests)} tests read of {macros}, {len(accepted)} accepted" + (f"; {'; '.join(wrong[:4])}"
                                                                              if wrong else ""))

    edges = {("0.000000001", 1): "0.000000001 is 1 atomic unit",
             ("0.0000000001", None): "0.0000000001 is refused",
             (LARGEST, 2**64 - 1): f"{LARGEST} is 2^64 - 1 atomic units",
             ("18446744073.709551616", None): "18446744073.709551616 is refused"}
    have = {(text, want) for name, text, want, line in tests}
    missing = [what for edge, what in edges.items() if edge not in have]
    check("source: parse_amount tests the edges: 1 atomic unit, 10 decimals refused, 2^64 - 1 atomic units, "
          "2^64 refused", not missing, "missing: " + ", ".join(missing) if missing else "")

    tx = body(open(TX_UTILS).read(), "validate_parse_amount_case, validate_parse_amount")
    cases = re.findall(r'parse_amount\(res, "([^"]*)"\);\s*ASSERT_(TRUE|FALSE)\(r\);(?:\s*ASSERT_EQ\(res, (\d+)\);)?',
                       tx)
    wrong = [f'"{text}": the test expects {want if ok == "TRUE" else "refused"}, 9 decimals give '
             + ("refused" if amount(text) is None else str(amount(text))) for text, ok, want in cases
             if amount(text) != (int(want) if ok == "TRUE" and want else None) or (ok == "TRUE" and not want)]
    check("source: validate_parse_amount's 11 cases agree with 9 decimal places: 0.0001 is 100000 atomic units, "
          "100.0001 is 100000100000",
          len(cases) == tx.count("parse_amount(res,") == 11 and not wrong
          and ("0.0001", "TRUE", "100000") in cases and ("100.0001", "TRUE", "100000100000") in cases,
          f"{len(cases)} cases read of {tx.count('parse_amount(res,')}" + (f"; {'; '.join(wrong)}" if wrong else ""))

    rounding = body(open(SCALING).read(), "fee_2021_scaling, rounding")
    cases = re.findall(r'ASSERT_(EQ|THROW)\(cryptonote::round_money_up\("([^"]*)", (\d+)\), '
                       r'(?:"([^"]*)"|std::runtime_error)\);', rounding)
    wrong = [f'round_money_up("{text}", {digits}): the test expects {want or "a throw"}, 9 decimals give '
             f'{rounded_up(text, int(digits)) or "a throw"}' for kind, text, digits, want in cases
             if rounded_up(text, int(digits)) != (want if kind == "EQ" else None)]
    edges = [("THROW", LARGEST, digits, "") for digits in ("1", "2", "12", "19")] + [("EQ", LARGEST, "20", LARGEST)]
    missing = [f'round_money_up("{LARGEST}", {digits})' for kind, text, digits, want in edges if
               (kind, text, digits, want) not in cases]
    check(f"source: fee_2021_scaling.rounding's 44 cases agree with 9 decimal places; {LARGEST}, 2^64 - 1 atomic "
          "units, overflows when rounded up to 1, 2, 12 or 19 digits",
          len(cases) == rounding.count("round_money_up(") == 44 and not wrong and not missing,
          f"{len(cases)} cases read of {rounding.count('round_money_up(')}" + (f"; {'; '.join(wrong[:4])}"
                                                                               if wrong else "")
          + (f"; missing: {', '.join(missing)}" if missing else ""))

    # 3. The tests
    if built:
        os.makedirs(f"{TMP}/home")
        os.makedirs(f"{TMP}/data")
        rc, out, dt = unit_tests("--gtest_list_tests", "--gtest_filter=parse_amount.*")
        listed = re.findall(r"^  (\S+)$", out, re.M)
        rc, n, failed, dt = run("parse_amount.*")
        check("parse_amount: unit_tests has the 62 tests of the source, and all pass; before 3.3, 18 failed",
              sorted(listed) == sorted(t[0] for t in tests) and rc == 0 and n == len(tests) and not failed,
              f"{len(listed)} listed, the source's: {sorted(listed) == sorted(t[0] for t in tests)}; exit {rc}, "
              f"{n} passed" + (f", failed {failed[:4]}" if failed else ""))
        for test in ("validate_parse_amount_case.validate_parse_amount", "fee_2021_scaling.rounding"):
            rc, n, failed, dt = run(test)
            check(f"{test} passes; before 3.3, it failed", rc == 0 and n == 1 and not failed,
                  f"exit {rc}, {n} passed, failed {failed}")
except Exception as e:
    check("test run completed", False, f"{type(e).__name__}: {e}")

passed = sum(results)
if passed != len(results):
    print(f"\n{len(results) - passed} of {len(results)} checks FAILED. Logs kept in {TMP}")
    sys.exit(1)
shutil.rmtree(TMP)
print(f"\nALL {passed} CHECKS PASSED")
