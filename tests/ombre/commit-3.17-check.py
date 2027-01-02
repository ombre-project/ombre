#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.17 check. Standard library only; needs Python 3.15 or newer.
# Commit 3.17 brings two fixes from Monero's master to Ombre. Monero's 0.18 releases up to v0.18.5.5 do not have them:
#   - pull request #11485, by selsta: a mined transaction spends no output, so there is no ring that a spend proof of it
#     could be signed with. The wallet made such a proof all the same, the word SpendProofV1 with nothing behind it, and
#     called it good, whoever showed it and with whatever message. Now it neither makes nor accepts one;
#   - pull request #10748, by alhudz: a character above U+FFFF, such as an emoji, can come in JSON as two escapes,
#     \ud83c\udf31, the two halves of a UTF-16 surrogate pair. The RPC servers' reader made three bytes of each half,
#     which is no UTF-8, so ombre-wallet-rpc said that a right signature under such a text was wrong. Now the reader
#     joins the halves, and refuses one that comes alone.
# The check:
#   1. source: both fixes are in place, as Monero has them, and the programs are built after them;
#   2. Monero's unit tests for the reader pass;
#   3. on regtest, ombre-wallet-rpc and ombre-wallet-cli call the empty proof of a mined transaction bad, and make none;
#      proofs of a transaction that spends outputs are as good as before, and those with a wrong message, with nothing
#      in them or with a signature missing as bad;
#   4. ombre-wallet-rpc reads a text with emoji alike, escaped or as UTF-8: a signature and a note show it; it and
#      ombred refuse half a pair, and go on answering.
# The daemon runs on regtest, offline, with RPC port 47954 and P2P port 47953; the wallet RPC uses port 47955.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.17-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.17-check.py build/release/bin)
# --build FOLDER is the test build folder that holds unit_tests (default build/tests).
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import argparse, json, os, re, shutil, subprocess, tempfile, time, urllib.request

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs")
p.add_argument("--build", default="build/tests", help="test build folder (default build/tests)")
args = p.parse_args()
BIN = os.path.abspath(args.bin)
UNIT = os.path.abspath(os.path.join(args.build, "tests", "unit_tests", "unit_tests"))
WALLET2, READER = "src/wallet/wallet2.cpp", "contrib/epee/src/parserse_base_utils.cpp"
UNIT_TEST = "tests/unit_tests/epee_serialization.cpp"
if not os.path.isfile(WALLET2):
    sys.exit(f"{WALLET2} not found: run this from the Ombre source folder")
NO_PROOF = "Cannot generate spend proof for a coinbase transaction"
UNIT_TESTS = ("epee_json.unicode_escape_surrogate_pair", "epee_json.unicode_escape_bad_surrogate", "parsing.unicode")
# file: (what the fixes put there, what they removed)
FIXES = {
    WALLET2: ((f'  THROW_WALLET_EXCEPTION_IF(tx.is_coinbase(), error::wallet_internal_error, "{NO_PROOF}");\n',
               "  if( num_sigs == 0 || sig_str.size() != header_len + num_sigs * sig_len ) {\n"),
              ("  if( sig_str.size() != header_len + num_sigs * sig_len ) {\n",)),
    READER: (("                  CHECK_AND_ASSERT_THROW_MES(buf_end - it >= 3 && *(it + 1) == '\\\\' && *(it + 2) == "
              "'u', \"Invalid UTF-16 surrogate pair\");\n",
              '                  CHECK_AND_ASSERT_THROW_MES(low >= 0xdc00 && low <= 0xdfff, "Invalid UTF-16 surrogate '
              'pair");\n                  dst = 0x10000 + ((dst - 0xd800) << 10) + (low - 0xdc00);\n',
              '                  CHECK_AND_ASSERT_THROW_MES(dst < 0xdc00 || dst > 0xdfff, "Invalid UTF-16 surrogate '
              'pair");\n',
              "                  val.push_back(0xf0 | (dst >> 18));\n"),
             ("Unicode code point is out or range",)),
    UNIT_TEST: (tuple(f"TEST({name.replace('.', ', ')})\n" for name in UNIT_TESTS[:2]), ()),
}
RPC, P2P, WALLET = 47954, 47953, 47955
COIN = 10**9
EMPTY = "SpendProofV1"                                   # the word that every spend proof starts with
SIGNATURE = 88                                           # the characters of one signature in a proof
MESSAGE = "for the check"
TEXT = "Zoë 🌱, 𐍈 and a farmer 👩‍🌾"                     # above U+FFFF: 🌱, 𐍈 and the farmer's two emoji
HALVES = (r"\ud83c", r"\udf31", r"\ud83c and more", r"\ud83c\n", r"\ud83c\u0041", r"\ud83c\ud83c", r"\udf31\ud83c")
ENV = {**os.environ, "LANG": "en"}
TMP = tempfile.mkdtemp(prefix="ombre-3.17-")
procs, results = [], []


