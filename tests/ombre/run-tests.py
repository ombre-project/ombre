#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Ombre test runner, version 33. Standard library only.
# Version 2 added the commit 3.1 check, and runs a check once more, 60 s later, when it failed with "no RPC
# answer on port ...": the check before it may still have held the port.
# Version 3 adds the commit 3.2 check, and gives the checks an empty home folder in build/test-home/checks and
# no __pycache__ folders; it names anything the checks leave in that home folder.
# Version 4 adds the commit 3.3 check, and names the file of the unit tests that macros make (base58,
# chacha8, get_xtype_from_string, parse_amount) in their start lines, where version 3 named only the folder.
# Versions 5 to 8 add the checks of commits 3.4 to 3.7.
# Version 9 adds the commit 3.8 check, and leaves gen_block_invalid_binary_format out of the core mode by
# default: upstream notes that it takes 30 minutes to 3 hours. Versions 10 and 11 add the checks of commits 3.9
# and 3.10. Version 12 adds the commit 3.11 check, and the functional mode. Version 13 adds the commit 3.12a
# check. Version 14 adds the commit 3.12b check, and has the checks mode stop before it starts, as the
# functional mode does, when this Python lacks the packages that the 3.11 check needs. Version 15 moves into
# tests/ombre/ with the checks, which were kept outside the repository until then, and adds the commit 3.12c
# check. Version 16 adds the commit 3.13 check, and has the unit mode stop before it starts when test_notifier,
# the program that the unit test notify.works starts, is not built. Versions 17 to 33 add the checks of commits
# 3.14 to 3.30.
#
# Runs Ombre's test programs from the source folder. Before every test it prints one start line,
#     === HH:MM:SS <relative path> <test name> ===        (at most 100 characters)
# and after it one result line with the time it took. Every line the test programs print goes, with
# the time it arrived, straight into build/logs/<mode>.txt: nothing waits in a buffer, so a killed
# run loses nothing. A test that prints nothing for --stall minutes, or runs longer than --limit
# minutes, is stopped together with every process it started, and the run goes on with the next test.
# The test programs get an empty home folder in build/test-home/, and unit_tests a fresh copy of
# tests/data in build/unit-tests-data/, so they write nothing to ~ or to the source tree.
# It takes the programs from build/release/bin (make release, with USE_SINGLE_BUILDDIR=1) and the test programs
# from build/tests (a CMake build of this tree with BUILD_TESTS=ON); --bin and --build name other folders.
#
# Modes:
#   selftest  proves on this machine that start lines, logging and hang detection work (about 10 s)
#   unit      build/tests/tests/unit_tests/unit_tests in one process; after a hung or crashed test
#             it starts again with the tests that are left. It needs test_notifier beside unit_tests.
#   ctest     the small CTest suites: hash, crypto, difficulty, block_weight, wallet-crypto-bench
#   core      build/tests/tests/core_tests/core_tests, one process per test; it leaves out
#             gen_block_invalid_binary_format unless --skip says otherwise (--skip '' runs it)
#   checks    the regression checks in tests/ombre/ (3.30 to 3.1 and Phase 2), against build/release/bin;
#             the 3.11 check needs the same Python packages as the functional mode
#   functional  upstream's Python RPC tests in tests/functional_tests: check_missing_rpc_methods.py, then
#             functional_tests_rpc.py, which starts 4 daemons and 6 wallets of build/release/bin on fixed
#             ports and runs its 18 tests in turn. They need the Python packages requests, psutil,
#             monotonic, pyzmq and deepdiff, and make_test_signature and cpu_power_test from build/tests.
#             Its peak memory is that of all its processes together. Daemon and wallet logs:
#             build/functional/tests/functional_tests/, kept when a test fails.
#
# Results: build/logs/<mode>-summary.txt (one line per test, with its time and peak memory) and
# build/logs/<mode>-failures.txt (the output of every test that did not pass).
# Exit code: 0 when every test passed, 1 when any did not, 130 after Ctrl+C.
#
# Run from the source folder:  python3.15 tests/ombre/run-tests.py <mode>   (or: uv run --python 3.15 ...)
import sys

if sys.version_info < (3, 15):
    sys.exit(f"run-tests.py needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")

import argparse, fnmatch, importlib.util, json, os, queue, re, shutil, signal, socket, subprocess, threading, time
from dataclasses import dataclass, field
from pathlib import Path

