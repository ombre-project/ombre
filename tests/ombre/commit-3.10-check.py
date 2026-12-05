#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.10 check, version 2 (it keeps what a stopped core test printed on both of its streams, where
# version 1 kept only standard output). Standard library only; needs Python 3.15 or newer.
# Commit 3.10 fits the last three failing core tests to Ombre:
#   block_reward.cpp      gen_block_reward checks its blocks' rewards against Monero's formula, (MONEY_SUPPLY - the
#                         coins generated before) >> EMISSION_SPEED_FACTOR_PER_MINUTE, which with Ombre's MONEY_SUPPLY
#                         gives 953.67 OMB for the first block. Ombre's get_block_reward divides by
#                         OMBRE_EMISSION_DIVISOR instead and pays 20 OMB; the test now computes the same.
#   integer_overflow.cpp  gen_uint_overflow_1 and _2 build amounts whose sums overflow 64 bits, from MONEY_SUPPLY as
#                         the largest amount: 2^64 - 1 in Monero. Ombre's is 10^18, a sum of two of them fits in 64
#                         bits, and the test generator could not build the tests' transactions. They now use
#                         MAX_AMOUNT, std::numeric_limits<uint64_t>::max(): 2^64 - 1, as upstream's MONEY_SUPPLY was.
# The check compares both files with upstream's line by line (upstream's read from git by their blob ids), and checks
# that the test's formula is get_block_reward's. Then it runs the three tests with the core_tests program in
# build/tests, each in its own process, with its own home folder in a temporary folder, and reads in their output
# that the core rejected the overflowing coinbase and transactions for money overflow, and not for another reason.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.10-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.10-check.py build/release/bin)
# The argument is the folder of the release programs, as for every check; this check does not need them.
# --core-tests PATH runs another core_tests program.
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import argparse, difflib, os, re, shutil, subprocess, tempfile, time

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs (not used by this check)")
p.add_argument("--core-tests", default="build/tests/tests/core_tests/core_tests")
args = p.parse_args()
CORE = os.path.abspath(args.core_tests)
REWARD, OVERFLOW = "tests/core_tests/block_reward.cpp", "tests/core_tests/integer_overflow.cpp"
CONFIG, IMPL = "src/cryptonote_config.h", "src/cryptonote_basic/cryptonote_basic_impl.cpp"
for path in (REWARD, OVERFLOW, CONFIG, IMPL):
    if not os.path.isfile(path):
        sys.exit(f"{path} not found: run this from the Ombre source folder")
# upstream's files, as git stores them: their blob ids (Monero v0.18.5.4)
UPSTREAM_BLOB = {REWARD: "b1175e297928aeb90962246d1df1d670176cc31c",
                 OVERFLOW: "c808ec17eb22020f0dbbdad9d948ea45a5728726",
                 CONFIG: "82891b9de052b8984a829e7dbd0baeb1ab117392"}
MONERO_STEP, OMBRE_STEP = ">> EMISSION_SPEED_FACTOR_PER_MINUTE", "/ OMBRE_EMISSION_DIVISOR"
FORMULA = "(MONEY_SUPPLY - already_generated_coins) / OMBRE_EMISSION_DIVISOR"      # get_block_reward's
MAX_LINE = "const uint64_t MAX_AMOUNT = std::numeric_limits<uint64_t>::max();"
# what the core rejects for money overflow in each test: (coinbases, transactions)
OVERFLOW_TESTS = {"gen_uint_overflow_1": (1, 2), "gen_uint_overflow_2": (0, 2)}
TMP = tempfile.mkdtemp(prefix="ombre-3.10-")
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
    """An integer constant of cryptonote_config.h, defined once: '#define NAME ((uint64_t)N)', '#define NAME (N)',
    '#define NAME N', or 'NAME = ((uint64_t)N);'. Monero's MONEY_SUPPLY, ((uint64_t)(-1)), is 2^64 - 1."""
    start = rf"(?:#define\s+{name}\s+|\b{name}\s*=\s*)"
    found = re.findall(start + r"(?:\(\(uint64_t\)(\(-1\)|\d+)\)|\((\d+)\)|(\d+)\b)", text)
    if len(found) != 1:
        raise ValueError(f"{name}: {len(found)} definitions found")
    value = next(v for v in found[0] if v)
    return 2**64 - 1 if value == "(-1)" else int(value)

def compare(old_text, new_text, old, new, extra=()):
    """Compares a file with upstream's: (replacements, comment lines added, code lines added, problems). A changed
    code line must be upstream's with old replaced by new; a code line only the new file has must be one of extra;
    blank and comment lines may come and go."""
    a_lines, b_lines = old_text.splitlines(), new_text.splitlines()
    replaced, comments, added, problems = 0, 0, [], []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a_lines, b_lines, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        comments += sum(l.strip().startswith("//") for l in b_lines[j1:j2])
        comments -= sum(l.strip().startswith("//") for l in a_lines[i1:i2])
        a = [l for l in a_lines[i1:i2] if l.strip() and not l.strip().startswith("//")]
        b = [l for l in b_lines[j1:j2] if l.strip() and not l.strip().startswith("//")]
        added += [l.strip() for l in b if l.strip() in extra]
        b = [l for l in b if l.strip() not in extra]
        if len(a) != len(b):
            problems.append(f"code lines {i1 + 1}-{i2} of upstream's file are not replaced one for one")
            continue
        for x, y in zip(a, b):
            if x == y or y != x.replace(old, new):
                problems.append(f"code changed: {y.strip()[:70]}")
            else:
                replaced += x.count(old)
    return replaced, comments, added, problems