# ---------------------------------------------------------------- helpers
def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))


def text(path):
    return open(path, encoding="utf-8", errors="replace").read()


def send(port, body, timeout=600):
    """Posts JSON, already written, to json_rpc, and returns the answer's bytes."""
    req = urllib.request.Request(f"http://127.0.0.1:{port}/json_rpc", body.encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def call(port, method, params=None, escaped=True):
    """The whole JSON-RPC answer: "result" or "error". Not `escaped`, the request has what is not ASCII as UTF-8."""
    order = {"jsonrpc": "2.0", "id": "0", "method": method, "params": params or {}}
    return json.loads(send(port, json.dumps(order, ensure_ascii=escaped)).decode("utf-8"))


def rpc(port, method, params=None, escaped=True):
    r = call(port, method, params, escaped)
    if "error" in r:
        raise RuntimeError(f"{method}: {r['error'].get('message')}")
    return r["result"]


def wait_rpc(proc, port, method, secs=180):
    end = time.time() + secs
    while time.time() < end:
        if proc.poll() is not None:
            raise RuntimeError(f"no RPC answer on port {port}: the program stopped with exit code {proc.returncode}")
        try:
            return rpc(port, method)
        except Exception:
            time.sleep(1)
    raise RuntimeError(f"no RPC answer on port {port} within {secs} s")


def wait_for_pool():
    """ombred puts a payment into a block only once it has passed it on, a moment after it got it: this waits."""
    end = time.time() + 30
    while True:
        with urllib.request.urlopen(f"http://127.0.0.1:{RPC}/get_transaction_pool", b"{}", timeout=60) as r:
            if all(tx["relayed"] for tx in json.load(r).get("transactions", [])):
                return
        if time.time() > end:
            raise RuntimeError("ombred did not pass on a payment of its pool within 30 s")
        time.sleep(0.05)


def start(cmd, log):
    with open(log, "w") as f:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, env=ENV)
    procs.append(proc)
    return proc


def cli(*command):
    """What ombre-wallet-cli prints for one command. It runs in the folder of its wallet, whose password is empty."""
    r = subprocess.run([f"{BIN}/ombre-wallet-cli", "--wallet-file", "maker", "--password", "", "--daemon-address",
                        f"127.0.0.1:{RPC}", "--trusted-daemon", "--log-file", f"{TMP}/cli.log", "--shared-ringdb-dir",
                        f"{TMP}/cli-ringdb", "--command", *command], cwd=f"{TMP}/cli", input="\n" * 4,
                       capture_output=True, text=True, errors="replace", timeout=600, env=ENV)
    return re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", r.stdout + r.stderr)


def last_line(printed):
    return ([line.strip() for line in printed.splitlines() if line.strip()] or ["nothing"])[-1][:100]


def verdict(printed):
    """True for "Good signature", False for "Bad signature", None for neither."""
    good, bad = "Good signature" in printed, "Bad signature" in printed
    return good if good != bad else None


def refused_as_json(port, half):
    """The error code for a request whose parameter holds `half`; the program must still answer after it."""
    order = '{"jsonrpc": "2.0", "id": "0", "method": "get_version", "params": {"note": "%s"}}'
    r = json.loads(send(port, order % half))
    rpc(port, "get_version")
    return r.get("error", {}).get("code")


