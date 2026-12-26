#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.8 check, version 3 (since commit 3.21, chaingen.h also has one later change of Monero's, which this check
# expects there; version 2 keeps what a stopped core test printed on both of its streams). Standard library only;
# needs Python 3.15 or newer.
# Commit 3.8 fits two amounts of the core tests to Ombre:
#   chaingen.h      TESTS_DEFAULT_FEE, the fee of every test transaction, is 2 * 10^7 atomic units instead of
#                   2 * 10^10. Upstream's 2 * 10^10 is 0.02 XMR at 12 decimals; at Ombre's 9 decimals it is 20 OMB,
#                   a whole block reward, so the test miners ran out of money. 2 * 10^7 is 0.02 OMB: upstream's
#                   value divided by 1000, like COIN and the fee and dust constants of cryptonote_config.h.
#   double_spend.h  FIRST_BLOCK_REWARD, the reward of the miner's first block, which these tests spend, is Ombre's
#                   MONEY_SUPPLY / OMBRE_EMISSION_DIVISOR (20 OMB) instead of Monero's 17592186044415, (2^64 - 1) >> 20.
# Before 3.8, 36 core tests stopped at "couldn't fill transaction sources"; this check runs 8 of them.
# The check reads upstream's files from git by their blob ids and compares them with the new ones line by line, and
# reads the constants from cryptonote_config.h. Then it runs the tests with the core_tests program in build/tests,
# each in its own process, with its own home folder in a temporary folder.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.8-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.8-check.py build/release/bin)
# The argument is the folder of the release programs, as for every check; this check does not need them.
# --core-tests PATH runs another core_tests program.
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import argparse, os, re, shutil, subprocess, tempfile, time

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs (not used by this check)")
p.add_argument("--core-tests", default="build/tests/tests/core_tests/core_tests")
args = p.parse_args()
CORE = os.path.abspath(args.core_tests)
CHAINGEN, DOUBLE_SPEND = "tests/core_tests/chaingen.h", "tests/core_tests/double_spend.h"
CONFIG = "src/cryptonote_config.h"
for path in (CHAINGEN, DOUBLE_SPEND, CONFIG):
    if not os.path.isfile(path):
        sys.exit(f"{path} not found: run this from the Ombre source folder")
# upstream's files, as git stores them: their blob ids (Monero v0.18.5.4)
UPSTREAM_BLOB = {CHAINGEN: "35b3521350026f292794be477f03cd40b94f2ec2",
                 DOUBLE_SPEND: "6dccd6a0c9d665e2ac4c3ac39238660ad23827b1",
                 CONFIG: "82891b9de052b8984a829e7dbd0baeb1ab117392"}
# Monero's later change to chaingen.h, from its pull request #11318: the core tests ask no DNS server
LATER = ("  if (!c.init(vm, test_options_))\n", "  if (!c.init(vm, test_options_, nullptr, false))\n")
# money constants of cryptonote_config.h that Ombre divided by 1000: COIN, and the fee and dust constants
MONEY = ("COIN", "FEE_PER_KB_OLD", "FEE_PER_KB", "FEE_PER_BYTE", "DYNAMIC_FEE_PER_KB_BASE_FEE",
         "DYNAMIC_FEE_PER_KB_BASE_BLOCK_REWARD", "DEFAULT_DUST_THRESHOLD", "BASE_REWARD_CLAMP_THRESHOLD")
FEE_LINE = "#define TESTS_DEFAULT_FEE ((uint64_t)20000000) // 2 * pow(10, 7)"
REWARD_LINES = ["// the reward of the miner's first block: Ombre's (MONEY_SUPPLY - 0) / OMBRE_EMISSION_DIVISOR, 20 OMB",
                "const uint64_t FIRST_BLOCK_REWARD = MONEY_SUPPLY / OMBRE_EMISSION_DIVISOR;"]
# core tests that stopped at "couldn't fill transaction sources" before 3.8: some from each file, the fast ones
FEE_TESTS = ("gen_chain_switch_1", "gen_ring_signature_2", "gen_tx_big_version", "txpool_spend_key_public",
             "txpool_double_spend_local")
REWARD_TESTS = ("gen_double_spend_in_tx<false>", "gen_double_spend_in_different_chains",
                "gen_double_spend_in_alt_chain_in_different_blocks<true>")
TMP = tempfile.mkdtemp(prefix="ombre-3.8-")
results = []

def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))

def upstream(path):
    """Upstream's file, from git by its blob id."""
    r = subprocess.run(["git", "cat-file", "blob", UPSTREAM_BLOB[path]], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"upstream's {path} (blob {UPSTREAM_BLOB[path]}) is not in this repository")
    return r.stdout

def constant(text, name):
    """The value of a money constant: '#define NAME ((uint64_t)N)' or 'uint64_t const NAME = ((uint64_t)N);'."""
    found = re.findall(rf"(?:#define\s+{name}\s+|\b{name}\s*=\s*)\(\(uint64_t\)(\d+)\)", text)
    if len(found) != 1:
        raise ValueError(f"{name}: {len(found)} definitions found")
    return int(found[0])

def fee_of(line):
    """The fee that a line '#define TESTS_DEFAULT_FEE ((uint64_t)N) ...' sets, or 0 for any other line."""
    m = re.fullmatch(r"#define TESTS_DEFAULT_FEE \(\(uint64_t\)(\d+)\).*", line)
    return int(m[1]) if m else 0

