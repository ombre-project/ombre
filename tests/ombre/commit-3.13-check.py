#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.13 check. Standard library only; needs Python 3.15 or newer.
# Two commands of README.md and docs did not work as they were written:
#   - README.md's first build command, the clone, was a Markdown link inside its code block:
#         git clone [https://git.code.sf.net/p/ombre/code](https://git.code.sf.net/p/ombre/code) ombre
#     A code block shows its text as it is, so the shell of a reader who copied that line answered "syntax error
#     near unexpected token `('". Commit 3.13 writes the address plainly.
#   - The command that builds the test programs (README.md, docs/COMPILING_DEBUGGING_TESTING.md and
#     docs/CONTRIBUTING.md) left out test_notifier, a program that the unit test notify.works starts from the folder
#     of unit_tests. Without it that test fails with "File not found: .../test_notifier", so the runs the documents
#     give next ended with 1 of the 1,270 unit tests failed. Commit 3.13 adds test_notifier to the three lists, and
#     the runner's unit mode now stops before it starts, naming the program, when it is not built.
# The check reads README.md, docs/*.md and the tests' CMake files:
#   1. every bash block is a script that the shell can parse (bash -n), once its <placeholders> are words;
#   2. no code block holds a Markdown link;
#   3. the clone command is the plain one, with the repository address that the other documents name;
#   4. every option that a bash block gives to ombred, ombre-wallet-cli or ombre-wallet-rpc is one that the
#      program's own --help lists;
#   5. the three documents build the same test programs, each of them a target of the tests' CMake files, and
#      among them every program that the runner's unit, core, ctest and functional modes run or that a unit test
#      starts; the runner's unit mode names test_notifier when it is missing.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.13-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.13-check.py build/release/bin)
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import ast, glob, os, re, shlex, shutil, subprocess, tempfile

BIN = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "build/release/bin")
RUNNER = "tests/ombre/run-tests.py"
if not os.path.isfile("src/cryptonote_config.h") or not os.path.isfile("README.md") or not os.path.isfile(RUNNER):
    sys.exit("README.md not found: run this from the Ombre source folder")
DOCUMENTS = ["README.md", *sorted(glob.glob("docs/*.md"))]
TEST_BUILD = ("README.md", "docs/COMPILING_DEBUGGING_TESTING.md", "docs/CONTRIBUTING.md")   # they build the tests
PROGRAMS = ("ombred", "ombre-wallet-cli", "ombre-wallet-rpc")
REPOSITORY = "https://git.code.sf.net/p/ombre/code"
CLONE = f"git clone {REPOSITORY} ombre"
ENV = {**os.environ, "LANG": "en"}
FENCE = re.compile(r"^(\s*)```(\w*)\s*$")
PLACEHOLDER = re.compile(r"<[^<>\n]+>")                   # <legacy address>, <mainnet|testnet|stagenet>
MARKDOWN_LINK = re.compile(r"\[[^\]\n]+\]\(https?://[^)\s]*\)")
OPTION = re.compile(r"(?<![\w-])--([a-z0-9][a-z0-9-]*)")
CMAKE_TARGET = re.compile(r"monero_add_minimal_executable\(\s*([\w-]+)")
STARTED = re.compile(r'get_current_module_folder\(\)\s*\+\s*"/([\w-]+)"')     # a program beside unit_tests
# the CMake files of the CTest suites that every test build has: the ctest mode's (tests/CMakeLists.txt adds the
# Trezor and GUI suites only on request, and the unit, core and functional suites have their own modes)
CTEST_CMAKE = ("tests/CMakeLists.txt", "tests/hash/CMakeLists.txt", "tests/crypto/CMakeLists.txt",
               "tests/difficulty/CMakeLists.txt", "tests/block_weight/CMakeLists.txt")
ADD_TEST = re.compile(r"add_test\((.*?)\)", re.S)
# the program a suite runs: named after COMMAND, or handed to a Python script by its place in the build folder
SUITE_PROGRAM = re.compile(r"COMMAND\s+([\w-]+)|\$\{CMAKE_CURRENT_BINARY_DIR\}/([\w-]+)")
results = []

def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))

def text(path):
    return open(path, encoding="utf-8", errors="replace").read()

