#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.9 check, version 2 (it keeps what a stopped core test printed on both of its streams, where
# version 1 kept only standard output). Standard library only; needs Python 3.15 or newer.
# Commit 3.9 fits the amounts of the RingCT and bulletproof core tests to Ombre. These tests spend outputs of the
# version-2 coinbases they mine, and upstream wrote the amounts in. A version-2 coinbase pays the reward rounded down
# to BASE_REWARD_CLAMP_THRESHOLD, split into its decimal digits: Monero's 35.1843 XMR are 0.0003, 0.004, 0.08, 0.1, 5
# and 30 XMR; Ombre's 19.9999 OMB are 0.0009, 0.009, 0.09, 0.9, 9 and 10 OMB. The tests spend the four largest
# outputs, and no Ombre output had their amounts: 35 tests of rct.h stopped at "Failed to get output keys", and 34
# bulletproof tests and one of rct2.h at "Expected amount not found". The rule of the change:
#   - each coinbase amount becomes Ombre's of the same rank among the four largest outputs;
#   - rct.cpp splits output 5 into four outputs: (30 - 0.44) / 4 = 7.39 XMR becomes (10 - 0.44) / 4 = 2.39 OMB;
#   - the bulletproof tests' payments of 0.011111115 XMR, plus 0 to 3 atomic units, become 0.011111115 OMB plus 0 to 3.
# The check computes both coins' coinbases itself, block by block from the genesis block, with the constants of each
# cryptonote_config.h (upstream's read from git by its blob id). It compares the four files with upstream's line by
# line: every change must be an amount replaced by that rule, or a comment. Then it runs 8 of the 70 tests with the
# core_tests program in build/tests, each in its own process, with its own home folder in a temporary folder.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.9-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.9-check.py build/release/bin)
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
TESTS = ("tests/core_tests/rct.cpp", "tests/core_tests/rct2.cpp", "tests/core_tests/bulletproofs.cpp",
         "tests/core_tests/bulletproof_plus.cpp")
CONFIG = "src/cryptonote_config.h"
for path in (*TESTS, CONFIG):
    if not os.path.isfile(path):
        sys.exit(f"{path} not found: run this from the Ombre source folder")
# upstream's files, as git stores them: their blob ids (Monero v0.18.5.4)
UPSTREAM_BLOB = {"tests/core_tests/rct.cpp": "1f281239daa29de748f2d870ee7f9f2662e0238f",
                 "tests/core_tests/rct2.cpp": "696e6a2b7d3428b6550d1ab04fd8ae77da3e127f",
                 "tests/core_tests/bulletproofs.cpp": "71bae61d1cabd453b4ee898e9176c9629f26deb8",
                 "tests/core_tests/bulletproof_plus.cpp": "75e9270096c72eced712ebe2cc2109970bba3808",
                 CONFIG: "82891b9de052b8984a829e7dbd0baeb1ab117392"}
HEIGHTS = 12                     # the tests mine at most 12 version-2 blocks whose coinbases they spend (heights 1-12)
BY_INDEX = 4                     # rct.cpp spends outputs 5 and 4 of the coinbases at heights 1 to 4, by index
CHANGES = {"tests/core_tests/rct.cpp": 6, "tests/core_tests/rct2.cpp": 4, "tests/core_tests/bulletproofs.cpp": 15,
           "tests/core_tests/bulletproof_plus.cpp": 15}
RCT_TESTS = ("gen_rct_tx_valid_from_pre_rct", "gen_rct_tx_valid_from_rct", "gen_rct_tx_rct_non_zero_vin_amount",
             "gen_rct2_tx_clsag_malleability")
BP_TESTS = ("gen_bp_txs_valid_2_and_3_and_2_and_4", "gen_bp_tx_valid_16", "gen_bpp_txs_valid_2_and_3_and_2_and_4",
            "gen_bpp_tx_valid_16")
TMP = tempfile.mkdtemp(prefix="ombre-3.9-")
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

