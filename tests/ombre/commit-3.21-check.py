#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.21 check. Standard library only; needs Python 3.15 or newer.
# Commit 3.21 repairs three ways in which ombre-wallet-cli spoiled a wallet's keys file, and a crash of ombred, and
# prepares the pre-releases:
#   - ombre-wallet-cli keeps the spend key in memory encrypted, and decrypts it for a moment when a payment comes in.
#     When show_transfers or scan_tx had met one, it stayed decrypted, and the next command that wrote the keys file
#     (set, password) encrypted it wrongly: the wallet did not open again. For show_transfers this is Monero's pull
#     request #11904, by selsta; scan_tx has the same fault in Monero;
#   - exchange_multisig_keys wrote such a file after every round but the last one, so that the last one failed if the
#     wallet had been closed before it (Monero's #11557, by Samy);
#   - whatever else may leave the spend key decrypted: a keys file with a wrong one is no longer written;
#   - ombred crashed when somebody asked for the statistics of its pool after its clock had been set back, and forgot
#     the newest transactions (Monero's #11318, by Samy);
#   - programs that are built from a tag like v2.0.0-p2 call themselves 2.0.0-p2, not 2.0.0-release.
# The check:
#   1. source: the changes are in place, and the programs are built after them;
#   2. the unit tests for the version, the multisig rounds and the keys file pass;
#   3. CMake finds the right name for every kind of tag, and the release workflow looks for the right manifest;
#   4. on a private chain, ombre-wallet-cli's wallet opens again after show_transfers and set, and scan_tx and password;
#   5. there, ombred counts and keeps its transactions when its clock is set back by a minute;
#   6. three wallets become one 2-of-3 multisig wallet, though each is closed after every step;
#   7. windows-check.py, which the workflow runs on Windows, finds nothing wrong with this build's programs.
# ombre-wallet-cli runs in a terminal that Python makes, and ombred's clock comes from a small library that the C
# compiler makes, so all this needs Linux. It takes two to three minutes.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.21-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.21-check.py build/release/bin)
# --build FOLDER is the test build folder that holds unit_tests (default build/tests).
import sys