def changed(old, new):
    """The lines that differ: those only in upstream's file, and those only in the new one (both in order)."""
    import difflib
    gone, added = [], []
    for line in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0):
        if line.startswith(("---", "+++", "@@")):
            continue
        (gone if line.startswith("-") else added).append(line[1:])
    return gone, added

def run(name):
    """Runs one core test in its own process; returns (exit code, whether it printed its success line). Exit code
    None when it was still running after 300 s and was stopped."""
    cmd = [CORE, "--generate_and_play_test_data", f"--filter={name}"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=300,
                           env={**os.environ, "LANG": "en", "HOME": f"{TMP}/home"}, cwd=TMP)
        out, rc = r.stdout + r.stderr, r.returncode
    except subprocess.TimeoutExpired as e:          # subprocess.run has stopped the program
        # what it printed on both of its streams; bytes here, whatever text=True asked for
        out = "".join(part.decode(errors="replace") if isinstance(part, bytes) else part
                      for part in (e.stdout, e.stderr) if part)
        rc = None
    with open(f"{TMP}/run.log", "a") as log:
        log.write(f"=== {' '.join(cmd)}\n{out}\n")
    return rc, f"#TEST# Succeeded {name}" in out

def run_all(names):
    passed, failed, start = [], [], time.monotonic()
    for name in names:
        rc, ok = run(name)
        (passed if rc == 0 and ok else failed).append(name if rc == 0 or rc is None else f"{name} (exit {rc})")
    return passed, failed, time.monotonic() - start

try:
    config, config_upstream = open(CONFIG).read(), upstream(CONFIG)
    ombre = {n: constant(config, n) for n in MONEY}
    monero = {n: constant(config_upstream, n) for n in MONEY}

    # 1. The program and the two test files
    newest = max(os.path.getmtime(CHAINGEN), os.path.getmtime(DOUBLE_SPEND))
    built = os.path.getmtime(CORE) if os.path.isfile(CORE) else 0
    check("core_tests is built, after the last change to chaingen.h and double_spend.h", built > newest,
          CORE if built else f"{CORE} not found")

    # 2. chaingen.h: the fee
    gone, added = changed(upstream(CHAINGEN).replace(*LATER), open(CHAINGEN).read())
    fee_old = fee_of(gone[0]) if len(gone) == 1 else 0
    fee_new = fee_of(added[0]) if len(added) == 1 else 0
    scaled = all(monero[n] == 1000 * ombre[n] for n in MONEY)
    check("source: chaingen.h is upstream's with Monero's later change and one line changed: TESTS_DEFAULT_FEE is "
          "upstream's fee divided by 1000, as COIN and the fee and dust constants of cryptonote_config.h are: 0.02 "
          "OMB, as it was 0.02 XMR",
          len(gone) == 1 and added == [FEE_LINE] and fee_old == 1000 * fee_new and scaled
          and fee_new * 50 == ombre["COIN"],
          f"{fee_old:,} -> {fee_new:,} atomic units; COIN {monero['COIN']:,} -> {ombre['COIN']:,}; "
          f"{sum(monero[n] == 1000 * ombre[n] for n in MONEY)} of {len(MONEY)} constants divided by 1000")

    # 3. double_spend.h: the first block's reward
    gone, added = changed(upstream(DOUBLE_SPEND), open(DOUBLE_SPEND).read())
    supply, divisor = constant(config, "MONEY_SUPPLY"), constant(config, "OMBRE_EMISSION_DIVISOR")
    monero_first = (2**64 - 1) >> 20                    # Monero: (MONEY_SUPPLY - 0) >> EMISSION_SPEED_FACTOR_PER_MINUTE
    check("source: double_spend.h is upstream's with FIRST_BLOCK_REWARD, Monero's first block reward "
          "(2^64 - 1) >> 20, replaced by Ombre's MONEY_SUPPLY / OMBRE_EMISSION_DIVISOR from cryptonote_config.h: "
          "20 OMB", gone == [f"const uint64_t FIRST_BLOCK_REWARD = {monero_first};"] and added == REWARD_LINES
          and supply // divisor == 20 * ombre["COIN"],
          f"{monero_first:,} -> {supply:,} / {divisor:,} = {supply // divisor:,} atomic units")

    # 4. The tests
    if built:
        os.makedirs(f"{TMP}/home")
        passed, failed, seconds = run_all(FEE_TESTS)
        check(f"{len(FEE_TESTS)} core tests that the fee stopped pass: {', '.join(FEE_TESTS)}",
              len(passed) == len(FEE_TESTS),
              f"{len(passed)} passed in {seconds:.1f} s" + (f"; failed {failed}" if failed else ""))
        passed, failed, seconds = run_all(REWARD_TESTS)
        check(f"{len(REWARD_TESTS)} double-spend tests, which spend the first block's reward, pass: "
              f"{', '.join(REWARD_TESTS)}", len(passed) == len(REWARD_TESTS),
              f"{len(passed)} passed in {seconds:.1f} s" + (f"; failed {failed}" if failed else ""))
except Exception as e:
    check("test run completed", False, f"{type(e).__name__}: {e}")

passed = sum(results)
if passed != len(results):
    print(f"\n{len(results) - passed} of {len(results)} checks FAILED. Logs kept in {TMP}")
    sys.exit(1)
shutil.rmtree(TMP)
print(f"\nALL {passed} CHECKS PASSED")