LOGS = Path("build/logs")
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")             # colour codes in the programs' log lines
WIDTH = 100                                         # longest start line
UNIT_SKIP = "DNSResolver.*:AddressFromURL.*"        # they need the internet and test Monero's DNS records
UNIT_HELPER = "test_notifier"                       # notify.works starts it from the folder of unit_tests
CORE_SKIP = "gen_block_invalid_binary_format"      # mines blocks for 30 minutes to 3 hours (upstream's note)
CTEST_LEAVE_OUT = "unit_tests|core_tests|functional|check_missing"   # run by other modes, or not ready
CHECKS_FOLDER = "tests/ombre"                       # the checks, beside this runner
CHECKS = ("commit-3.30-check.py", "commit-3.29-check.py", "commit-3.28-check.py", "commit-3.27-check.py",
          "commit-3.26-check.py", "commit-3.25-check.py", "commit-3.24-check.py", "commit-3.23-check.py",
          "commit-3.22-check.py", "commit-3.21-check.py", "commit-3.20-check.py", "commit-3.19-check.py",
          "commit-3.18-check.py", "commit-3.17-check.py", "commit-3.16-check.py", "commit-3.15-check.py",
          "commit-3.14-check.py", "commit-3.13-check.py", "commit-3.12c-check.py", "commit-3.12b-check.py",
          "commit-3.12a-check.py", "commit-3.11-check.py", "commit-3.10-check.py", "commit-3.9-check.py",
          "commit-3.8-check.py", "commit-3.7-check.py", "commit-3.6-check.py", "commit-3.5-check.py",
          "commit-3.4-check.py", "commit-3.3-check.py", "commit-3.2-check.py", "commit-3.1-check.py",
          "commit-2.5c-check.py", "commit-2.5b-check.py", "commit-2.5a-check.py", "commit-2.4-check.py",
          "commit-2.3b-check.py", "commit-2.3a-check.py", "commit-2.4-dns-probe.py")
STDBUF = ["stdbuf", "-oL", "-eL"] if shutil.which("stdbuf") else []   # line-buffered output from C++ programs
PASSED = ("PASS", "SKIP")


@dataclass(slots=True)
class Test:
    name: str                       # what selects the test: Suite.test, a core test, a CTest name, a script
    path: str                       # relative path of the file or folder that holds it
    status: str = ""                # PASS FAIL SKIP STALLED LIMIT CRASHED STOPPED NOT-RUN
    seconds: float = 0.0
    peak_mb: float | None = None
    output: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        return self.path if self.name == self.path else f"{self.path} {self.name}"


def start_line(label: str) -> str:
    stamp = time.strftime("%H:%M:%S")
    room = WIDTH - len(f"=== {stamp}  ===")
    if len(label) > room:
        label = "..." + label[len(label) - room + 3:]
    return f"=== {stamp} {label} ==="


def signal_group(pgid: int, sig: int) -> bool:
    try:
        os.killpg(pgid, sig)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def exit_status(rc: int) -> str:
    if rc < 0:
        try:
            return f"CRASHED({signal.Signals(-rc).name})"
        except ValueError:
            return f"CRASHED(signal {-rc})"
    return f"CRASHED(exit {rc})"


def scratch_home(mode: str) -> dict:
    """An environment whose HOME is a fresh, empty folder in build/, so the tests write nothing to ~."""
    home = Path("build/test-home") / mode
    shutil.rmtree(home, ignore_errors=True)
    home.mkdir(parents=True)
    return dict(os.environ, HOME=str(home.resolve()))


def globs_match(name: str, only: str, skip: str) -> bool:
    keep = not only or any(fnmatch.fnmatchcase(name, g) for g in only.split(":") if g)
    return keep and not any(fnmatch.fnmatchcase(name, g) for g in skip.split(":") if g)


