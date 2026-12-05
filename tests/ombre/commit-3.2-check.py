#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.2 check, version 2 (when it stops unit_tests for running too long, it keeps what unit_tests printed on both
# of its streams, where version 1 kept only standard output). Standard library only; needs Python 3.15 or newer.
# Commit 3.2 changes four upstream unit tests so that they test Ombre and no longer hang:
#   AddressFromTXT     reads Ombre's oa1:omb records and refuses Monero's oa1:xmr. AddressFromURL.Success, which
#                      looked up Monero's donation address, is gone, so unit_tests compiles without an edit.
#   cryptonote_protocol_handler.race_condition
#                      its two daemons run as regtest and its blocks pay view-tagged outputs, so Ombre's mainnet
#                      launch rules no longer refuse its blocks and leave it waiting forever.
#   select_outputs.gamma
#                      simulates the same 416 days of chain as upstream, in Ombre's 60-second blocks.
#   logging.deadlock   each thread waits with its own lock, so the test no longer loses a wake-up and hangs.
# The check reads the four test files and runs the five tests with the unit_tests program in build/tests, in a
# temporary folder: its own home folder and a copy of tests/data.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.2-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.2-check.py build/release/bin)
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
FILES = {name: f"tests/unit_tests/{name}.cpp" for name in ("address_from_url", "node_server", "output_selection",
                                                          "logging")}
for path in FILES.values():
    if not os.path.isfile(path):
        sys.exit(f"{path} not found: run this from the Ombre source folder")
# The mainnet address whose spend and view secret keys are 1 and 2: it belongs to nobody, everyone knows its keys
TEST_ADDRESS = "2EG1Nnk5sS5J8QgRfFWTzmJ8QgRfFWTzmJ8QgRfFWTzmJCAof7pyUai3Q68xyoie3ASK9sBTXNue95yhG7PE7RLs4szKX9z"
DEADLOCK_RUNS = 20000        # 6 s on 2 cores; the old test hung within 6,000 runs there
TMP = tempfile.mkdtemp(prefix="ombre-3.2-")
src = {name: open(path).read() for name, path in FILES.items()}
results = []

def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))

def body(text, test):
    """The source of one test: from its TEST( line to the next TEST( line or the end of the file."""
    m = re.search(rf"^TEST\({re.escape(test)}\)(.*?)(?=^TEST\(|\Z)", text, re.S | re.M)
    return m[1] if m else ""

def run(flt, repeat=1, limit=120):
    """Runs unit_tests with a filter; returns (exit code, tests passed, tests failed, seconds); exit code None
    when it was still running after `limit` seconds and was stopped."""
    t0 = time.monotonic()
    cmd = [UNIT, "--data-dir", f"{TMP}/data", "--gtest_color=no", f"--gtest_filter={flt}"]
    if repeat > 1:
        cmd.append(f"--gtest_repeat={repeat}")
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=limit,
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
    return rc, passed, failed, time.monotonic() - t0