def code_blocks(path):
    """The fenced code blocks of a Markdown file: (line number of the first line, kind, text). A block inside a
    list item is indented with it; that indentation is taken off."""
    lines = text(path).split("\n")
    blocks, i = [], 0
    while i < len(lines):
        opening = FENCE.match(lines[i])
        if not opening:
            i += 1
            continue
        indent, start = opening[1], i + 1
        end = start
        while end < len(lines) and not re.match(r"^\s*```\s*$", lines[end]):
            end += 1
        body = [line[len(indent):] if line.startswith(indent) else line for line in lines[start:end]]
        blocks.append((start + 1, opening[2], "\n".join(body)))
        i = end + 1
    return blocks

def commands(script):
    """The simple commands of a bash script, each as its list of words: lines that end in a backslash are joined,
    comments are left out, and a line is split at | || && ; and brackets."""
    out = []
    for line in PLACEHOLDER.sub("PLACEHOLDER", script).replace("\\\n", " ").split("\n"):
        lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        words = []
        for token in [*lexer, ";"]:
            if set(token) <= set("|&;()<>"):             # an operator, or the end of the line
                if words:
                    out.append(words)
                words = []
            else:
                words.append(token)
    return out

def program_options(words):
    """(program, its options) if the command runs one of Ombre's three programs, else None. Variables set before
    the command (OMBRE_LOGS=... ombred) and the folder of the program are passed over."""
    while words and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", words[0]):
        words = words[1:]
    if not words or os.path.basename(words[0]) not in PROGRAMS:
        return None
    return os.path.basename(words[0]), [m[1] for w in words[1:] if (m := OPTION.match(w))]

def built_targets(words):
    """The targets of `cmake --build build/tests ... --target A B ...`, or None for another command."""
    if words[:3] != ["cmake", "--build", "build/tests"] or "--target" not in words:
        return None
    targets = []
    for word in words[words.index("--target") + 1:]:
        if word.startswith("-"):
            break
        targets.append(word)
    return targets

def runner_constant(name):
    for node in ast.parse(text(RUNNER)).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) \
                and node.targets[0].id == name:
            return ast.literal_eval(node.value)
    return None