class Runner:
    def __init__(self, mode: str, stall_min: float, limit_min: float, echo: bool, grace: float = 30.0):
        LOGS.mkdir(parents=True, exist_ok=True)
        self.mode, self.echo, self.grace = mode, echo, grace
        self.stall, self.limit = stall_min * 60, limit_min * 60
        self.log = open(LOGS / f"{mode}.txt", "w", encoding="utf-8", errors="replace")
        self.tests: list[Test] = []
        self.notes: list[str] = []
        self.begun = time.monotonic()
        self.test_started = self.last_output = self.begun
        self.pgid = 0                                   # process group of the running child
        self.peak = self.max_peak = 0.0                 # peak memory of the last child and of all, in MB

    # --- output -------------------------------------------------------------------------------
    def say(self, text: str, *, stamp: bool = True, show: bool = True) -> None:
        self.log.write(f"[{time.strftime('%H:%M:%S')}] {text}\n" if stamp else text + "\n")
        self.log.flush()
        if show:
            print(text, flush=True)

    def begin(self, test: Test) -> None:
        test.seconds = 0.0
        self.test_started = time.monotonic()
        self.say(start_line(test.label), stamp=False)

    def end(self, test: Test, status: str, seconds: float | None = None) -> None:
        test.status = status
        test.seconds = time.monotonic() - self.test_started if seconds is None else seconds
        peak = "" if test.peak_mb is None else f"  {test.peak_mb:,.0f} MB"
        self.say(f"    {status} {test.seconds:.2f} s{peak}")

    # --- one child process --------------------------------------------------------------------
    def child(self, cmd: list[str], on_line, env: dict | None = None) -> tuple[int, str, float]:
        """Runs cmd in its own session. Every output line is logged, then given to on_line.
        Returns (exit code, why it was killed: "" or STALLED or LIMIT, peak memory in MB)."""
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                env=env, start_new_session=True)
        self.pgid = proc.pid
        lines: queue.SimpleQueue = queue.SimpleQueue()

        def read() -> None:
            for raw in iter(proc.stdout.readline, b""):
                lines.put(raw)
            lines.put(None)

        threading.Thread(target=read, daemon=True).start()
        self.last_output = self.test_started = time.monotonic()
        why, killed_at, exited_at = "", 0.0, 0.0
        while True:
            try:
                raw = lines.get(timeout=1)
            except queue.Empty:
                now = time.monotonic()
                if not why:
                    if now - self.last_output > self.stall:
                        why = "STALLED"
                    elif now - self.test_started > self.limit:
                        why = "LIMIT"
                    if why:
                        killed_at = now
                        self.say(f"    no output for {now - self.last_output:.0f} s" if why == "STALLED"
                                 else f"    running for {now - self.test_started:.0f} s", show=False)
                        signal_group(proc.pid, signal.SIGTERM)
                elif now - killed_at > self.grace:
                    signal_group(proc.pid, signal.SIGKILL)
                    if now - killed_at > self.grace + 10:
                        break                       # a process outside the group still holds the pipe
                if self.reap(proc):                 # exited, yet something it started keeps the pipe open
                    exited_at = exited_at or now
                    if now - exited_at > 5:
                        signal_group(proc.pid, signal.SIGKILL)
                        if now - exited_at > 10:
                            break
                continue
            if raw is None:
                break
            self.last_output = time.monotonic()
            text = ANSI.sub("", raw.decode("utf-8", "replace")).rstrip("\r\n")
            self.say(text, show=self.echo)
            on_line(text)
        deadline = time.monotonic() + self.grace
        while not self.reap(proc):
            if time.monotonic() > deadline:
                signal_group(proc.pid, signal.SIGKILL)
            time.sleep(0.1)
        peak = self.peak
        if signal_group(proc.pid, 0):              # the child is gone, but something it started is not
            self.notes.append(f"{' '.join(map(str, cmd))[:80]}: left processes running; they were stopped")
            self.say("    left processes running; stopping them", show=True)
            signal_group(proc.pid, signal.SIGTERM)
            time.sleep(2)
            signal_group(proc.pid, signal.SIGKILL)
        self.pgid = 0
        return proc.returncode, why, peak

    def reap(self, proc: subprocess.Popen) -> bool:
        """Collects the exit code and peak memory of proc once it has ended; True when it has."""
        if proc.returncode is not None:
            return True
        pid, status, usage = os.wait4(proc.pid, os.WNOHANG)
        if not pid:
            return False
        proc.returncode = os.waitstatus_to_exitcode(status)
        self.peak = usage.ru_maxrss / 1024             # kB -> MB; includes the processes it waited for
        self.max_peak = max(self.max_peak, self.peak)
        return True

    def stop_child(self) -> None:
        if self.pgid:
            signal_group(self.pgid, signal.SIGTERM)
            time.sleep(2)
            signal_group(self.pgid, signal.SIGKILL)

    # --- results -------------------------------------------------------------------------------
    def report(self) -> int:
        for t in self.tests:
            if not t.status:
                t.status = "NOT-RUN"
        bad = [t for t in self.tests if t.status not in PASSED]
        counts: dict[str, int] = {}
        for t in self.tests:
            key = t.status.split("(")[0]
            counts[key] = counts.get(key, 0) + 1
        took = time.monotonic() - self.begun
        total = (f"TOTAL {len(self.tests)} tests: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items()))
                 + f"; {int(took // 60)} min {int(took % 60)} s; peak memory {self.max_peak:,.0f} MB")
        with open(LOGS / f"{self.mode}-summary.txt", "w", encoding="utf-8") as f:
            for t in self.tests:
                peak = "" if t.peak_mb is None else f"{t.peak_mb:7,.0f} MB"
                f.write(f"{t.status:<18} {t.seconds:9.2f} s {peak:>10}  {t.label}\n")
            for note in self.notes:
                f.write(f"NOTE {note}\n")
            f.write(total + "\n")
        with open(LOGS / f"{self.mode}-failures.txt", "w", encoding="utf-8") as f:
            for t in bad:
                f.write(f"=== {t.status} {t.label} ===\n")
                f.write("\n".join(t.output[-200:]) + "\n\n")   # the last 200 lines of each
        self.say("")
        for note in self.notes:
            self.say(f"NOTE {note}")
        for t in bad:
            self.say(f"{t.status:<18} {t.label}")
        self.say(total)
        self.say(f"Logs: {LOGS}/{self.mode}.txt, {LOGS}/{self.mode}-summary.txt, {LOGS}/{self.mode}-failures.txt")
        self.log.close()
        return 0 if not bad else 1


# --- unit_tests (GoogleTest) ---------------------------------------------------------------------
GT_RUN = re.compile(r"\[ RUN      \] (\S+)")
GT_END = re.compile(r"\[ +(OK|FAILED|SKIPPED) +\] (\S+?)(?:, where .*)? \((\d+) ms\)\s*$")
GT_MACRO = re.compile(r"^\s*(?:TYPED_TEST_P|TYPED_TEST|TEST_P|TEST_F|TEST)\s*\(\s*(\w+)\s*,\s*(\w+)\s*\)", re.M)
# the suite alone, also where a macro builds the test name: TEST(parse_amount, handles_pos_ ## str)
GT_SUITE = re.compile(r"^\s*(?:TYPED_TEST_P|TYPED_TEST|TEST_P|TEST_F|TEST)\s*\(\s*(\w+)\s*,", re.M)


