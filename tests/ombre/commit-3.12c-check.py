#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.12c check. Standard library only; needs Python 3.15 or newer.
# Commit 3.12c moves Ombre's regression checks and their runner, kept outside the repository until then, into
# tests/ombre/, with cleanups in the checks of 2.3a and 3.2 to 3.11 and in utils/ombre/legacy.py. The check:
#   1. tests/ombre holds the runner, exactly the checks that its list names, windows-check.py, which the release
#      workflow runs on Windows (since commit 3.21), and algorand.py and clock.py, which some checks import: files
#      that compile, tracked by git as normal files;
#   2. each of the programs says to run it from the source folder as tests/ombre/<its name>, and no file names the
#      folder "checks" where they were kept before;
#   3. no file in tests/ombre or utils/ombre names a home folder or the temporary folder of one machine;
#   4. the cleanups: the 2.3a check names the programs in its results as they are named in the bin folder; the
#      3.2 to 3.11 checks keep both output streams of the tests that they stop, and no except branch in a file of
#      tests/ombre keeps only the standard output of the exception it catches;
#   5. legacy.py address refuses an empty or a cut-short address with its reason, not with a traceback.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.12c-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.12c-check.py build/release/bin)
# It uses no program: the bin folder argument is there so that the runner starts every check the same way.
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import ast, json, os, re, subprocess

FOLDER = "tests/ombre"
RUNNER = f"{FOLDER}/run-tests.py"
LEGACY_PY = "utils/ombre/legacy.py"
if not os.path.isfile("src/cryptonote_config.h") or not os.path.isfile(RUNNER):
    sys.exit(f"{RUNNER} not found: run this from the Ombre source folder")
ENV = {**os.environ, "LANG": "en"}
# a machine's own folders: a home folder (Linux, macOS, Windows), root's, or a temporary folder. The brackets keep
# this line from matching itself.
MACHINE_PATH = re.compile(r"/hom[e]/[\w.-]+|/User[s]/[\w.-]+|[A-Za-z]:\\User[s]\\|/roo[t]/|/tm[p]/[\w.-]+")
# that folder as a path; not build/test-home/checks. The brackets keep this line from matching itself.
OLD_FOLDER = re.compile(r"(?<![\w/.-])check[s]/")
TIMEOUT_KEEPS_BOTH = 'for part in (e.stdout, e.stderr) if part)'
MODULES = ["algorand.py", "clock.py"]                       # the files that are no programs
STOPPING = ("3.2", "3.3", "3.4", "3.5", "3.6", "3.7", "3.8", "3.9", "3.10", "3.11")   # checks that stop a test
results = []

def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))

def runner_constants():
    """CHECKS_FOLDER and CHECKS, as the runner sets them."""
    out = {}
    for node in ast.parse(open(RUNNER, encoding="utf-8").read()).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) \
                and node.targets[0].id in ("CHECKS_FOLDER", "CHECKS"):
            out[node.targets[0].id] = ast.literal_eval(node.value)
    return out

def text(path):
    return open(path, encoding="utf-8", errors="replace").read()

def stdout_only(path):
    """The lines of the except branches in a file that use the standard output of the exception they catch (stdout,
    or its other name, output) and not its standard error."""
    try:
        tree = ast.parse(text(path))
    except SyntaxError:                                 # "each of them compiles" reports it
        return []
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) and node.name:
            used = {n.attr for n in ast.walk(node)
                    if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == node.name}
            if used & {"stdout", "output"} and "stderr" not in used:
                lines.append(node.lineno)
    return lines

def legacy_address(*addresses):
    r = subprocess.run([sys.executable, LEGACY_PY, "address", *addresses], capture_output=True, text=True,
                       env=ENV, timeout=120)
    return r.returncode, r.stdout, r.stderr

