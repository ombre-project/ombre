#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.1 check. Standard library only; needs Python 3.15 or newer.
# The daemon's `version` command prints the daemon's version only if it passes is_version_string_valid(). That
# function expected Monero's four-number versions (0.18.5.4), so for Ombre's 2.0.0 the command printed "The daemon
# software version is not available." Commit 3.1 makes it accept three numbers, with the same optional suffix.
# The check runs a testnet daemon in a temporary folder (offline, RPC port 29744) and asks it for its version, as
# `ombred version` does from a second terminal, and checks the source of the validator and its unit test.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.1-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.1-check.py build/release/bin)
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import json, os, re, shutil, subprocess, tempfile, time, urllib.request

BIN = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "build/release/bin")
if not os.path.exists("src/rpc/rpc_version_str.cpp"):
    sys.exit("src/rpc/rpc_version_str.cpp not found: run this from the Ombre source folder")
VERSION = re.search(r'#define DEF_MONERO_VERSION "([^"]+)"', open("src/version.cpp.in").read())[1]
PORT = 29744                                              # testnet RPC port
ENV = {**os.environ, "LANG": "en"}
TMP = tempfile.mkdtemp(prefix="ombre-3.1-")
NOT_AVAILABLE = "The daemon software version is not available."
procs, results = [], []

def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))

def wait_rpc(secs=180):
    end = time.time() + secs
    while time.time() < end:
        try:
            req = urllib.request.Request(f"http://127.0.0.1:{PORT}/json_rpc", json.dumps(
                {"jsonrpc": "2.0", "id": "0", "method": "get_info"}).encode(), {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=10) as r:
                return json.load(r)["result"]
        except Exception:
            time.sleep(1)
    raise RuntimeError(f"no RPC answer on port {PORT} within {secs} s")

def client(command):
    """ombred as a client of the running daemon, like `ombred version` in a second terminal."""
    out = subprocess.run([f"{BIN}/ombred", "--testnet", "--rpc-bind-port", str(PORT), "--data-dir", f"{TMP}/client",
                          "--log-file", f"{TMP}/client.log", command],
                         capture_output=True, text=True, env=ENV, timeout=120)
    return re.sub(r"\x1b\[[0-9;]*m", "", out.stdout + out.stderr).strip()

try:
    # 1. Programs and source
    head = subprocess.run(["git", "rev-parse", "--short=9", "HEAD"],
                          capture_output=True, text=True, check=True).stdout.strip()
    for prog in ("ombred", "ombre-wallet-cli", "ombre-wallet-rpc"):
        out = subprocess.run([f"{BIN}/{prog}", "--version"], capture_output=True, text=True, env=ENV).stdout.strip()
        check(f"{prog} --version is v{VERSION}-{head}", f"(v{VERSION}-{head})" in out, out)

    src = open("src/rpc/rpc_version_str.cpp").read()
    pattern = re.search(r'std::regex\(\s*"((?:[^"\\]|\\.)*)"', src)[1].encode().decode("unicode_escape")
    accepted = ["2.0.0", "2.0.0-release", f"2.0.0-{head}", "10.11.12", VERSION, f"{VERSION}-{head}",
                "2.0.0-p2", "2.0.0-rc1"]   # pre-releases, since commit 3.21
    refused = ["", "invalid", "2.0", "0.18.5.4", "2.0.0-invalid", "2.0.0-release0", "2.0.0-fe3f6a3e60",
               "2.0.0-fe3f6a3e6 ", "100.0.0", "2.0.0-p", "2.0.0-p100"]
    wrong = [s for s in accepted if not re.fullmatch(pattern, s)] + [s for s in refused if re.fullmatch(pattern, s)]
    check("source: the validator accepts three numbers with an optional -release, -p2, -rc1 or 9-hex-digit suffix, "
          "and nothing else", not wrong, f"pattern {pattern}" + (f"; wrong for {wrong}" if wrong else ""))
    test_src = open("tests/unit_tests/rpc_version_str.cpp").read()
    check("source: the unit test checks Ombre's version and three-number strings, and refuses 0.18.5.4",
          "is_version_string_valid(MONERO_VERSION)" in test_src and 'ASSERT_TRUE(is_version_string_valid("2.0.0"))'
          in test_src and 'ASSERT_FALSE(is_version_string_valid("0.18.5.4"))' in test_src)

    # 2. The daemon's version command
    procs.append(subprocess.Popen(
        [f"{BIN}/ombred", "--testnet", "--offline", "--non-interactive", "--no-zmq", "--data-dir", f"{TMP}/testnet",
         "--log-file", f"{TMP}/testnet.log", "--rpc-bind-port", str(PORT)],
        stdin=subprocess.DEVNULL, env=ENV, stdout=open(f"{TMP}/testnet.out", "a"), stderr=subprocess.STDOUT))
    info = wait_rpc()
    check(f"get_info reports version {VERSION}-{head}", info.get("version") == f"{VERSION}-{head}",
          info.get("version"))
    out = client("version")
    check(f"`ombred version` prints {VERSION}-{head}", f"{VERSION}-{head}" in out and NOT_AVAILABLE not in out, out)
except Exception as e:
    check("test run completed", False, f"{type(e).__name__}: {e}")
finally:
    for p in procs:
        if p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=60)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()

passed = sum(results)
if passed != len(results):
    print(f"\n{len(results) - passed} of {len(results)} checks FAILED. Logs kept in {TMP}")
    sys.exit(1)
shutil.rmtree(TMP)
print(f"\nALL {passed} CHECKS PASSED")