def gtest_files(folder: Path) -> tuple[dict, dict]:
    exact, by_suite = {}, {}
    for f in sorted(folder.glob("*.cpp")):
        text = f.read_text(errors="replace")
        for suite, name in GT_MACRO.findall(text):
            exact.setdefault((suite, name), str(f))
        for suite in GT_SUITE.findall(text):
            by_suite.setdefault(suite, str(f))
    return exact, by_suite


def gtest_file(full: str, exact: dict, by_suite: dict, default: str) -> str:
    suite, _, name = full.partition(".")
    parts, base = suite.split("/"), name.split("/")[0]    # Prefix/Suite/0.test/1 -> Suite, test
    for s in parts:
        if (s, base) in exact:
            return exact[(s, base)]
    for s in parts:
        if s in by_suite:
            return by_suite[s]
    return default


def gtest_list(binary: Path, data_dir: str, flt: str, env: dict) -> list[str]:
    out = subprocess.run([binary, "--data-dir", data_dir, "--gtest_list_tests", f"--gtest_filter={flt}"],
                         capture_output=True, text=True, errors="replace", timeout=300, env=env).stdout
    names, suite = [], None
    for line in out.splitlines():
        text = line.split("#")[0].rstrip()
        if not text:
            continue
        if not line[0].isspace():
            suite = text[:-1] if text.endswith(".") else None
        elif suite:
            names.append(f"{suite}.{text.strip()}")
    return names


def gtest_filter(names: list[str], everything: dict[str, list[str]], skip: str) -> str:
    """A filter that selects exactly `names`, written per suite where a whole suite is left."""
    left: dict[str, list[str]] = {}
    for n in names:
        suite, _, test = n.partition(".")
        left.setdefault(suite, []).append(test)
    parts = []
    for suite, tests in left.items():
        parts += [f"{suite}.*"] if len(tests) == len(everything[suite]) else [f"{suite}.{t}" for t in tests]
    return ":".join(parts) + (f"-{skip}" if skip else "")


def run_unit(args) -> int:
    binary = Path(args.build) / "tests/unit_tests/unit_tests"
    if not binary.is_file():
        sys.exit(f"{binary} not found: build it first")
    skip = args.skip if args.skip is not None else UNIT_SKIP
    notifier = binary.with_name(UNIT_HELPER)
    if not notifier.is_file() and globs_match("notify.works", args.only or "", skip):
        sys.exit(f"{notifier} not found: the unit test notify.works starts it. Build it: "
                 f"make -C {args.build} {UNIT_HELPER}")
    base_filter = (args.only or "*") + (f"-{skip}" if skip else "")
    data_dir = args.data_dir
    if data_dir is None:                  # some wallet tests write into the data folder: give them a copy
        data_dir = "build/unit-tests-data"
        shutil.rmtree(data_dir, ignore_errors=True)
        shutil.copytree("tests/data", data_dir, symlinks=True)
    env = scratch_home("unit-tests")
    names = gtest_list(binary, data_dir, base_filter, env)
    if not names:
        sys.exit(f"{binary} --gtest_list_tests listed no tests")
    exact, by_suite = gtest_files(Path("tests/unit_tests"))
    r = Runner("unit-tests", args.stall, args.limit, args.echo)
    disabled = [n for n in names if any(p.startswith("DISABLED_") for p in re.split(r"[./]", n))]
    if disabled:
        r.notes.append(f"{len(disabled)} disabled tests are not run")
    tests = [Test(n, gtest_file(n, exact, by_suite, "tests/unit_tests")) for n in names if n not in disabled]
    r.tests = tests
    by_name = {t.name: t for t in tests}
    everything: dict[str, list[str]] = {}
    for t in tests:
        everything.setdefault(t.name.partition(".")[0], []).append(t.name)
    r.say(f"{len(tests)} tests from {binary}; stall {args.stall:g} min, limit {args.limit:g} min per test", stamp=False)
    pending, flt, rounds = tests, base_filter, 0
    current: list[Test | None] = [None]
    try:
        while pending and rounds <= len(tests):
            rounds += 1
            current[0] = None
            started_any = [False]

            def on_line(text: str) -> None:
                if m := GT_RUN.search(text):
                    if current[0] is not None:          # its result line never came
                        r.end(current[0], "NO-RESULT")
                    t = by_name.get(m[1])
                    if t is None:                      # a test the listing did not show
                        t = Test(m[1], gtest_file(m[1], exact, by_suite, "tests/unit_tests"))
                        tests.append(t)
                        by_name[t.name] = t
                    current[0] = t
                    started_any[0] = True
                    r.begin(t)
                    t.output.append(text)
                elif (m := GT_END.search(text)) and current[0] is not None and m[2] == current[0].name:
                    t = current[0]
                    t.output.append(text)
                    r.end(t, {"OK": "PASS", "FAILED": "FAIL", "SKIPPED": "SKIP"}[m[1]], int(m[3]) / 1000)
                    current[0] = None
                elif current[0] is not None:
                    current[0].output.append(text)

            rc, why, peak = r.child([*STDBUF, str(binary), "--data-dir", data_dir, "--gtest_color=no",
                                     f"--gtest_filter={flt}"], on_line, env)
            t = current[0]
            if t is not None:                          # it stopped in the middle of a test
                r.end(t, why or exit_status(rc))
            pending = [t for t in tests if not t.status]
            if not pending:
                if t is None and why:
                    r.notes.append(f"unit_tests hung after its last test ({why}); it was stopped")
                elif t is None and rc not in (0, 1):
                    r.notes.append(f"unit_tests ended with {exit_status(rc)} after its last test")
                break
            if not started_any[0]:
                r.notes.append(f"unit_tests {why or exit_status(rc)} before it ran a test; nothing more was run")
                break
            if t is None:
                if not why and rc in (0, 1):
                    r.notes.append(f"unit_tests finished without running {len(pending)} listed tests")
                    break
                first = pending[0]                     # it stopped between two tests: blame the next one
                r.begin(first)
                r.end(first, (why or exit_status(rc)) + "-BEFORE-START", 0.0)
                pending = pending[1:]
            if pending:
                r.say(f"    starting unit_tests again with the {len(pending)} tests that are left", stamp=False)
                flt = gtest_filter([p.name for p in pending], everything, skip)
    except KeyboardInterrupt:
        r.stop_child()
        if current[0] is not None and not current[0].status:
            r.end(current[0], "STOPPED")
        r.notes.append("stopped with Ctrl+C")
        r.report()
        return 130
    r.notes.append(f"unit_tests peak memory {r.max_peak:,.0f} MB")
    return r.report()