try:
    # 1. The runner and its checks
    constants = runner_constants()
    listed = list(constants.get("CHECKS", ()))
    files = sorted(name for name in os.listdir(FOLDER) if name != "__pycache__")
    want = sorted(listed + ["run-tests.py", "windows-check.py", *MODULES])
    check(f"{FOLDER} holds the runner, exactly the {len(listed)} checks that its list names, each once, "
          f"windows-check.py, {' and '.join(MODULES)}",
          constants.get("CHECKS_FOLDER") == FOLDER and files == want and len(set(listed)) == len(listed),
          f"runner's folder {constants.get('CHECKS_FOLDER')!r}; " + (f"{len(files)} files" if files == want else
          f"not listed: {sorted(set(files) - set(want))}; missing: {sorted(set(want) - set(files))}"))
    tracked = {}
    for line in subprocess.run(["git", "ls-files", "-s", "--", FOLDER], capture_output=True, text=True,
                               check=True).stdout.splitlines():
        mode, _, _, path = line.split(maxsplit=3)            # mode, object, stage, then the path after a tab
        tracked[os.path.basename(path)] = mode
    odd = {name: tracked.get(name, "untracked") for name in want if tracked.get(name) != "100644"}
    check("git tracks each of them as a normal file (mode 100644)", not odd and set(tracked) == set(want),
          ", ".join(f"{k}: {v}" for k, v in odd.items()) or f"{len(tracked)} files")
    broken = []
    for name in want:
        try:
            compile(text(f"{FOLDER}/{name}"), name, "exec")
        except SyntaxError as e:
            broken.append(f"{name}: {e}")
    check("each of them compiles", not broken, "; ".join(broken))

    # 2. How to run them
    wrong = [name for name in want if name not in MODULES
             and f"python3.15 {FOLDER}/{name}" not in text(f"{FOLDER}/{name}")]
    check(f"each program says to run it from the source folder as python3.15 {FOLDER}/<its name>", not wrong,
          ", ".join(wrong))
    old = [f"{name}:{n}" for name in want for n, line in enumerate(text(f"{FOLDER}/{name}").splitlines(), 1)
           if OLD_FOLDER.search(line)]
    check('none names the folder "checks" where they were kept before', not old, ", ".join(old[:6]))

    # 3. Nothing of one machine
    found = []
    for folder in (FOLDER, "utils/ombre"):
        for name in sorted(os.listdir(folder)):
            path = f"{folder}/{name}"
            if os.path.isfile(path):
                found += [f"{path}:{n}: {m[0]}" for n, line in enumerate(text(path).splitlines(), 1)
                          if (m := MACHINE_PATH.search(line))]
    check(f"no file in {FOLDER} or utils/ombre names a home folder or a machine's temporary folder", not found,
          "; ".join(found[:4]))

    # 4. The cleanups
    c23a = text(f"{FOLDER}/commit-2.3a-check.py")
    labels = re.findall(r"""check\(f?["'][^"']*""", c23a)
    named = [label for label in labels if re.search(r"\bmonero(d|-wallet-cli|-wallet-rpc)\b", label)]
    check("the 2.3a check names the programs in its results as the bin folder names them",
          not named and "check(f\"{program('monerod')} contains the GENESIS_TX" in c23a,
          "; ".join(named[:3]) or f"{len(labels)} results")
    lacking = [v for v in STOPPING if TIMEOUT_KEEPS_BOTH not in text(f"{FOLDER}/commit-{v}-check.py")]
    one_stream = [f"{name}:{line}" for name in want for line in stdout_only(f"{FOLDER}/{name}")]
    check("the 3.2 to 3.11 checks keep both output streams of the tests that they stop, and no check keeps only one",
          not lacking and not one_stream,
          "; ".join(([f"not joined in {', '.join(lacking)}"] if lacking else [])
                    + ([f"only standard output at {', '.join(one_stream)}"] if one_stream else [])))

    # 5. legacy.py and malformed addresses
    outcomes = []
    for address in ("", "3D"):                          # nothing; one byte that says more bytes follow
        code, out, err = legacy_address(address)
        outcomes.append(code == 1 and "refused: too short for an address" in out and "Traceback" not in err)
    code, out, err = legacy_address("--json", "", "Shad3BCftVvgD2jpJkN1nq22d5sRkyuGUEy2HVLb4ERBdtr79nEsjde")
    got = json.loads(out) if out.startswith("[") else []
    outcomes.append(code == 1 and [g.get("error", g.get("kind")) for g in got] == ["too short for an address", "kurz"])
    check("legacy.py address refuses an empty or a cut-short address with its reason, and still converts the "
          "addresses beside it", all(outcomes), f"{sum(outcomes)} of {len(outcomes)} as expected"
          + ("" if all(outcomes) else f"; last stderr: {err.strip()[-100:]}"))
except Exception as e:
    check("test run completed", False, f"{type(e).__name__}: {e}")

passed = sum(results)
if passed != len(results):
    print(f"\n{len(results) - passed} of {len(results)} checks FAILED.")
    sys.exit(1)
print(f"\nALL {passed} CHECKS PASSED")