def uses(text, word):
    """Whether a line of code, outside comments, has word."""
    return any(word in line.split("//")[0] for line in text.splitlines())

def run(name):
    """Runs one core test in its own process; returns (exit code, whether it printed its success line, its output).
    Exit code None when it was still running after 300 s and was stopped."""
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
    return rc, f"#TEST# Succeeded {name}" in out, out

def outcome(name, rc, ok):
    return "passed" if rc == 0 and ok else "stopped after 300 s" if rc is None else f"failed (exit {rc})"

try:
    config, config_upstream = open(CONFIG).read(), upstream(CONFIG)
    supply, divisor = constant(config, "MONEY_SUPPLY"), constant(config, "OMBRE_EMISSION_DIVISOR")

    # 1. The program and the two test files
    newest = max(os.path.getmtime(REWARD), os.path.getmtime(OVERFLOW))
    built = os.path.getmtime(CORE) if os.path.isfile(CORE) else 0
    check("core_tests is built, after the last change to block_reward.cpp and integer_overflow.cpp", built > newest,
          CORE if built else f"{CORE} not found")

    # 2. block_reward.cpp: get_block_reward's formula
    body = re.search(r"bool get_block_reward\(.*?\n  \}\n", open(IMPL).read(), re.S)
    same = body is not None and body[0].count(FORMULA) == 1
    text = open(REWARD).read()
    replaced, comments, added, problems = compare(upstream(REWARD), text, MONERO_STEP, OMBRE_STEP)
    monero_first = supply >> constant(config_upstream, "EMISSION_SPEED_FACTOR_PER_MINUTE")   # what the test expected
    check("source: block_reward.cpp is upstream's with the rewards it expects computed by get_block_reward's "
          "formula, (MONEY_SUPPLY - generated) / OMBRE_EMISSION_DIVISOR, instead of Monero's, (MONEY_SUPPLY - "
          "generated) >> EMISSION_SPEED_FACTOR_PER_MINUTE; nothing else changed but comments",
          same and replaced == 2 and not added and not problems and not uses(text, MONERO_STEP),
          "; ".join(problems[:3]) if problems else
          f"{IMPL} does not compute {FORMULA}" if not same else
          f"the first block's reward: {monero_first:,} -> {supply // divisor:,} atomic units; {replaced} lines "
          f"changed, {comments} comment lines added")

    # 3. integer_overflow.cpp: the largest amount
    old_text, text = upstream(OVERFLOW), open(OVERFLOW).read()
    replaced, comments, added, problems = compare(old_text, text, "MONEY_SUPPLY", "MAX_AMOUNT", {MAX_LINE})
    monero_supply = constant(config_upstream, "MONEY_SUPPLY")
    check("source: integer_overflow.cpp is upstream's with each MONEY_SUPPLY replaced by MAX_AMOUNT, "
          "std::numeric_limits<uint64_t>::max(), which is Monero's MONEY_SUPPLY, 2^64 - 1; Ombre's, 10^18, is "
          "too small to overflow; nothing else changed but comments",
          replaced == old_text.count("MONEY_SUPPLY") and added == [MAX_LINE] and not problems
          and not uses(text, "MONEY_SUPPLY") and monero_supply == 2**64 - 1 and supply + supply < 2**64,
          "; ".join(problems[:3]) if problems else
          f"{replaced} of {old_text.count('MONEY_SUPPLY')} replaced, {len(added)} definition and {comments} comment "
          f"lines added; MONEY_SUPPLY: Monero's {monero_supply:,}, Ombre's {supply:,}")

    # 4. The tests
    if built:
        os.makedirs(f"{TMP}/home")
        start = time.monotonic()
        rc, ok, out = run("gen_block_reward")
        check("gen_block_reward passes: its blocks pay Ombre's rewards and their fees", rc == 0 and ok,
              f"{outcome('gen_block_reward', rc, ok)} in {time.monotonic() - start:.1f} s")
        start, failed, rejected = time.monotonic(), [], {}
        for name in OVERFLOW_TESTS:
            rc, ok, out = run(name)
            if not (rc == 0 and ok):
                failed.append(f"{name} {outcome(name, rc, ok)}")
            rejected[name] = (out.count("miner transaction has money overflow"), out.count("tx has money overflow"))
        check("gen_uint_overflow_1 and gen_uint_overflow_2 pass, and the core rejected their overflowing amounts for "
              "money overflow: a coinbase and 2 transactions in the first, 2 transactions in the second",
              not failed and rejected == OVERFLOW_TESTS,
              (f"{'; '.join(failed)}; " if failed else f"{len(OVERFLOW_TESTS)} passed in "
               f"{time.monotonic() - start:.1f} s; ") + "rejected for money overflow: " +
              ", ".join(f"{c} coinbase{'' if c == 1 else 's'} and {t} transactions" for c, t in rejected.values()))
except Exception as e:
    check("test run completed", False, f"{type(e).__name__}: {e}")

passed = sum(results)
if passed != len(results):
    print(f"\n{len(results) - passed} of {len(results)} checks FAILED. Logs kept in {TMP}")
    sys.exit(1)
shutil.rmtree(TMP)
print(f"\nALL {passed} CHECKS PASSED")