# --- per-test modes: core_tests, CTest, checks ---------------------------------------------------
PORT_BUSY = re.compile(r"no RPC answer on port (\d+)")


def run_each(r: Runner, tests: list[Test], command, judge, env: dict | None = None, before=None,
             retry_busy_port: bool = False, finish=None) -> int:
    r.tests = tests
    current: Test | None = None
    try:
        for t in tests:
            current = t
            if before is not None and not before(t):
                continue
            r.begin(t)
            rc, why, peak = r.child(command(t), t.output.append, env)
            t.peak_mb = peak
            r.end(t, why or judge(rc, t))
            busy = PORT_BUSY.search("\n".join(t.output)) if retry_busy_port and t.status == "FAIL" else None
            if busy:                    # the check before still held the port; Linux frees it within 60 s
                r.say(f"    no RPC answer on port {busy[1]}; running it again in 60 s")
                t.status = ""                       # Ctrl+C during the wait marks it STOPPED
                time.sleep(60)
                t.output.clear()
                r.begin(t)
                rc, why, peak = r.child(command(t), t.output.append, env)
                t.peak_mb = peak
                r.end(t, why or judge(rc, t))
                r.notes.append(f"{t.label} ran twice: the first run had no RPC answer on port {busy[1]} "
                               f"(the check before may still have held it); second run: {t.status}")
            current = None
    except KeyboardInterrupt:
        r.stop_child()
        if current is not None and not current.status:
            r.end(current, "STOPPED")
        r.notes.append("stopped with Ctrl+C")
        r.report()
        return 130
    if finish is not None:
        finish()
    return r.report()


CORE_NAME = re.compile(r"[A-Za-z_]\w*(?:<[\w, ]*>)?")
CLASS_DECL = re.compile(r"^\s*(?:template\s*<[^>]*>\s*)?(?:struct|class)\s+(\w+)\b(?!\s*;)", re.M)


def run_core(args) -> int:
    binary = Path(args.build) / "tests/core_tests/core_tests"
    if not binary.is_file():
        sys.exit(f"{binary} not found: build it first")
    out = subprocess.run([binary, "--list_tests"], capture_output=True, text=True, errors="replace",
                         timeout=300).stdout
    names = [s for s in (line.strip() for line in out.splitlines()) if CORE_NAME.fullmatch(s)]
    skip = args.skip if args.skip is not None else CORE_SKIP
    names = [n for n in names if globs_match(n, args.only or "", skip)]
    if not names:
        sys.exit(f"{binary} --list_tests listed no tests")
    where = {}
    for f in sorted(Path("tests/core_tests").glob("*.h")):
        for cls in CLASS_DECL.findall(f.read_text(errors="replace")):
            where.setdefault(cls, str(f))
    tests = [Test(n, where.get(n.split("<")[0], "tests/core_tests")) for n in names]
    r = Runner("core-tests", args.stall, args.limit, args.echo)
    r.say(f"{len(tests)} tests from {binary}; stall {args.stall:g} min, limit {args.limit:g} min per test", stamp=False)
    glob_safe = lambda n: re.sub(r"([*?\\])", r"\\\1", n)
    return run_each(r, tests,
                    lambda t: [*STDBUF, str(binary), "--generate_and_play_test_data", f"--filter={glob_safe(t.name)}"],
                    core_result, scratch_home("core-tests"))


def core_result(rc: int, t: Test) -> str:
    # core_tests ends 0 also when its filter matched no test, so a pass needs the test's own success line
    if rc not in (0, 1):
        return exit_status(rc)
    if any(f"#TEST# Succeeded {t.name}" in line for line in t.output):
        return "PASS" if rc == 0 else "FAIL"
    return "FAIL" if any(f"#TEST# Failed {t.name}" in line for line in t.output) else "NOT-RUN(filter)"


