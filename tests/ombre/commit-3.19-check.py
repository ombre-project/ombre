#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.19 check. Standard library only; needs Python 3.15 or newer.
# Commit 3.19 repairs what a second signal did to the programs, and brings four more fixes from Monero's master:
#   - SIGINT or SIGTERM ends ombred. One more, while it closed the database, wrote into the stack of a function that had
#     returned, and ombred crashed (Monero's issue #10513; its master still has the fault). ombre-wallet-rpc crashed,
#     too, after it had saved the wallet. ombre-wallet-cli waited for itself when the second signal came within 0.1 s,
#     and saved nothing; SIGINT and SIGTERM at the same time could do that to the other two. Now the thread that has
#     installed the handler runs it, for one signal after the other, and each program ignores both signals once it has
#     ended its work;
#   - pull request #11167, by Samy: make_uri left "=" as it is in the name and the description of a payment link, and
#     parse_uri then refused the link;
#   - #10883, by Samy: parse_uri sets everything that it gives back, also what the link does not say;
#   - #11213, by Cole Munz: a reserve proof does not count coins that a payment has spent which is not in a block yet;
#   - #11465, by Samy: when a node that the wallet does not trust answers with an error while the wallet makes or checks
#     a spend proof, the wallet does not take over the node's text.
# The check:
#   1. source: the fixes are in place, "=" is not needed as it is anywhere else, and the programs are built after them;
#   2. the unit tests for the signals and for payment links pass. #10883 shows only there: the RPC server clears the
#      answer before it calls parse_uri;
#   3. each of the three programs gets SIGTERM, and then one signal after the other until it is gone. It has to end with
#      exit code 0, and everything has to be saved;
#   4. on regtest: payment links, reserve proofs while a payment waits for its block, and a node that answers with an
#      error. A relay between a wallet and the daemon plays that node.
# The daemon runs on regtest, offline, with RPC port 47962 and P2P port 47961. The relay uses port 47963, the wallets
# 47964 and 47965. ombre-wallet-cli runs in a terminal that Python makes, so this check needs Linux or macOS.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.19-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.19-check.py build/release/bin)
# --build FOLDER is the test build folder that holds unit_tests (default build/tests).
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import argparse, http.server, itertools, json, os, pty, re, shutil, signal, subprocess, tempfile, threading, time
import urllib.request

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs")
p.add_argument("--build", default="build/tests", help="test build folder (default build/tests)")
args = p.parse_args()
BIN = os.path.abspath(args.bin)
UNIT = os.path.abspath(os.path.join(args.build, "tests", "unit_tests", "unit_tests"))
UTIL, DAEMON, CLI = "src/common/util.h", "src/daemon/daemon.cpp", "src/simplewallet/simplewallet.cpp"
RPC_SERVER, WALLET2 = "src/wallet/wallet_rpc_server.cpp", "src/wallet/wallet2.cpp"
URL, URL_TEXT = "contrib/epee/include/net/abstract_http_client.h", "contrib/epee/src/abstract_http_client.cpp"
UTIL_TEST, URI_TEST = "tests/unit_tests/util.cpp", "tests/unit_tests/uri.cpp"
if not os.path.isfile(WALLET2):
    sys.exit(f"{WALLET2} not found: run this from the Ombre source folder")
UNIT_TESTS = ("signal_handler.runs_until_ignore", "signal_handler.one_signal_does_not_interrupt_the_other",
              "signal_handler.runs_in_the_thread_that_installed_it",
              "signal_handler.may_wait_for_a_thread_that_gets_the_next_signal", "uri.resets_outputs",
              "uri.make_uri_encodes_equals", "uri.every_character_comes_back")
