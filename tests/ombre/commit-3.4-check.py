#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.4 check, version 3 (it counts node_server's tests in the source, where version 2 expected three: commit
# 3.14 brought five more with Monero v0.18.5.5's fixes; version 2: when it stops unit_tests for running too long,
# it keeps what unit_tests printed on both of its streams, where version 1 kept only standard output). Standard
# library only; needs Python 3.15 or newer, on Linux.
# node_server.race_condition listened on 127.0.0.1:48080. Linux also gives port 48080 to outgoing connections (its
# local port range is 32768-60999), and after an earlier test closes such a connection, 127.0.0.1:48080 stays taken
# for 60 s. The test then could not listen, its connect failed, and unit_tests aborted ("terminate called without
# an active exception"). Commit 3.4 makes the test listen and connect on 127.0.0.2, as bind_same_p2p_port in the
# same file already does for the same reason: no connection starts from 127.0.0.2, so no earlier test can take
# that address's ports.
# The check reads the test, takes 127.0.0.1:48080 itself while the test runs, and runs node_server's tests ten
# times in one run, with the unit_tests program in build/tests and its own home and data folders in a temporary
# folder.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.4-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.4-check.py build/release/bin)
# The argument is the folder of the release programs, as for every check; this check does not need them.
# --unit-tests PATH runs another unit_tests program.
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import argparse, errno, os, re, shutil, socket, subprocess, tempfile, time

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs (not used by this check)")
p.add_argument("--unit-tests", default="build/tests/tests/unit_tests/unit_tests")
args = p.parse_args()
UNIT = os.path.abspath(args.unit_tests)
NODE = "tests/unit_tests/node_server.cpp"
if not os.path.isfile(NODE):
    sys.exit(f"{NODE} not found: run this from the Ombre source folder")
PORT = 48080
STATES = {"01": "connected", "06": "TIME_WAIT", "08": "CLOSE_WAIT", "0A": "listening"}
REPEAT = 10
TMP = tempfile.mkdtemp(prefix="ombre-3.4-")
results = []

def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))

def body(text, test):
    """The source of one test: from its TEST( line to the next TEST( line or the end of the file."""
    m = re.search(rf"^TEST\({re.escape(test)}\)(.*?)(?=^TEST\(|\Z)", text, re.S | re.M)
    return m[1] if m else ""

def port_states():
    """The states of the TCP sockets whose local address is 127.0.0.1:48080, from Linux's /proc/net/tcp."""
    key = f"0100007F:{PORT:04X}"
    rows = [line.split() for line in open("/proc/net/tcp").read().splitlines()[1:]]
    return [STATES.get(row[3], row[3]) for row in rows if row[1] == key]

def take_port():
    """Takes 127.0.0.1:48080 the way a closed connection in TIME_WAIT does: bound, so no other socket can bind it,
    and not listening, so a connection to it is refused. Returns (the socket, how the port is taken); the socket is
    None when something else holds the port already."""
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", PORT))
        return s, "bound by this check"
    except OSError as e:
        s.close()
        if e.errno == errno.EADDRINUSE:
            return None, "already taken: " + (", ".join(port_states()) or "by a bound socket")
        raise

def run(flt, repeat=1):
    """Runs unit_tests with a filter, with its own home and data folders; returns (exit code, tests passed, tests
    failed, seconds); exit code None when it was still running after 120 s and was stopped."""
    t0 = time.monotonic()
    cmd = [UNIT, "--data-dir", f"{TMP}/data", "--gtest_color=no", f"--gtest_filter={flt}"]
    if repeat > 1:
        cmd.append(f"--gtest_repeat={repeat}")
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
    if "terminate called" in out:
        failed.append("aborted: " + re.search(r"terminate called[^\n]*", out)[0])
    return rc, passed, failed, time.monotonic() - t0

try:
    # 1. The program and the test file
    built = os.path.getmtime(UNIT) if os.path.isfile(UNIT) else 0
    check("unit_tests is built, after the last change to node_server.cpp", built > os.path.getmtime(NODE),
          UNIT if built else f"{UNIT} not found")

    race = re.sub(r"//[^\n]*", "", body(open(NODE).read(), "node_server, race_condition"))     # code only
    want = ['make_address("127.0.0.2"), 48080', '"--p2p-bind-ip=127.0.0.2"', '"--p2p-bind-port=48080"',
            '"--add-exclusive-node=127.0.0.2:48080"']
    missing = [w for w in want if w not in race]
    check("source: race_condition listens and connects on 127.0.0.2:48080, and no longer uses 127.0.0.1",
          race != "" and not missing and "127.0.0.1" not in race,
          (f"missing: {', '.join(missing)}; " if missing else "") + f"127.0.0.1 in the code: {'127.0.0.1' in race}")

    # 2. The tests
    if built:
        os.makedirs(f"{TMP}/home")
        os.makedirs(f"{TMP}/data")
        held, how = take_port()
        try:
            rc, n, failed, dt = run("node_server.race_condition")
        finally:
            if held is not None:
                held.close()
        check("race_condition passes while 127.0.0.1:48080 is taken; before 3.4 unit_tests aborted then",
              rc == 0 and n == 1 and not failed,
              f"127.0.0.1:48080 {how}; exit {rc}, {n} passed" + (f", failed {failed}" if failed else ""))
        suite = re.findall(r"^TEST\(node_server, (\w+)\)", open(NODE).read(), re.M)
        rc, n, failed, dt = run("node_server.*", repeat=REPEAT)
        check(f"node_server's {len(suite)} tests pass {REPEAT} times in a row in one run: bind_same_p2p_port and "
              "race_condition both listen on 127.0.0.2:48080, one after the other",
              rc == 0 and {"bind_same_p2p_port", "race_condition"} <= set(suite) and n == len(suite) * REPEAT
              and not failed,
              f"exit {rc}, {n} of {len(suite) * REPEAT} passed in {dt:.1f} s"
              + (f", failed {failed}" if failed else ""))
except Exception as e:
    check("test run completed", False, f"{type(e).__name__}: {e}")

passed = sum(results)
if passed != len(results):
    print(f"\n{len(results) - passed} of {len(results)} checks FAILED. Logs kept in {TMP}")
    sys.exit(1)
shutil.rmtree(TMP)
print(f"\nALL {passed} CHECKS PASSED")