def run_ctest(args) -> int:
    folder = args.build
    listing = subprocess.run(["ctest", "--test-dir", folder, "--show-only=json-v1", "-E", CTEST_LEAVE_OUT],
                             capture_output=True, text=True, timeout=120)
    if listing.returncode != 0:
        sys.exit(f"ctest could not list the tests in {folder}:\n{listing.stderr.strip()}")
    info = json.loads(listing.stdout)
    graph = info.get("backtraceGraph", {})
    tests = []
    for item in info.get("tests", []):
        path = "tests"
        if "backtrace" in item:
            src = Path(graph["files"][graph["nodes"][item["backtrace"]]["file"]])
            path = os.path.relpath(src.parent) if src.is_absolute() else str(src.parent)
        if globs_match(item["name"], args.only or "", args.skip or ""):
            tests.append(Test(item["name"], path))
    if not tests:
        sys.exit(f"ctest listed no tests in {folder}")
    r = Runner("ctest", args.stall, args.limit, args.echo)
    r.say(f"{len(tests)} CTest tests from {folder}; stall {args.stall:g} min, limit {args.limit:g} min per test",
          stamp=False)
    exact = lambda n: "^" + re.sub(r"([][.^$*+?(){}|\\])", r"\\\1", n) + "$"
    return run_each(r, tests,
                    lambda t: ["ctest", "--test-dir", folder, "-R", exact(t.name), "--no-tests=error",
                               "--output-on-failure"],
                    lambda rc, t: "PASS" if rc == 0 else "FAIL", scratch_home("ctest"))


def ombre_processes() -> list[str]:
    found = subprocess.run(["pgrep", "-a", "ombred|ombre-wallet"], capture_output=True, text=True).stdout
    return found.splitlines()


def run_checks(args) -> int:
    if running := ombre_processes():
        sys.exit("Stop these first; the checks use fixed ports:\n  " + "\n  ".join(running))
    scripts = [f"{CHECKS_FOLDER}/{c}" for c in CHECKS if globs_match(c, args.only or "", args.skip or "")]
    if f"{CHECKS_FOLDER}/commit-3.11-check.py" in scripts and (missing := missing_packages()):
        sys.exit(f"{sys.executable} lacks the Python packages {', '.join(missing)}, which the 3.11 check needs: "
                 "run the checks with the python3.15 of the environment that has them, or leave that check out "
                 "with --skip 'commit-3.11*'")
    tests = [Test(s, s) for s in scripts]
    r = Runner("checks", args.stall, args.limit, True)
    r.say(f"{len(tests)} check scripts against {args.bin}; stall {args.stall:g} min, limit {args.limit:g} min each",
          stamp=False)

    def present(t: Test) -> bool:
        if Path(t.name).is_file():
            return True
        r.begin(t)
        r.end(t, "MISSING", 0.0)
        return False

    env = dict(scratch_home("checks"), PYTHONUNBUFFERED="1", PYTHONDONTWRITEBYTECODE="1")
    home = Path(env["HOME"])

    def leftovers() -> None:                # a check should write only into its own temporary folder
        if left := sorted(p.name for p in home.iterdir()):
            r.notes.append(f"the checks wrote into their home folder {home}: {', '.join(left)}")

    return run_each(r, tests, lambda t: [sys.executable, t.name, args.bin],
                    lambda rc, t: "PASS" if rc == 0 else "FAIL", env, before=present, retry_busy_port=True,
                    finish=leftovers)


# --- functional: upstream's Python RPC tests -----------------------------------------------------
FUNCTIONAL = Path("tests/functional_tests")
F_PACKAGES = {"requests": "requests", "psutil": "psutil", "monotonic": "monotonic", "zmq": "pyzmq",
              "deepdiff": "deepdiff"}                                   # module: the package that has it
F_HELPERS = ("make_test_signature", "cpu_power_test")                  # programs some tests start


def missing_packages() -> list[str]:
    return [pkg for mod, pkg in F_PACKAGES.items() if importlib.util.find_spec(mod) is None]


# functional_tests_rpc.py's fixed ports: wallets, then the 4 daemons' RPC, P2P, ZMQ RPC and ZMQ pub
F_PORTS = [*range(18090, 18096), *range(18180, 18184), *range(18280, 18284), *range(18380, 18384),
           *range(18480, 18484)]
F_STARTED = re.compile(r"^\[TEST STARTED\] (\w+)$")
F_ENDED = re.compile(r"^\[TEST (PASSED|FAILED)\] (\w+)$")
PAGE = os.sysconf("SC_PAGE_SIZE")


def port_taken(port: int) -> bool:
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("0.0.0.0", port))
        except OSError:
            return True
    return False


def group_mb(pgid: int) -> float:
    """Resident memory of all the processes of a process group, in MB."""
    total = 0
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/stat") as f:
                stat = f.read()
            fields = stat[stat.rindex(")") + 2:].split()      # after the name: state ppid pgrp ...
            if int(fields[2]) == pgid:
                total += int(fields[21]) * PAGE                 # rss, in pages
        except (OSError, ValueError, IndexError):
            continue
    return total / 2**20