if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import argparse, json, os, pathlib, re, shutil, signal, subprocess, tempfile, time, urllib.request

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs")
p.add_argument("--build", default="build/tests", help="test build folder (default build/tests)")
args = p.parse_args()
BIN = os.path.abspath(args.bin)
UNIT = os.path.abspath(os.path.join(args.build, "tests", "unit_tests", "unit_tests"))
WALLET2, POOL, VERSION = "src/wallet/wallet2.cpp", "src/cryptonote_core/tx_pool.cpp", "src/rpc/rpc_version_str.cpp"
GIT_VERSION, WORKFLOW, MANIFEST = "cmake/GitVersion.cmake", ".github/workflows/release.yml", "src/common/utf-8.manifest"
WINDOWS = "tests/ombre/windows-check.py"
VERSION_TEST, MULTISIG_TEST, KEYS_TEST = (
    f"tests/unit_tests/{name}.cpp" for name in ("rpc_version_str", "multisig", "wallet_storage")
)
UNIT_TESTS = (
    "rpc.is_version_string_valid",
    "multisig.reload_after_intermediate_exchange",
    "wallet_storage.keeps_the_keys_file_while_the_keys_in_memory_are_decrypted",
)
RELOCK = "  auto keys_reencryptor = epee::misc_utils::create_scope_leave_handler([this]() {\n    m_encrypt_keys_after"
# file: (what the commit puts there, and how often; what it removed)
CHANGES = {
    WALLET2: (
        (
            (RELOCK, 2),
            (
                "  keys_reencryptor = epee::misc_utils::auto_scope_leave_caller();\n\n  // why is this necessary? who "
                "knows...\n  if (multisig_account.multisig_is_ready())\n  {\n    if (!m_wallet_file.empty())\n",
                1,
            ),
            (
                "      hwdev.verify_keys(keys.m_spend_secret_key, keys.m_account_address.m_spend_public_key),\n"
                "      boost::none, ",
                1,
            ),
        ),
        ("    // keys are encrypted again\n    keys_reencryptor = ",),
    ),
    POOL: (
        (
            ("      const uint64_t tx_age = now >= meta.receive_time ? now - meta.receive_time : 0;\n", 1),
            ("      const uint64_t receive_time = std::min(meta.receive_time, now);\n", 1),
        ),
        ("      uint64_t tx_age = time(nullptr) - meta.receive_time;\n",),
    ),
    VERSION: ((("(-(release|(p|rc)\\\\d{1,2}|[0-9a-f]{9}))?$", 1),), ()),
    WORKFLOW: (
        (
            ('          wait "${PID}" || STATUS=$?\n', 1),
            ("    runs-on: windows-2025\n", 1),
            (f"          python {WINDOWS} dist/ombre-windows-x86_64-*/\n", 1),
        ),
        ('          kill "${PID}" && wait "${PID}" || true\n',),
    ),
}
# the tags of a commit: the name that a build of it gets, and whether it is a release
TAGS = {
    (): ("<commit>", "false"),
    ("v2.0.0",): ("release", "true"),
    ("v2.0.0-p2",): ("p2", "false"),
    ("v2.0.0-rc1",): ("rc1", "false"),
    ("v2.0.0-p9", "v2.0.0-p10"): ("p10", "false"),
    ("v2.0.0-p2", "v2.0.0"): ("release", "true"),
    ("before-the-change",): ("<commit>", "false"),
    ("v2.0.0-test",): ("<commit>", "false"),
}
RPC, P2P, WALLET = 47984, 47983, 47985
COIN = 10**9
BACK = 60  # seconds that ombred's clock goes back; more than its pause between two looks for old transactions
CLOCK = r"""
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
/* The time plus the seconds that the file $CLOCK_OFFSET names. */
time_t time(time_t *out)
{
  struct timespec now;
  long offset = 0;
  FILE *f = fopen(getenv("CLOCK_OFFSET"), "r");
  if (f)
  {
    if (fscanf(f, "%ld", &offset) != 1)
      offset = 0;
    fclose(f);
  }
  clock_gettime(CLOCK_REALTIME, &now);
  now.tv_sec += offset;
  if (out)
    *out = now.tv_sec;
  return now.tv_sec;
}
"""
ENV = {**os.environ, "LANG": "en", "TERM": "xterm"}
PROMPT = r"\[wallet \w+\]:"
# few addresses to look for, so that a wallet opens at once
NEW = ("--mnemonic-language", "English", "--subaddress-lookahead", "2:2", "--generate-new-wallet")
procs, results = [], []


# ---------------------------------------------------------------- helpers
def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))


def text(path):
    return re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", open(path, encoding="utf-8", errors="replace").read())