def digits(amount):
    """A version-2 coinbase's outputs: its amount split into nonzero decimal digits, smallest first, as
    decompose_amount_into_digits does with the dust threshold 0 that construct_miner_tx gives it from version 2 on."""
    out, order = [], 1
    while amount:
        if amount % 10:
            out.append(amount % 10 * order)
        amount, order = amount // 10, order * 10
    return out

def coinbases(genesis_reward, reward, clamp):
    """The outputs of the version-2 coinbases at heights 1 to HEIGHTS, after the version-1 genesis block. As
    construct_miner_tx does for versions 2 and 3, each reward is rounded down to a multiple of clamp; the test
    generator counts what the coinbase pays as generated."""
    generated, out = genesis_reward, []
    for _ in range(HEIGHTS):
        paid = reward(generated) - reward(generated) % clamp
        out.append(digits(paid))
        generated += paid
    return out

def count(coinbases):
    """How many outputs the coinbases have: '6 outputs each', or '5 or 6 outputs'."""
    sizes = sorted({len(outs) for outs in coinbases})
    return f"{sizes[0]} outputs each" if len(sizes) == 1 else f"{' or '.join(map(str, sizes))} outputs"

def code(line):
    """A line without its comment, and with each number replaced by '#'; and the numbers."""
    text = line.split("//")[0]
    return re.sub(r"\b\d+\b", "#", text).rstrip(), [int(n) for n in re.findall(r"\b\d+\b", text)]