def run_functional(args) -> int:
    if missing := missing_packages():
        sys.exit(f"{sys.executable} lacks the Python packages {', '.join(missing)}: install them into the "
                 "environment of python3.15, as the others")
    if running := ombre_processes():
        sys.exit("Stop these first; the functional tests use fixed ports:\n  " + "\n  ".join(running))
    if taken := [p for p in F_PORTS if port_taken(p)]:
        sys.exit(f"These ports are in use; the functional tests need them: {', '.join(map(str, taken))}")
    helpers = [Path(args.build) / "tests/functional_tests" / h for h in F_HELPERS]
    if absent := [str(h) for h in helpers if not h.is_file()]:
        sys.exit(f"Not found: {', '.join(absent)}. Build them: make -C {args.build} {' '.join(F_HELPERS)}")
    programs = [Path(args.bin) / p for p in ("ombred", "ombre-wallet-rpc")]
    if absent := [str(p) for p in programs if not p.is_file()]:
        sys.exit(f"Not found: {', '.join(absent)}")
    launcher = FUNCTIONAL / "functional_tests_rpc.py"
    listed = re.search(r"^DEFAULT_TESTS = \[(.*)\]$", launcher.read_text(), re.M)
    names = ["check_missing_rpc_methods", *re.findall(r"'(\w+)'", listed[1] if listed else "")]
    names = [n for n in names if globs_match(n, args.only or "", args.skip or "")]
    if not names:
        sys.exit("No functional test matches --only and --skip")
    # the layout functional_tests_rpc.py expects of a build folder: bin/ and tests/functional_tests/
    work = Path("build/functional")
    shutil.rmtree(work, ignore_errors=True)
    (work / "tests/functional_tests").mkdir(parents=True)
    (work / "functional-tests-directory").mkdir()
    (work / "bin").symlink_to(Path(args.bin).resolve())
    for h in helpers:
        (work / "tests/functional_tests" / h.name).symlink_to(h.resolve())
    tests = [Test(n, str(FUNCTIONAL)) for n in names]
    by_name = {t.name: t for t in tests}
    r = Runner("functional", args.stall, args.limit, args.echo)
    r.tests = tests
    r.say(f"{len(tests)} functional tests against {args.bin}; stall {args.stall:g} min, limit {args.limit:g} min "
          "per test", stamp=False)
    # MINING_NO_MEASUREMENT: mining.py's fixed timeouts, 600 s for RandomX's first block and 300 s for each next
    # one. Without it, it measures the CPU and allows 60 * (time to compute pi) / cores, 17 s on a 2-core
    # machine where RandomX needed 58 s to build its 2 GB dataset before the first block.
    env = dict(scratch_home("functional"), PYTHONUNBUFFERED="1", PYTHONDONTWRITEBYTECODE="1", MINING_NO_MEASUREMENT="1")
    current: list[Test | None] = [None]
    outside: list[str] = []                         # the launcher's own lines, between the tests
    peak = [0.0]                                    # of the running test, all its processes together
    sampling = [True]

    def sample() -> None:
        while sampling[0]:
            if r.pgid:
                mb = group_mb(r.pgid)
                peak[0] = max(peak[0], mb)
                r.max_peak = max(r.max_peak, mb)
            time.sleep(1)

    def on_line(text: str) -> None:
        if (m := F_STARTED.match(text)) and m[1] in by_name:
            current[0] = by_name[m[1]]
            peak[0] = 0.0
            r.begin(current[0])
            current[0].output.append(text)
        elif (m := F_ENDED.match(text)) and current[0] is not None and m[2] == current[0].name:
            t, current[0] = current[0], None
            t.output.append(text)
            t.peak_mb = max(peak[0], group_mb(r.pgid))     # a sample now too: short tests end between samples
            r.end(t, "PASS" if m[1] == "PASSED" else "FAIL")
        elif current[0] is not None:
            current[0].output.append(text)
        elif text.strip():
            outside.append(text.strip())

    threading.Thread(target=sample, daemon=True).start()
    try:
        if "check_missing_rpc_methods" in by_name:
            t = by_name["check_missing_rpc_methods"]
            peak[0] = 0.0
            r.begin(t)
            rc, why, mb = r.child([sys.executable, str(FUNCTIONAL / "check_missing_rpc_methods.py"), "."],
                                  t.output.append, env)
            t.peak_mb = max(peak[0], mb)                 # it may end before the first sample
            r.end(t, why or ("PASS" if rc == 0 else "FAIL"))
        def launch(names: list[str]) -> None:
            shutil.rmtree(work / "functional-tests-directory", ignore_errors=True)
            (work / "functional-tests-directory").mkdir()      # fresh daemon data and wallet folders
            outside.clear()
            rc, why, _ = r.child([sys.executable, str(launcher), sys.executable, str(FUNCTIONAL.resolve()),
                                  str(work.resolve()), *names], on_line, env)
            if (t := current[0]) is not None:              # stopped in the middle of a test
                current[0] = None
                t.peak_mb = peak[0]
                r.end(t, why or exit_status(rc))
            elif why:
                r.notes.append(f"functional_tests_rpc.py was stopped ({why}) after its last test")
            if any(not by_name[n].status for n in names):  # it ended before some tests: say what it said
                r.notes.append("functional_tests_rpc.py: " + " / ".join(outside[-3:])[:300])

        rest = [t.name for t in tests if t.name != "check_missing_rpc_methods"]
        if rest:
            launch(rest)
        # A test that failed runs once more, alone, with fresh servers: upstream's tests race the daemon, e.g.
        # transfer.py mines a block 5 ms after a transfer, while the transaction may still wait for its
        # Dandelion++ relay, which a block does not take yet.
        for t in [t for t in tests if t.status == "FAIL" and t.name in rest]:
            t.status = ""
            t.output.clear()
            r.say(f"    {t.name} failed; running it again, alone, with fresh servers")
            launch([t.name])
            if not t.status:
                t.status = "NOT-RUN"
            r.notes.append(f"{t.name} failed, then ran again alone: {t.status}. The first run's output is in "
                           f"{LOGS}/functional.txt")
    except KeyboardInterrupt:
        sampling[0] = False
        r.stop_child()
        if current[0] is not None and not current[0].status:
            r.end(current[0], "STOPPED")
        r.notes.append("stopped with Ctrl+C")
        r.report()
        return 130
    sampling[0] = False
    if all(t.status in PASSED for t in tests):
        shutil.rmtree(work, ignore_errors=True)
    else:
        r.notes.append(f"daemon and wallet logs kept in {work}/tests/functional_tests")
    return r.report()