IGNORE = "tools::signal_handler::ignore();"
STATUS = '"get_outs.bin", error::get_outs_error, get_rpc_status(res.status));\n'
# file: (what the fixes put there, and how often; what they removed)
FIXES = {
    UTIL: ({"      sigaddset(&sa.sa_mask, SIGTERM);\n": 1, "      signal(SIGTERM, SIG_IGN);\n": 1,
            "        pthread_kill(m_thread, type);\n": 1}, ("      signal(SIGTERM, posix_handler);\n",)),
    DAEMON: ({IGNORE + "\n    stop = true;\n": 1}, ()),
    RPC_SERVER: ({IGNORE: 1}, ()),
    CLI: ({"    w.run();\n\n    " + IGNORE: 1}, ()),
    URL: ({':;!#&=";\n    return unsave_chars;\n': 1}, ()),
    WALLET2: ({"    if (!is_spent(td, false) && !td.m_frozen && (!account_minreserve || ": 1,
               "  unknown_parameters.clear();\n  error.clear();\n": 1, STATUS: 2},
              ('_IF(balance_all(true) == 0, error::wallet_internal_error, "Zero balance");',
               '"get_outs.bin", error::get_outs_error, res.status);\n')),
    UTIL_TEST: ({f"TEST_F({name.replace('.', ', ')})\n": 1 for name in UNIT_TESTS if name.startswith("signal")}, ()),
    URI_TEST: ({f"TEST({name.replace('.', ', ')})\n": 1 for name in UNIT_TESTS if name.startswith("uri")}, ()),
}
P2P, RPC, RELAY, PAYER, PAID = 47961, 47962, 47963, 47964, 47965
COIN = 10**9
ENV = {**os.environ, "LANG": "en", "TERM": "xterm"}
TMP = tempfile.mkdtemp(prefix="ombre-3.19-")
procs, results = [], []
most = {}                                                # the most signals that a program got while it was closing


# ---------------------------------------------------------------- helpers
def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))


def text(path):
    return open(path, encoding="utf-8", errors="replace").read()


def post(port, path, params, timeout=600):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", json.dumps(params).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def rpc(port, method, **params):
    r = post(port, "/json_rpc", {"jsonrpc": "2.0", "id": "0", "method": method, "params": params})
    if "error" in r:
        raise RuntimeError(r["error"].get("message"))
    return r["result"]


def refusal(port, method, **params):
    """Why a method did not work, or what it answered if it did."""
    try:
        return f"it worked: {json.dumps(rpc(port, method, **params))[:80]}"
    except RuntimeError as e:
        return str(e)


def wait_rpc(proc, port, method, secs=180):
    end = time.time() + secs
    while time.time() < end:
        if proc.poll() is not None:
            raise RuntimeError(f"no RPC answer on port {port}: the program stopped with exit code {proc.returncode}")
        try:
            return rpc(port, method)
        except Exception:
            time.sleep(0.1)
    raise RuntimeError(f"no RPC answer on port {port} within {secs} s")


def wait_for_pool():
    """ombred puts a payment into a block only once it has passed it on, a moment after it got it: this waits."""
    end = time.time() + 30
    while not all(tx["relayed"] for tx in post(RPC, "/get_transaction_pool", {}).get("transactions", [])):
        if time.time() > end:
            raise RuntimeError("ombred did not pass on a payment of its pool within 30 s")
        time.sleep(0.05)


def start(cmd, log, **more):
    with open(log, "w") as f:
        proc = subprocess.Popen(cmd, **{"stdin": subprocess.DEVNULL, **more}, stdout=f, stderr=subprocess.STDOUT,
                                env=ENV)
    procs.append(proc)
    return proc


def daemon(folder):
    proc = start([f"{BIN}/ombred", "--regtest", "--keep-fakechain", "--offline", "--fixed-difficulty", "1", "--no-zmq",
                  "--non-interactive", "--data-dir", f"{TMP}/{folder}", "--rpc-bind-port", str(RPC),
                  "--p2p-bind-port", str(P2P), "--log-level", "0"], f"{TMP}/{folder}.txt")
    wait_rpc(proc, RPC, "get_info")
    return proc