try:
    blocks = {path: code_blocks(path) for path in DOCUMENTS}
    bash = [(path, line, body) for path in DOCUMENTS for line, kind, body in blocks[path] if kind == "bash"]

    # 1. The shell can parse every bash block
    if shutil.which("bash") is None:
        raise RuntimeError("bash is not installed; it parses the documents' bash blocks")
    broken = []
    for path, line, body in bash:
        r = subprocess.run(["bash", "-n"], input=PLACEHOLDER.sub("PLACEHOLDER", body), capture_output=True,
                           text=True, env=ENV, timeout=60)
        if r.returncode:
            broken.append(f"{path}:{line}: {r.stderr.strip().splitlines()[0][:80]}")
    check(f"the shell can parse each of the {len(bash)} bash blocks of README.md and the {len(DOCUMENTS) - 1} files "
          "of docs", bash and not broken, "; ".join(broken[:3]))

    # 2. No Markdown link inside a code block
    linked = [f"{path}:{line + n}: {m[0][:60]}" for path in DOCUMENTS for line, _, body in blocks[path]
              for n, row in enumerate(body.split("\n")) if (m := MARKDOWN_LINK.search(row))]
    check("no code block holds a Markdown link", not linked, "; ".join(linked[:3]))

    # 3. The clone command
    clones = [(path, " ".join(words)) for path, _, body in bash for words in commands(body)
              if words[:2] == ["git", "clone"]]
    named = [path for path in DOCUMENTS if REPOSITORY in text(path)]
    check(f"README.md's clone command is `{CLONE}`, and no bash block clones anything else",
          clones == [("README.md", CLONE)], "; ".join(f"{path}: {command}" for path, command in clones))
    check("docs/CONTRIBUTING.md and docs/RELEASE_CHECKLIST.md name the same repository address",
          {"README.md", "docs/CONTRIBUTING.md", "docs/RELEASE_CHECKLIST.md"} <= set(named), ", ".join(named))

    # 4. The options given to Ombre's programs exist
    known = {}
    for program in PROGRAMS:
        if not os.path.isfile(f"{BIN}/{program}"):
            raise RuntimeError(f"{BIN}/{program} not found: build the programs first")
        r = subprocess.run([f"{BIN}/{program}", "--help"], capture_output=True, text=True, env=ENV, timeout=120)
        known[program] = set(OPTION.findall(r.stdout))
    check("--help of ombred, ombre-wallet-cli and ombre-wallet-rpc lists their options",
          all(len(known[p]) > 40 for p in PROGRAMS), ", ".join(f"{p}: {len(known[p])}" for p in PROGRAMS))
    used, unknown = 0, []
    for path, line, body in bash:
        for words in commands(body):
            if (found := program_options(words)) is None:
                continue
            program, options = found
            used += len(options)
            unknown += [f"{path}:{line}: {program} --{o}" for o in options if o not in known[program]]
    check(f"each of the {used} options that the bash blocks give to those programs is in the program's --help",
          used >= 20 and not unknown, "; ".join(unknown[:4]))

    # 5. The test programs that the documents build
    lists = {}
    for path, _, body in bash:
        for words in commands(body):
            if (targets := built_targets(words)) is not None:
                lists.setdefault(path, []).append(targets)
    one_each = set(lists) == set(TEST_BUILD) and all(len(v) == 1 for v in lists.values())
    same = one_each and len({tuple(v[0]) for v in lists.values()}) == 1
    targets = lists["README.md"][0] if "README.md" in lists else []
    check("README.md, docs/COMPILING_DEBUGGING_TESTING.md and docs/CONTRIBUTING.md build the same test programs, "
          "each named once", same and len(set(targets)) == len(targets),
          f"{len(targets)} targets" if same else
          "; ".join(f"{path}: {' '.join(t)}" for path, found in lists.items() for t in found)[:300])
    cmake_files = ["tests/CMakeLists.txt", *sorted(glob.glob("tests/*/CMakeLists.txt"))]
    defined = {name for path in cmake_files for name in CMAKE_TARGET.findall(text(path))}
    undefined = [t for t in targets if t not in defined]
    check("each of them is a program that the tests' CMake files define", targets and not undefined,
          ", ".join(undefined) or f"{len(defined)} defined in {len(cmake_files)} files")
    started = sorted({name for path in sorted(glob.glob("tests/unit_tests/*.cpp"))
                      for name in STARTED.findall(text(path))})
    ctest_programs = sorted({a or b for path in CTEST_CMAKE for call in ADD_TEST.findall(text(path))
                             for a, b in SUITE_PROGRAM.findall(call)} & defined)
    helpers = list(runner_constant("F_HELPERS") or ())
    needed = {"unit_tests": "the unit mode", "core_tests": "the core mode",
              **{name: "a unit test starts it" for name in started},
              **{name: "the functional mode" for name in helpers},
              **{name: "the ctest mode" for name in ctest_programs}}
    missing = [f"{name} ({why})" for name, why in needed.items() if name not in targets]
    check("among them: unit_tests and core_tests, test_notifier (notify.works starts it), the functional mode's "
          "helpers and the programs of the CTest suites",
          "test_notifier" in started and len(helpers) == 2 and len(ctest_programs) >= 6 and not missing,
          "not built: " + ", ".join(missing) if missing else
          f"started by unit tests: {', '.join(started)}; helpers: {', '.join(helpers)}; "
          f"CTest: {', '.join(ctest_programs)}")
    # the runner's unit mode, with a test build folder that holds unit_tests but not test_notifier
    with tempfile.TemporaryDirectory(prefix="ombre-3.13-") as tmp:
        os.makedirs(f"{tmp}/tests/unit_tests")
        with open(f"{tmp}/tests/unit_tests/unit_tests", "w") as f:
            f.write("#!/bin/sh\nexit 0\n")
        os.chmod(f"{tmp}/tests/unit_tests/unit_tests", 0o755)
        r = subprocess.run([sys.executable, RUNNER, "unit", "--build", tmp], capture_output=True, text=True,
                           env={**ENV, "PYTHONDONTWRITEBYTECODE": "1"}, timeout=120)
        said = (r.stdout + r.stderr).strip()
    check("the runner's unit mode stops before it starts when test_notifier is not built, and names it",
          r.returncode == 1 and "test_notifier not found" in said and "notify.works" in said
          and "=== " not in said, said[-160:])
except Exception as e:
    check("check completed", False, f"{type(e).__name__}: {e}")

passed = sum(results)
if passed != len(results):
    print(f"\n{len(results) - passed} of {len(results)} checks FAILED.")
    sys.exit(1)
print(f"\nALL {passed} CHECKS PASSED")