def post(port, path, body, timeout=600):
    order = urllib.request.Request(
        f"http://127.0.0.1:{port}/{path}", json.dumps(body).encode(), {"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(order, timeout=timeout) as answer:
        return json.load(answer)


def rpc(port, method, **params):
    r = post(port, "json_rpc", {"jsonrpc": "2.0", "id": "0", "method": method, "params": params})
    if "error" in r:
        raise RuntimeError(f"{method}: {r['error'].get('message')}")
    return r["result"]


def start(name, command, env=ENV):
    with open(f"{TMP}/{name}.txt", "w") as f:
        proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, env=env)
    procs.append(proc)
    return proc


def wait_rpc(proc, port, method):
    end = time.time() + 180
    while time.time() < end:
        if proc.poll() is not None:
            raise RuntimeError(f"no RPC answer on port {port}: the program stopped with exit code {proc.returncode}")
        try:
            return rpc(port, method)
        except OSError:
            time.sleep(0.5)
    raise RuntimeError(f"no RPC answer on port {port} within 180 s")


def pay(address):
    return rpc(WALLET, "transfer", destinations=[{"address": address, "amount": COIN}])["tx_hash"]


def pool():
    return post(RPC, "get_transaction_pool_hashes", {}).get("tx_hashes", [])


class Cli:
    """ombre-wallet-cli in a terminal, with the wallet w of the private chain."""

    def __init__(self, name, password, *options):
        self.out, self.seen = f"{TMP}/{name}.txt", 0
        self.ours, its = os.openpty()
        with open(self.out, "w") as f:
            self.proc = subprocess.Popen(
                [f"{BIN}/ombre-wallet-cli", *(options or ("--wallet-file", f"{TMP}/w")), "--password", password]
                + ["--daemon-address", f"127.0.0.1:{RPC}", "--trusted-daemon", "--log-file", f"{TMP}/{name}.log"]
                + ["--allow-mismatched-daemon-version", "--shared-ringdb-dir", f"{TMP}/ringdb"],
                stdin=its,
                stdout=f,
                stderr=subprocess.STDOUT,
                env=ENV,
                start_new_session=True,
            )
        procs.append(self.proc)
        os.close(its)

    def wait(self, comes):
        """Waits for a text, and takes what it printed up to there as read."""
        end = time.time() + 120
        while not (found := re.search(comes, text(self.out)[self.seen :])):
            if self.proc.poll() is not None or time.time() > end:
                raise RuntimeError(f"ombre-wallet-cli did not get to {comes!r}: {text(self.out)[-300:]!r}")
            time.sleep(0.05)
        self.seen += found.end()
        return found

    def say(self, line, *steps):
        """Types a line, and then each answer when its question comes. At the end the prompt is back."""
        os.write(self.ours, line.encode() + b"\n")
        for question, answer in steps:
            self.wait(question)
            os.write(self.ours, answer.encode() + b"\n")
        return self.wait(PROMPT)

    def close(self):
        os.write(self.ours, b"exit\n")
        self.proc.wait(timeout=120)
        os.close(self.ours)
        return self.proc.returncode


def once(wallet, password, *command, options=("--offline",)):
    """What ombre-wallet-cli prints for one command, and its exit code. It is asked for the password only."""
    r = subprocess.run(
        [f"{BIN}/ombre-wallet-cli", *options, "--wallet-file", wallet, "--password", password, "--log-file"]
        + [f"{TMP}/once.log", "--shared-ringdb-dir", f"{TMP}/ringdb", "--command", *command],
        input=f"{password}\n" * 4,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=300,
        env=ENV,
    )
    return re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", r.stdout + r.stderr), r.returncode


def last_line(said):
    return next((line.strip() for line in reversed(said.splitlines()) if line.strip()), "nothing")[:120]


def opens(password, address):
    said, code = once(f"{TMP}/w", password, "address")
    return code == 0 and address in said, last_line(said) if code else "it opens"


if not os.path.isfile(WALLET2):
    sys.exit(f"{WALLET2} not found: run this from the Ombre source folder")
TMP = tempfile.mkdtemp(prefix="ombre-3.21-")

try:
    # 1. Source
    for path, (added, removed) in CHANGES.items():
        source = open(path, encoding="utf-8").read()
        problems = [
            f"{source.count(s)} times instead of {n}: {s.strip()[:60]!r}" for s, n in added if source.count(s) != n
        ] + [f"still there: {s.strip()[:60]!r}" for s in removed if s in source]
        check(f"source: {path} is as it should be", not problems, "; ".join(problems[:3]))
    for path, files in (
        (f"{BIN}/ombred", (POOL, VERSION)),
        (f"{BIN}/ombre-wallet-cli", (WALLET2,)),
        (UNIT, (WALLET2, VERSION, VERSION_TEST, MULTISIG_TEST, KEYS_TEST)),
    ):
        check(
            f"{os.path.basename(path)} is built, after the last change to these files",
            os.path.isfile(path) and os.path.getmtime(path) > max(map(os.path.getmtime, files)),
            path,
        )

    # 2. The unit tests
    if not os.path.isfile(UNIT):
        check(f"the {len(UNIT_TESTS)} unit tests pass", False, f"{UNIT} not found: build it first")
    else:
        for folder in ("data", "home"):  # none of the three reads something from the data folder
            os.makedirs(f"{TMP}/{folder}")
        r = subprocess.run(
            [UNIT, f"--data-dir={TMP}/data", "--gtest_filter=" + ":".join(UNIT_TESTS)],
            cwd=os.path.dirname(UNIT),
            timeout=600,
            env={**os.environ, "HOME": f"{TMP}/home", "TMPDIR": TMP},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
        )
        passed = set(re.findall(r"\[       OK \] (\S+)", r.stdout))
        missing = [t for t in UNIT_TESTS if t not in passed]
        check(
            f"the {len(UNIT_TESTS)} unit tests pass",
            r.returncode == 0 and not missing,
            f"exit {r.returncode}" + (f", did not pass: {', '.join(missing)}" if missing else ""),
        )

    # 3. The names of tags, in a repository of their own; and the workflow
    repo = pathlib.Path(TMP, "tags")
    (repo / "cmake").mkdir(parents=True)
    shutil.copy(GIT_VERSION, repo / "cmake")
    (repo / "cmake" / "ask.cmake").write_text(
        "include(${CMAKE_CURRENT_LIST_DIR}/GitVersion.cmake)\nget_version_tag_from_git(git)\n"
        'message("IT IS ${VERSIONTAG} ${VERSION_IS_RELEASE}")\n'
    )

    def git(*command):
        who = ["-c", "user.name=check", "-c", "user.email=check@example.invalid", "-c", "tag.gpgSign=false"]
        r = subprocess.run(["git", *who, "-C", repo, *command], capture_output=True, text=True, check=True)
        return r.stdout.strip()

    git("init", "-q", ".")
    git("add", ".")
    git("commit", "-q", "--no-gpg-sign", "-m", "one")
    commit, wrong = git("rev-parse", "--short=9", "HEAD"), []
    for tags, (name, release) in TAGS.items():
        for tag in git("tag", "-l").split():
            git("tag", "-d", tag)
        for tag in tags:
            git("tag", "-a", tag, "-m", tag)
        r = subprocess.run(["cmake", "-P", repo / "cmake" / "ask.cmake"], capture_output=True, text=True)
        said = re.findall(r"IT IS (\S+) (\S+)", r.stdout + r.stderr)
        if said != [(name.replace("<commit>", commit), release)]:
            wrong.append(f"{' '.join(tags) or 'no tag'}: {said or last_line(r.stderr)}")
    check(f"CMake finds the right name for {len(TAGS)} kinds of tags", not wrong, "; ".join(wrong))
    pattern = re.findall(r"grep -aq '([^']*activeCodePage[^']*)' ", open(WORKFLOW, encoding="utf-8").read())
    found = len(pattern) == 1 and re.search(pattern[0], open(MANIFEST, encoding="utf-8").read())
    check("the workflow looks for the manifest that the programs get", found, f"{pattern}, {MANIFEST}")

    # 4. A private chain, whose ombred has a clock that can be set
    clock, offset = f"{TMP}/clock.so", f"{TMP}/offset"
    pathlib.Path(offset).write_text("0")
    subprocess.run(["cc", "-shared", "-fPIC", "-xc", "-", "-o", clock], input=CLOCK, text=True, check=True)
    daemon = start(
        "ombred",
        [f"{BIN}/ombred", "--regtest", "--offline", "--fixed-difficulty", "1", "--no-zmq", "--non-interactive"]
        + ["--data-dir", f"{TMP}/daemon", "--rpc-bind-port", str(RPC), "--p2p-bind-port", str(P2P)],
        {**ENV, "LD_PRELOAD": clock, "CLOCK_OFFSET": offset},
    )
    wait_rpc(daemon, RPC, "get_info")
    os.makedirs(f"{TMP}/payer")
    wallet = start(
        "ombre-wallet-rpc",
        [f"{BIN}/ombre-wallet-rpc", "--daemon-address", f"127.0.0.1:{RPC}", "--trusted-daemon", "--rpc-bind-port"]
        + [str(WALLET), "--disable-rpc-login", "--wallet-dir", f"{TMP}/payer", "--log-file", f"{TMP}/payer.log"]
        + ["--shared-ringdb-dir", f"{TMP}/payer-ringdb"],
    )
    wait_rpc(wallet, WALLET, "get_version")
    rpc(WALLET, "create_wallet", filename="payer", password="", language="English")
    payer = rpc(WALLET, "get_address")["address"]
    rpc(RPC, "generateblocks", amount_of_blocks=100, wallet_address=payer)
    rpc(WALLET, "refresh")

    cli = Cli("first", "x", *NEW, f"{TMP}/w")
    cli.wait(r"Do you want to do it now\?")
    cli.say("N")
    cli.say("refresh")
    os.write(cli.ours, b"address\n")
    address = cli.wait(r"0  (\w{95})  Primary")[1]
    cli.wait(PROMPT)
    pay(address)
    cli.say("show_transfers", (r"Enter password \(output found in pool\)", "x"))
    cli.say("set priority 1", (r"Wallet password", "x"))
    code = cli.close()
    ok, detail = opens("x", address)
    check("the wallet opens again after show_transfers, with a payment in the pool, and set", ok and code == 0, detail)
    if ok:
        cli = Cli("second", "x")
        cli.wait(r"Enter password \(output found in pool\)")  # the first payment, once more
        cli.say("x")
        cli.say(f"scan_tx {pay(address)}", (r"Enter password \(output found in pool\)", "x"))
        cli.say("password", (r"Wallet password", "x"), (r"new password", "y"), (r"Confirm password", "y"))
        code = cli.close()
        ok, detail = opens("y", address)
        check("and with its new password after scan_tx, with another one, and password", ok and code == 0, detail)

    # 5. The clock of ombred was wrong, and goes back right after a payment. Those before it have the right time
    pay(address)
    pathlib.Path(offset).write_text(str(BACK))
    newest = pay(address)
    pathlib.Path(offset).write_text("0")
    total, name = len(pool()), f"ombred counts the transactions in its pool after its clock went {BACK} s back"
    try:
        stats = post(RPC, "get_transaction_pool_stats", {}, 60)["pool_stats"]
        counted = sum(entry["txs"] for entry in stats["histo"])
        check(name, counted == stats["txs_total"] == total and stats["oldest"] <= time.time(), f"{counted} of {total}")
        time.sleep(35)
        kept = pool()
        check("it still has the newest one after half a minute", newest in kept, f"{len(kept)} of {total}")
    except OSError as e:
        time.sleep(1)
        check(name, False, f"{type(e).__name__}: {e}; exit code {daemon.poll()}")
    for proc in (wallet, daemon):
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=120)

    # 6. Multisig: every command is a run of ombre-wallet-cli of its own
    signers = [f"{TMP}/signer-{n}" for n in range(3)]
    here = ("--testnet", "--offline")

    def everybody(*command, infos=None):
        """Each signer runs a command, with what the two others said in the round before. What each one says."""
        said = []
        for n, signer in enumerate(signers):
            others = [info for m, info in enumerate(infos or []) if m != n]
            said.append(once(signer, "x", *command, *others, options=here)[0])
        return said

    def infos(said):
        found = [re.findall(r"^\W*(Multisig\w{20,})\s*$", one, re.M) for one in said]
        if not all(found):
            raise RuntimeError("no multisig info: " + "; ".join(last_line(one) for one in said))
        return [one[-1] for one in found]

    for signer in signers:
        subprocess.run(
            [f"{BIN}/ombre-wallet-cli", *here, *NEW, signer, "--password", "x", "--log-file", f"{TMP}/once.log"]
            + ["--shared-ringdb-dir", f"{TMP}/ringdb", "--command", "address"],
            input="N\n" * 4,
            capture_output=True,
            text=True,
            timeout=300,
            env=ENV,
        )
    everybody("set", "enable-multisig-experimental", "1")
    first = infos(everybody("prepare_multisig"))
    second = infos(everybody("make_multisig", "2", infos=first))
    third = infos(everybody("exchange_multisig_keys", infos=second))
    said = everybody("exchange_multisig_keys", infos=third)
    done = ["Multisig wallet has been successfully created" in one and "2/3" in one for one in said]
    check("2-of-3 multisig: the last round works for all three", all(done), "; ".join(last_line(one) for one in said))
    if all(done):
        found = [re.findall(r"0  (\w{95})  Primary", one) for one in everybody("address")]
        check("they have one address together", all(found) and found[0] == found[1] == found[2], found[0])

    # 7. The check for Windows, with this build's programs under Windows' names
    os.makedirs(f"{TMP}/exe")
    for path in pathlib.Path(BIN).glob("ombre*"):
        if not path.suffix and os.access(path, os.X_OK):  # there can be a log beside them
            os.symlink(path, f"{TMP}/exe/{path.name}.exe")
    r = subprocess.run(
        [sys.executable, WINDOWS, f"{TMP}/exe"], capture_output=True, encoding="utf-8", env=ENV, timeout=600
    )
    failed = [line for line in r.stdout.splitlines() if line.startswith("FAIL")] or [last_line(r.stdout + r.stderr)]
    check(f"{WINDOWS} passes with this build", r.returncode == 0, failed[0])
except Exception as e:
    check("test run completed", False, f"{type(e).__name__}: {e}")
finally:
    for proc in reversed(procs):
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                proc.kill()

failed = results.count(False)
if failed:
    print(f"\n{failed} of {len(results)} checks FAILED. Logs kept in {TMP}")
    sys.exit(1)
shutil.rmtree(TMP, ignore_errors=True)
print(f"\nALL {len(results)} CHECKS PASSED")