def wallet_rpc(name, port, *more):
    os.makedirs(f"{TMP}/{name}", exist_ok=True)
    proc = start([f"{BIN}/ombre-wallet-rpc", "--daemon-ssl", "disabled", "--rpc-bind-port", str(port),
                  "--disable-rpc-login", "--wallet-dir", f"{TMP}/{name}", "--log-file", f"{TMP}/{name}.log",
                  "--shared-ringdb-dir", f"{TMP}/{name}-ringdb", "--non-interactive", *more], f"{TMP}/{name}.txt")
    wait_rpc(proc, port, "get_version")
    rpc(port, "auto_refresh", enable=False)              # it refreshes only when this check says so
    return proc


def wallet_cli(name):
    """ombre-wallet-cli in a terminal, with a new wallet in which the last thing done is a second address with the label
    "saved". The program, and our end of the terminal."""
    os.makedirs(f"{TMP}/cli", exist_ok=True)
    ours, its = pty.openpty()
    out = f"{TMP}/{name}.txt"
    proc = start([f"{BIN}/ombre-wallet-cli", "--offline", "--generate-new-wallet", f"{TMP}/cli/{name}", "--password",
                  "", "--mnemonic-language", "English", "--log-file", f"{TMP}/{name}.log", "--shared-ringdb-dir",
                  f"{TMP}/{name}-ringdb"], out, stdin=its, start_new_session=True)
    os.close(its)
    for comes, answer in ((r"Do you want to do it now\?", b"N\n"), (r"\[wallet ", b"address new saved\n"),
                          (r"(?<!\d)1\s+[1-9A-Za-z]{90,}\s+saved", b"")):
        end = time.time() + 60
        while not re.search(comes, text(out)):
            if proc.poll() is not None or time.time() > end:
                raise RuntimeError(f"ombre-wallet-cli did not get to {comes!r}: {text(out)[-200:]!r}")
            time.sleep(0.05)
        os.write(ours, answer)
    time.sleep(0.3)                                      # back at its prompt
    return proc, ours


def flood(proc, signals, first=signal.SIGTERM):
    """Asks a program to end, and goes on sending it signals until it is gone. Its exit code, or that it hangs."""
    if first:
        proc.send_signal(first)
    end, sent = time.time() + 30, 0
    for sig in itertools.cycle(signals):
        if proc.poll() is not None:
            break
        if time.time() > end:
            proc.kill()
            proc.wait()
            return "it hangs"
        proc.send_signal(sig)
        sent += 1
        time.sleep(0.00005)
    program = os.path.basename(proc.args[0])             # on a busy machine it can be gone after the first signal
    most[program] = max(sent, most.get(program, 0))
    return signal.Signals(-proc.returncode).name if proc.returncode < 0 else proc.returncode


class Relay(http.server.BaseHTTPRequestHandler):
    """Hands everything on between a wallet and the daemon. It can put a text in place of the "OK" in an answer of
    /get_outs.bin, which is what a node does that cannot answer, or does not want to."""
    protocol_version = "HTTP/1.1"
    says = None

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        req = urllib.request.Request(f"http://127.0.0.1:{RPC}{self.path}", body,
                                     {"Content-Type": self.headers.get("Content-Type", "application/json")})
        with urllib.request.urlopen(req, timeout=600) as r:
            answer, kind = r.read(), r.headers.get("Content-Type", "application/json")
        if Relay.says and self.path == "/get_outs.bin":
            field = b"\x06status\x0a"                    # in epee's binary format: the name, a string, its length
            old, new = (field + bytes([len(t) << 2]) + t for t in (b"OK", Relay.says.encode()))
            assert answer.count(old) == 1 and len(Relay.says) < 64
            answer = answer.replace(old, new)
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    def log_message(self, *args):
        pass