def compare(old_text, new_text, rule):
    """Compares a file with upstream's: (replaced amounts, comment lines added, problems). A changed line must keep
    its code and change only numbers, each as the rule says; a line only one of the two files has must be a comment."""
    old, new = old_text.splitlines(), new_text.splitlines()
    replaced, added, problems = 0, 0, []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        a = [l for l in old[i1:i2] if not l.strip().startswith("//")]
        b = [l for l in new[j1:j2] if not l.strip().startswith("//")]
        added += (j2 - j1 - len(b)) - (i2 - i1 - len(a))
        if len(a) != len(b):
            problems.append(f"code lines {i1 + 1}-{i2} of upstream's file are not replaced one for one")
            continue
        for x, y in zip(a, b):
            (shape_x, nums_x), (shape_y, nums_y) = code(x), code(y)
            if shape_x != shape_y or len(nums_x) != len(nums_y):
                problems.append(f"code changed: {y.strip()[:70]}")
                continue
            for m, o in zip(nums_x, nums_y):
                if m != o and rule.get(m) != o:
                    problems.append(f"{m} -> {o} is not the rule's ({rule.get(m, 'no rule')})")
                replaced += m != o
    return replaced, added, problems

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

    # 1. The program and the four test files
    newest = max(os.path.getmtime(path) for path in TESTS)
    built = os.path.getmtime(CORE) if os.path.isfile(CORE) else 0
    check("core_tests is built, after the last change to the four test files", built > newest,
          CORE if built else f"{CORE} not found")

    # 2. Both coins' version-2 coinbases, computed from their constants
    m_supply = constant(config_upstream, "MONEY_SUPPLY")
    m_speed = constant(config_upstream, "EMISSION_SPEED_FACTOR_PER_MINUTE")
    m_v1, m_v2 = constant(config_upstream, "DIFFICULTY_TARGET_V1"), constant(config_upstream, "DIFFICULTY_TARGET_V2")
    m_factor = {1: m_speed - (m_v1 // 60 - 1), 2: m_speed - (m_v2 // 60 - 1)}     # Monero's get_block_reward
    monero = coinbases(m_supply >> m_factor[1], lambda g: (m_supply - g) >> m_factor[2],
                       constant(config_upstream, "BASE_REWARD_CLAMP_THRESHOLD"))
    o_supply, o_divisor = constant(config, "MONEY_SUPPLY"), constant(config, "OMBRE_EMISSION_DIVISOR")
    ombre = coinbases(o_supply // o_divisor, lambda g: (o_supply - g) // o_divisor,
                      constant(config, "BASE_REWARD_CLAMP_THRESHOLD"))
    monero_top = {tuple(sorted(outs)[-4:]) for outs in monero}
    ombre_top = {tuple(sorted(outs)[-4:]) for outs in ombre}
    six = all(len(outs) == 6 and outs[4:] == sorted(outs)[-2:] for outs in monero[:BY_INDEX] + ombre[:BY_INDEX])
    m_coin, o_coin = constant(config_upstream, "COIN"), constant(config, "COIN")
    check(f"the tests' version-2 coinbases at heights 1 to {HEIGHTS}, computed from each cryptonote_config.h: their "
          f"four largest outputs are always Monero's 0.08, 0.1, 5 and 30 XMR, and Ombre's 0.09, 0.9, 9 and 10 OMB; at "
          f"heights 1 to {BY_INDEX}, which rct.cpp spends by index, both have six outputs, the two largest last",
          len(monero_top) == 1 and len(ombre_top) == 1 and six,
          f"Monero: {', '.join(f'{a / m_coin:g}' for a in sorted(monero_top)[0])} XMR, {count(monero)}; Ombre: "
          f"{', '.join(f'{a / o_coin:g}' for a in sorted(ombre_top)[0])} OMB, {count(ombre)}")

    # 3. The four files against upstream's
    rule = dict(zip(sorted(monero_top)[0], sorted(ombre_top)[0]))
    rule[(max(monero[0]) - 44 * m_coin // 100) // 4] = (max(ombre[0]) - 44 * o_coin // 100) // 4
    for d in range(4):
        rule[11111115 * m_coin // 10**9 + d] = 11111115 * o_coin // 10**9 + d
    counts, problems, comments = [], [], 0
    for path in TESTS:
        replaced, added, issues = compare(upstream(path), open(path).read(), rule)
        counts.append(replaced)
        comments += added
        problems += [f"{os.path.basename(path)}: {issue}" for issue in issues]
    expected = [CHANGES[path] for path in TESTS]
    check("source: rct.cpp, rct2.cpp, bulletproofs.cpp and bulletproof_plus.cpp are upstream's with each coinbase "
          "amount replaced by Ombre's of the same rank, 7.39 XMR by 2.39 OMB, and 0.011111115 XMR (plus 0 "
          "to 3) by 0.011111115 OMB (plus 0 to 3); nothing else changed but comments",
          not problems and counts == expected,
          "; ".join(problems[:3]) if problems else
          f"{sum(counts)} amounts replaced ({', '.join(map(str, counts))}); {comments} comment lines added")

    # 4. The tests
    if built:
        os.makedirs(f"{TMP}/home")
        passed, failed, seconds = run_all(RCT_TESTS)
        check(f"{len(RCT_TESTS)} RingCT tests that stopped at \"Failed to get output keys\" or \"Expected amount not "
              f"found\" pass: {', '.join(RCT_TESTS)}", len(passed) == len(RCT_TESTS),
              f"{len(passed)} passed in {seconds:.1f} s" + (f"; failed {failed}" if failed else ""))
        passed, failed, seconds = run_all(BP_TESTS)
        check(f"{len(BP_TESTS)} bulletproof tests that stopped at \"Expected amount not found\" pass: "
              f"{', '.join(BP_TESTS)}", len(passed) == len(BP_TESTS),
              f"{len(passed)} passed in {seconds:.1f} s" + (f"; failed {failed}" if failed else ""))
except Exception as e:
    check("test run completed", False, f"{type(e).__name__}: {e}")

passed = sum(results)
if passed != len(results):
    print(f"\n{len(results) - passed} of {len(results)} checks FAILED. Logs kept in {TMP}")
    sys.exit(1)
shutil.rmtree(TMP)
print(f"\nALL {passed} CHECKS PASSED")