try:
    # 1. Source
    for path, (added, removed) in FIXES.items():
        source = text(path)
        problems = ([f"missing: {s.strip()[:60]!r}" for s in added if source.count(s) != 1]
                    + [f"still there: {s.strip()[:60]!r}" for s in removed if s in source])
        check(f"source: {path} has the fix" if path != UNIT_TEST else f"source: {path} has Monero's two tests",
              not problems, "; ".join(problems[:3]))
    for path, files in ((f"{BIN}/ombre-wallet-rpc", (WALLET2, READER)), (f"{BIN}/ombre-wallet-cli", (WALLET2, READER)),
                        (f"{BIN}/ombred", (READER,)), (UNIT, (READER, UNIT_TEST))):
        check(f"{os.path.basename(path)} is built, after the last change to the files of the fixes",
              os.path.isfile(path) and os.path.getmtime(path) > max(map(os.path.getmtime, files)), path)

    # 2. The unit tests
    if not os.path.isfile(UNIT):
        check(f"the {len(UNIT_TESTS)} unit tests of the reader pass", False, f"{UNIT} not found: build it first")
    else:
        os.makedirs(f"{TMP}/unit/home")
        r = subprocess.run([UNIT, "--gtest_color=no", f"--gtest_filter={':'.join(UNIT_TESTS)}"], capture_output=True,
                           text=True, errors="replace", timeout=600, cwd=f"{TMP}/unit",
                           env={**ENV, "HOME": f"{TMP}/unit/home", "TMPDIR": f"{TMP}/unit"})
        ok = set(re.findall(r"^\[       OK \] (\S+) \(", re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", r.stdout), re.M))
        check(f"the {len(UNIT_TESTS)} unit tests of the reader pass", r.returncode == 0 and ok == set(UNIT_TESTS),
              f"exit code {r.returncode}; passed: {', '.join(sorted(ok)) or 'none'}")

    # 3. Spend proofs
    daemon = start([f"{BIN}/ombred", "--regtest", "--offline", "--fixed-difficulty", "1", "--no-zmq",
                    "--non-interactive", "--data-dir", f"{TMP}/daemon", "--rpc-bind-port", str(RPC),
                    "--p2p-bind-port", str(P2P), "--log-level", "0"], f"{TMP}/ombred.txt")
    wait_rpc(daemon, RPC, "get_info")
    os.makedirs(f"{TMP}/wallet")
    wallet = start([f"{BIN}/ombre-wallet-rpc", "--daemon-address", f"127.0.0.1:{RPC}", "--trusted-daemon",
                    "--rpc-bind-port", str(WALLET), "--disable-rpc-login", "--wallet-dir", f"{TMP}/wallet",
                    "--log-file", f"{TMP}/wallet.log", "--shared-ringdb-dir", f"{TMP}/ringdb", "--non-interactive"],
                   f"{TMP}/wallet.txt")
    wait_rpc(wallet, WALLET, "get_version")
    rpc(WALLET, "auto_refresh", {"enable": False})       # it refreshes only when this check says so
    rpc(WALLET, "create_wallet", {"filename": "maker", "password": "", "language": "English"})
    maker = rpc(WALLET, "get_address")["address"]
    rpc(RPC, "generateblocks", {"amount_of_blocks": 100, "wallet_address": maker})
    rpc(WALLET, "refresh")
    paid = rpc(WALLET, "transfer", {"destinations": [{"address": maker, "amount": 3 * COIN}]})["tx_hash"]
    wait_for_pool()
    rpc(RPC, "generateblocks", {"amount_of_blocks": 1, "wallet_address": maker})
    rpc(WALLET, "refresh")
    rpc(WALLET, "store")
    os.makedirs(f"{TMP}/cli")
    for ending in ("", ".keys"):
        shutil.copy(f"{TMP}/wallet/maker{ending}", f"{TMP}/cli/maker{ending}")
    mined = {height: rpc(RPC, "get_block_header_by_height", {"height": height})["block_header"]["miner_tx_hash"]
             for height in (1, 101)}

    def judged(txid, proof, message=MESSAGE):
        """What the two programs say about a proof: True, False, or the error."""
        r = call(WALLET, "check_spend_proof", {"txid": txid, "message": message, "signature": proof})
        with open(f"{TMP}/cli/proof", "w") as f:
            f.write(proof)
        return (r["result"]["good"] if "result" in r else r["error"]["message"],
                verdict(cli("check_spend_proof", txid, "proof", message)))

    said = {f"block {height}": judged(txid, EMPTY) for height, txid in mined.items()}
    check("ombre-wallet-rpc and ombre-wallet-cli call a spend proof with nothing in it bad for mined transactions",
          all(both == (False, False) for both in said.values()), said)
    r = call(WALLET, "get_spend_proof", {"txid": mined[1], "message": MESSAGE})
    check("ombre-wallet-rpc makes no spend proof for a mined transaction, and says why",
          r.get("error", {}).get("message") == NO_PROOF, r.get("error", {}).get("message") or r.get("result"))
    printed = cli("get_spend_proof", mined[1], MESSAGE)
    check("ombre-wallet-cli makes none either, and writes no file",
          NO_PROOF in printed and not os.path.exists(f"{TMP}/cli/ombre_spend_proof"), last_line(printed))
    ours = rpc(WALLET, "get_spend_proof", {"txid": paid, "message": MESSAGE})["signature"]
    printed = cli("get_spend_proof", paid, MESSAGE)
    theirs = text(f"{TMP}/cli/ombre_spend_proof") if os.path.exists(f"{TMP}/cli/ombre_spend_proof") else ""
    check("a transaction that spends outputs has spend proofs as before",
          all(proof.startswith(EMPTY) and len(proof) > len(EMPTY) and (len(proof) - len(EMPTY)) % SIGNATURE == 0
              for proof in (ours, theirs)), f"{len(ours)} and {len(theirs)} characters; {last_line(printed)}")
    said = [judged(paid, proof) for proof in (ours, theirs)]
    check("both programs call the proofs of both good", said == [(True, True)] * 2, said)
    said = {"another message": judged(paid, ours, "for somebody else"), "nothing in it": judged(paid, EMPTY),
            "one signature short": judged(paid, ours[:-SIGNATURE]), "another transaction": judged(mined[1], ours)}
    check("both call it bad with another message, with nothing in it, with one signature less, and for a mined "
          "transaction", all(both == (False, False) for both in said.values()), said)

    # 4. Characters above U+FFFF in JSON
    said = {}
    for signed in (True, False):
        signature = rpc(WALLET, "sign", {"data": TEXT}, escaped=signed)["signature"]
        for escaped in (True, False):
            about = {"data": TEXT, "address": maker, "signature": signature}
            said[f"signed {'escaped' if signed else 'as UTF-8'}, checked {'escaped' if escaped else 'as UTF-8'}"] = rpc(
                WALLET, "verify", about, escaped)["good"]
    check("ombre-wallet-rpc: a signature under a text with emoji is right, whether the text comes escaped or as UTF-8",
          all(said.values()), said)
    wrong = rpc(WALLET, "verify", about | {"data": TEXT.replace("🌱", "🌲")})["good"]
    check("with another emoji it is wrong", not wrong, wrong)
    rpc(WALLET, "set_tx_notes", {"txids": [paid], "notes": [TEXT]})
    order = {"jsonrpc": "2.0", "id": "0", "method": "get_tx_notes", "params": {"txids": [paid]}}
    answer = send(WALLET, json.dumps(order))
    check("a note that comes escaped is kept as it was, in UTF-8", TEXT.encode() in answer,
          " ".join(answer.decode("utf-8", "backslashreplace").split('"notes"')[-1].split())[:120])
    said = {half: refused_as_json(WALLET, half) for half in HALVES}
    check("ombre-wallet-rpc refuses half a surrogate pair as wrong JSON, and goes on answering",
          set(said.values()) == {-32700}, said)
    said = {half: refused_as_json(RPC, half) for half in HALVES}
    check("so does ombred", set(said.values()) == {-32700}, said)
except Exception as e:
    check("test run completed", False, f"{type(e).__name__}: {e}")
finally:
    for proc in reversed(procs):
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()

passed = sum(results)
if passed != len(results):
    print(f"\n{len(results) - passed} of {len(results)} checks FAILED. Logs kept in {TMP}")
    sys.exit(1)
shutil.rmtree(TMP)
print(f"\nALL {passed} CHECKS PASSED")