try:
    # 1. The program and the four test files
    newest = max(os.path.getmtime(path) for path in FILES.values())
    built = os.path.getmtime(UNIT) if os.path.isfile(UNIT) else 0
    check("unit_tests is built, after the last change to the four test files", built > newest,
          UNIT if built else f"{UNIT} not found")

    a = src["address_from_url"]
    txt_ok, txt_fail = body(a, "AddressFromTXT, Success"), body(a, "AddressFromTXT, Failure")
    check("source: no Monero donation lookup left (MONERO_DONATION_ADDR, getmonero.org, AddressFromURL.Success)",
          not re.search(r"MONERO_DONATION_ADDR|getmonero|TEST\(AddressFromURL, Success\)", a))
    check("source: AddressFromTXT reads oa1:omb records with the test address of the secret keys 1 and 2, and "
          "expects nothing from an oa1:xmr record",
          '"oa1:omb"' in txt_ok and "oa1:omb tx_description" in txt_ok and TEST_ADDRESS in txt_ok
          and "oa1:xmr" not in txt_ok and '"oa1:omb recipient_address=not a real address"' in txt_fail
          and f'"oa1:xmr recipient_address={TEST_ADDRESS};"' in txt_fail)

    race = body(src["node_server"], "cryptonote_protocol_handler, race_condition")
    check("source: race_condition runs both daemons as regtest and pays view-tagged outputs from version "
          "HF_VERSION_VIEW_TAGS on",
          race.count('"--regtest",') == 2 and re.search(
              r"if \(hardfork >= HF_VERSION_VIEW_TAGS\)\s*block\.miner_tx\.vout\.push_back\(cryptonote::tx_out\{"
              r"reward, cryptonote::txout_to_tagged_key\{\}\}\);\s*else\s*block\.miner_tx\.vout\.push_back\("
              r"cryptonote::tx_out\{reward, cryptonote::txout_to_key\{\}\}\);", race) is not None,
          f'{race.count(chr(34) + "--regtest" + chr(34) + ",")} --regtest lines')

    gamma = body(src["output_selection"], "select_outputs, gamma")
    span = re.search(r"const size_t n_blocks = \(300000ULL \* 120\) / DIFFICULTY_TARGET_V2;", gamma)
    rest = re.sub(r"//[^\n]*", "", gamma.replace(span[0], "") if span else gamma)    # code only
    check("source: gamma simulates upstream's 300,000 blocks of 120 s in Ombre's blocks, and turns blocks into "
          "seconds with DIFFICULTY_TARGET_V2 only",
          span is not None and "MKOFFSETS(n_blocks, 1);" in gamma
          and "double age_scale = (double)DIFFICULTY_TARGET_V2 * (offsets.size() / (double)n_outs);" in gamma
          and "ASSERT_LE(ages[i], offsets.size() * DIFFICULTY_TARGET_V2);" in gamma
          and not re.search(r"\b120\b", rest))

    dl = body(src["logging"], "logging, deadlock")
    check("source: logging.deadlock shares no lock between threads; each flag is set under its mutex and "
          "waited for with the waiting thread's own lock",
          "lock_until_" not in dl
          and re.search(r"std::lock_guard<std::mutex> lock\(mutex1\);\s*t1_started_logger = true;", dl) is not None
          and re.search(r"std::lock_guard<std::mutex> lock\(mutex2\);\s*t2_finished_logging = true;", dl) is not None
          and re.search(r"std::unique_lock<std::mutex> lock\(mutex1\);\s*cv1\.wait\(lock,", dl) is not None
          and re.search(r"std::unique_lock<std::mutex> lock\(mutex2\);\s*cv2\.wait\(lock,", dl) is not None)

    # 2. The tests
    if built:
        os.makedirs(f"{TMP}/home")
        shutil.copytree("tests/data", f"{TMP}/data", symlinks=True)
        rc, n, failed, dt = run("AddressFromTXT.*")
        check("AddressFromTXT: both tests pass", rc == 0 and n == 2 and not failed,
              f"exit {rc}, {n} passed, failed {failed}")
        rc, n, failed, dt = run("cryptonote_protocol_handler.race_condition")
        check("race_condition passes; before 3.2 it waited forever", rc == 0 and n == 1 and not failed,
              f"exit {rc} after {dt:.1f} s" + (" (stopped: still running after 120 s)" if rc is None else ""))
        rc, n, failed, dt = run("select_outputs.gamma", repeat=5)
        check("select_outputs.gamma passes 5 times in a row (its picks are random)", rc == 0 and n == 5,
              f"exit {rc}, {n} of 5 passed in {dt:.1f} s")
        rc, n, failed, dt = run("logging.deadlock", repeat=DEADLOCK_RUNS)
        check(f"logging.deadlock passes {DEADLOCK_RUNS:,} times in a row within 120 s; before 3.2 it hung",
              rc == 0 and n == DEADLOCK_RUNS,
              f"exit {rc}, {n:,} passed in {dt:.1f} s" + (" (stopped: it hung)" if rc is None else ""))
except Exception as e:
    check("test run completed", False, f"{type(e).__name__}: {e}")

passed = sum(results)
if passed != len(results):
    print(f"\n{len(results) - passed} of {len(results)} checks FAILED. Logs kept in {TMP}")
    sys.exit(1)
shutil.rmtree(TMP)
print(f"\nALL {passed} CHECKS PASSED")