# --- selftest ------------------------------------------------------------------------------------
def run_selftest(args) -> int:
    py = sys.executable
    cases = [
        ("selftest/pass.py", "print('one'); print('two')", "PASS"),
        ("selftest/fail.py", "print('about to fail'); raise SystemExit(1)", "FAIL"),
        ("selftest/hang.py", "import time; print('before the hang', flush=True); time.sleep(120)", "STALLED"),
        ("selftest/ignores-sigterm.py",
         "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print('stubborn', flush=True); "
         "time.sleep(120)", "STALLED"),
        ("selftest/leaves-a-process.py",
         "import subprocess, sys; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'], "
         "stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); print('started a process')", "PASS"),
        ("selftest/no-newline.py", "import sys, time; sys.stdout.write('half a line'); sys.stdout.flush(); "
         "time.sleep(120)", "STALLED"),
    ]
    r = Runner("selftest", 2 / 60, 1, False, grace=2.0)
    r.say("Six small programs; they are meant to end PASS, FAIL, STALLED, STALLED, PASS, STALLED.", stamp=False)
    tests = [Test(name, name) for name, _, _ in cases]
    code = {name: src for name, src, _ in cases}
    run_each(r, tests, lambda t: [py, "-c", code[t.name]], lambda rc, t: "PASS" if rc == 0 else "FAIL")
    problems = [f"{t.name}: {t.status}, expected {want}" for t, (_, _, want) in zip(tests, cases) if t.status != want]
    log = (LOGS / "selftest.txt").read_text()
    for text in ("before the hang", "stubborn", "half a line"):
        if text not in log:
            problems.append(f"the line {text!r} is missing from {LOGS}/selftest.txt")
    if not any("left processes running" in n for n in r.notes):
        problems.append("the process left behind by leaves-a-process.py was not noticed")
    if subprocess.run(["pgrep", "-f", r"time\.sleep\(120\)"], capture_output=True).returncode == 0:
        problems.append("a selftest process is still running")
    lengths = [len(line) for line in log.splitlines() if line.startswith("=== ")]
    if not lengths or max(lengths) > WIDTH:
        problems.append(f"a start line is longer than {WIDTH} characters")
    long_label = "tests/unit_tests/" + "x" * 150 + ".cpp Suite.test"
    if len(start_line(long_label)) != WIDTH or not start_line(long_label).endswith("Suite.test ==="):
        problems.append("long start lines are not cut to 100 characters")
    print()
    print("\n".join(problems) if problems else "SELFTEST PASSED: start lines, logging, hang detection and cleanup work")
    return 1 if problems else 0


def main() -> int:
    p = argparse.ArgumentParser(description="Runs Ombre's tests with a start line per test and hang detection.")
    p.add_argument("mode", choices=["selftest", "unit", "ctest", "core", "checks", "functional"])
    p.add_argument("--build", default="build/tests", help="test build folder (default build/tests)")
    p.add_argument("--bin", default="build/release/bin", help="programs for the checks and the functional tests "
                   "(default build/release/bin)")
    p.add_argument("--data-dir", help="unit_tests data folder (default: a fresh copy of tests/data in "
                   "build/unit-tests-data)")
    p.add_argument("--only", help="run only tests matching these globs, separated by ':'")
    p.add_argument("--skip", help=f"leave out tests matching these globs, separated by ':' (unit default {UNIT_SKIP}; "
                   f"core default {CORE_SKIP})")
    p.add_argument("--stall", type=float, help="minutes without output before a test is stopped "
                   "(unit 3, functional 15, others 10)")
    p.add_argument("--limit", type=float, default=120, help="minutes one test may run (120)")
    p.add_argument("--echo", action="store_true", help="also show every output line on the screen")
    args = p.parse_args()
    if args.stall is None:                # the slowest unit test takes seconds, CTest's 2+ min; mining.py may wait
        args.stall = {"unit": 3, "functional": 15}.get(args.mode, 10)     # 10 min in silence for RandomX
    if args.mode != "selftest" and not Path("src/cryptonote_config.h").is_file():
        sys.exit("Run this from the Ombre source folder.")
    return {"selftest": run_selftest, "unit": run_unit, "ctest": run_ctest, "core": run_core,
            "checks": run_checks, "functional": run_functional}[args.mode](args)


if __name__ == "__main__":
    sys.exit(main())