try:
    # 1. Source
    for path, (added, removed) in FIXES.items():
        source = text(path)
        problems = ([f"{source.count(s)} times: {s.strip()[:60]!r}" for s, n in added.items() if source.count(s) != n]
                    + [f"still there: {s.strip()[:60]!r}" for s in removed if s in source])
        check(f"source: {path} has " + ("the tests" if path.startswith("tests/") else "the fixes"), not problems,
              "; ".join(problems[:3]))
    users = {}
    for top in ("src", "contrib"):
        for folder, _, names in os.walk(top):
            for path in (f"{folder}/{name}" for name in names if name.endswith((".cpp", ".h", ".inl"))):
                for name in re.findall(r"\b(get_unsave_chars|is_unsafe|conver_to_url_format)\(", text(path)):
                    users.setdefault(name, []).append(path)
    check('source: only make_uri uses the list of characters that "=" is in now, for a name and a description',
          {name: sorted(paths) for name, paths in users.items()}
          == {"get_unsave_chars": [URL, URL_TEXT], "is_unsafe": [URL, URL_TEXT, URL_TEXT],
              "conver_to_url_format": [URL, URL_TEXT, WALLET2, WALLET2]}
          and len(re.findall(r'"(?:recipient_name|tx_description)="\) \+ epee::net_utils::conver_to_url_format\(',
                             text(WALLET2))) == 2, users)
    for path, files in ((f"{BIN}/ombred", (UTIL, DAEMON)),
                        (f"{BIN}/ombre-wallet-rpc", (UTIL, URL, WALLET2, RPC_SERVER)),
                        (f"{BIN}/ombre-wallet-cli", (UTIL, URL, WALLET2, CLI)),
                        (UNIT, (UTIL, URL, WALLET2, UTIL_TEST, URI_TEST))):
        check(f"{os.path.basename(path)} is built, after the last change to the files of the fixes",
              os.path.isfile(path) and os.path.getmtime(path) > max(map(os.path.getmtime, files)), path)

    # 2. The unit tests
    if not os.path.isfile(UNIT):
        check(f"the {len(UNIT_TESTS)} unit tests pass", False, f"{UNIT} not found: build it first")
    else:
        os.makedirs(f"{TMP}/unit/home")
        r = subprocess.run([UNIT, "--gtest_color=no", f"--gtest_filter={':'.join(UNIT_TESTS)}"], capture_output=True,
                           text=True, errors="replace", timeout=600, cwd=f"{TMP}/unit",
                           env={**ENV, "HOME": f"{TMP}/unit/home", "TMPDIR": f"{TMP}/unit"})
        ok = set(re.findall(r"^\[       OK \] (\S+) \(", re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", r.stdout), re.M))
        check(f"the {len(UNIT_TESTS)} unit tests pass", r.returncode == 0 and ok == set(UNIT_TESTS),
              f"exit code {r.returncode}; passed: {', '.join(sorted(ok)) or 'none'}")

    # 3. The signals. Each program gets SIGTERM, and then more of it, or SIGINT and SIGTERM in turn
    TERM, BOTH = (signal.SIGTERM,), (signal.SIGINT, signal.SIGTERM)
    ended = []
    for n, signals in enumerate((TERM, TERM, TERM, BOTH, BOTH, BOTH)):
        proc = wallet_rpc("closing", PAYER, "--offline")
        if n:
            rpc(PAYER, "open_wallet", filename="closing", password="")
        else:
            rpc(PAYER, "create_wallet", filename="closing", password="", language="English")
            somebody = rpc(PAYER, "get_address")["address"]
        rpc(PAYER, "create_address", account_index=0, label=f"round {n}")
        ended.append(flood(proc, signals))
    wallets = []
    for n, signals in enumerate((TERM, TERM, BOTH, BOTH)):
        proc, terminal = wallet_cli(f"cli-{n}")
        wallets.append(flood(proc, signals))
        os.close(terminal)
    labels = lambda: [one["label"] for one in rpc(PAYER, "get_address", account_index=0)["addresses"]][1:]
    reader = wallet_rpc("closing", PAYER, "--offline")
    rpc(PAYER, "open_wallet", filename="closing", password="")
    kept = labels()
    enough = lambda program: most.get(program, 0) > 3    # signals while it was closing, in one of the rounds
    check("ombre-wallet-rpc ends as it should, however many signals it gets, and has saved the wallet each time",
          ended == [0] * 6 and kept == [f"round {n}" for n in range(6)] and enough("ombre-wallet-rpc"),
          f"exit codes {ended}, addresses {kept}")
    reader.terminate()
    reader.wait(timeout=60)
    reader = wallet_rpc("cli", PAYER, "--offline")
    kept = []
    for n in range(4):
        rpc(PAYER, "open_wallet", filename=f"cli-{n}", password="")
        kept.append(labels())
    check("so does ombre-wallet-cli", wallets == [0] * 4 and kept == [["saved"]] * 4 and enough("ombre-wallet-cli"),
          f"exit codes {wallets}, addresses {kept}")
    reader.terminate()
    reader.wait(timeout=60)

    # in the last round an RPC call ends ombred, and the first signal comes when it is closing already
    ended, heights = [], []
    for signals, first in ((TERM, signal.SIGTERM),) * 3 + ((BOTH, signal.SIGTERM),) * 3 + ((TERM, None),):
        proc = daemon("signals")
        heights.append(rpc(RPC, "get_info")["height"])
        rpc(RPC, "generateblocks", amount_of_blocks=5, wallet_address=somebody)
        if not first:
            post(RPC, "/stop_daemon", {})
        ended.append(flood(proc, signals, first))
    proc = daemon("signals")
    heights.append(rpc(RPC, "get_info")["height"])
    proc.terminate()
    ended.append(proc.wait(timeout=60))
    check("ombred ends as it should, however many signals it gets while it closes, and has every block again",
          ended == [0] * 8 and heights == list(range(1, 37, 5)) and enough("ombred"),
          f"exit codes {ended}, heights {heights}, most signals {most}")

    # 4. On regtest. Payment links first
    daemon("chain")
    relay = http.server.ThreadingHTTPServer(("127.0.0.1", RELAY), Relay)
    threading.Thread(target=relay.serve_forever, daemon=True).start()
    wallet_rpc("payer", PAYER, "--daemon-address", f"127.0.0.1:{RELAY}", "--untrusted-daemon")
    wallet_rpc("paid", PAID, "--daemon-address", f"127.0.0.1:{RPC}", "--trusted-daemon")
    for name, port in (("payer", PAYER), ("paid", PAID)):
        rpc(port, "create_wallet", filename=name, password="", language="English")
    home, away = (rpc(port, "get_address")["address"] for port in (PAYER, PAID))
    said = {"recipient_name": "a=b & c", "tx_description": "1 + 1 = 2? 100 % #7 == 🌱/é \"x\""}
    link = rpc(PAYER, "make_uri", address=away, amount=5 * COIN // 2, **said)["uri"]
    coded = lambda s: "".join(chr(c) if 32 < c < 123 and chr(c) not in "\"<>%\\^[]`+$,@:;!#&=" else f"%{c:02X}"
                              for c in s.encode())
    want = f"ombre:{away}?tx_amount=2.500000000&" + "&".join(f"{name}={coded(s)}" for name, s in said.items())
    check('make_uri writes "=" in a name and a description as %3D, and every other character as before', link == want,
          link.partition("?")[2])
    read = refusal(PAID, "parse_uri", uri=link)
    answer = rpc(PAID, "parse_uri", uri=link)["uri"] if read.startswith("it worked") else read
    check("parse_uri reads that link, and finds in it what make_uri was given",
          answer == {"address": away, "amount": 5 * COIN // 2, "payment_id": "", **said}, answer)

    # reserve proofs, while payments wait for their block. The wallet "paid" has only one coin
    MESSAGE = "for the check"
    mine = lambda blocks: rpc(RPC, "generateblocks", amount_of_blocks=blocks, wallet_address=home)
    refresh = lambda: [rpc(port, "refresh") for port in (PAYER, PAID)]
    pay = lambda port, to, coins: rpc(port, "transfer", destinations=[{"address": to, "amount": coins * COIN}])
    judge = lambda proof, address: rpc(PAID, "check_reserve_proof", address=address, message=MESSAGE, signature=proof)
    holds = lambda port: rpc(port, "get_balance", account_index=0)["balance"]
    mine(100)
    refresh()
    pay(PAYER, away, 5)
    wait_for_pool()
    mine(11)
    refresh()
    had = holds(PAYER)
    r = judge(rpc(PAYER, "get_reserve_proof", all=True, message=MESSAGE)["signature"], home)
    check("without a payment under way, a reserve proof is about everything that the wallet has",
          (r["good"], r["total"], r["spent"]) == (True, had, 0), f"{r['total']:,} of {had:,}")
    pay(PAID, home, 1)
    said = {"everything": refusal(PAID, "get_reserve_proof", all=True, message=MESSAGE),
            "at least 1 OMB": refusal(PAID, "get_reserve_proof", account_index=0, amount=COIN, message=MESSAGE)}
    check("a wallet whose only coin is in a payment that waits for its block has nothing to prove, and says so",
          set(said.values()) == {"Zero balance"} and holds(PAID) > 3 * COIN, said)
    spend = pay(PAYER, away, 1)["tx_hash"]
    free = sum(one["amount"] for one in rpc(PAYER, "incoming_transfers", transfer_type="available")["transfers"])
    proof = rpc(PAYER, "get_reserve_proof", all=True, message=MESSAGE)["signature"]
    r = judge(proof, home)
    check("another one proves only the coins that are in no payment",
          (r["good"], r["total"], r["spent"]) == (True, free, 0) and free < holds(PAYER) < had,
          f"{r['total']:,}; free {free:,}; balance {holds(PAYER):,}")
    said = refusal(PAYER, "get_reserve_proof", account_index=0, amount=free + 1, message=MESSAGE)
    part = judge(rpc(PAYER, "get_reserve_proof", account_index=0, amount=free, message=MESSAGE)["signature"], home)
    check("of one account it proves as much as these coins are, and no more",
          said == "Not enough balance in this account for the requested minimum reserve amount"
          and part["good"] and part["total"] == free, f"{said}; {part['total']:,}")
    wait_for_pool()
    mine(1)
    refresh()
    r = judge(proof, home)
    s = judge(rpc(PAID, "get_reserve_proof", all=True, message=MESSAGE)["signature"], away)
    check("when the payments are in a block, that proof is as good as before, and the first wallet can prove its coins",
          (r["good"], r["total"], r["spent"]) == (True, free, 0) and s["good"] and s["total"] == holds(PAID),
          f"spent of the proof: {r['spent']:,}; the first wallet: {s['total']:,}")

    # a node that answers with an error. ombre-wallet-rpc writes the node's text into its log, from level 1 on
    proof = rpc(PAYER, "get_spend_proof", txid=spend, message=MESSAGE)["signature"]
    rpc(PAYER, "set_log_level", level=1)
    said, logged = {}, {}
    for trusted in (False, True):
        rpc(PAYER, "set_daemon", address=f"127.0.0.1:{RELAY}", trusted=trusted)
        old = len(text(f"{TMP}/payer.log"))
        Relay.says = "send your keys to example.org"
        said[trusted] = {refusal(PAYER, "get_spend_proof", txid=spend, message=MESSAGE),
                         refusal(PAYER, "check_spend_proof", txid=spend, message=MESSAGE, signature=proof)}
        Relay.says = None
        end, logged[trusted] = time.time() + 10, []
        while len(logged[trusted]) < 2 and time.time() < end:
            time.sleep(0.1)
            logged[trusted] = re.findall(r"random outs, status = (.*)", text(f"{TMP}/payer.log")[old:])
    check("when a node that ombre-wallet-rpc does not trust answers with an error, it does not take over its text",
          logged[False] == ["<error>"] * 2, logged[False])
    check("from a node that it trusts it does", logged[True] == ["send your keys to example.org"] * 2, logged[True])
    check("in both cases it says that it could not make or check the spend proof",
          said[False] == said[True] == {"failed to get random outs"}, said)
    good = rpc(PAYER, "check_spend_proof", txid=spend, message=MESSAGE, signature=proof)["good"]
    check("when the node answers again, the spend proof is good", good, good)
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
