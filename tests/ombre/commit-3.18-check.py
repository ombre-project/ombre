#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.18 check, version 2 (it waits until ombred can put the payments into a block). Standard library only; needs
# Python 3.15 or newer.
# Commit 3.18 brings six fixes from Monero's master to Ombre's wallets, for proofs, signatures and keys. Monero's 0.18
# releases up to v0.18.5.5 do not have them:
#   - pull request #11565, by selsta: a proof of a payment that came in (InProof) held the wallet's shared secret for
#     every key in the transaction. Whoever makes a transaction chooses those keys. They could put the key of another
#     transaction there, and learn from the proof what that one paid to the wallet. Now a proof holds the secret of the
#     output that the address received, and random points in place of the others;
#   - #11655, by Thomas: no InProof for a transaction that the wallet itself has sent;
#   - #11708, by selsta: a spend proof needs the keys of a ring from the node. One that was no key ended the wallet's
#     program. Now that is an error like any other. A wallet that signs offline looks for such keys, too, in rings
#     without RingCT;
#   - #11675, by Samy: a wallet that can only watch wrote a signature all the same, and it was wrong. Now it says that
#     it does not have the key;
#   - #11560, by selsta: no zero bytes in the message of a reserve proof;
#   - #9859, by StrawberryChocolateFudge: generate_from_keys took keys that do not belong to the address.
# The check:
#   1. source: the fixes are in place, as Monero has them, and the programs are built after them. #11675 is also in the
#      public wallet API (signMessage), which none of these programs uses: here it is only looked at;
#   2. the unit tests for signatures and for false ring members pass;
#   3. on regtest, with a wallet that pays and one that is paid: what is in the proofs, computed here from the view key
#      and the transaction's keys, and what ombre-wallet-rpc and ombre-wallet-cli refuse, with the reason they give.
#      What was right before still is. A relay between the paying wallet and the daemon plays the node that lies.
# The daemon runs on regtest, offline, with RPC port 47957 and P2P port 47956. The relay uses port 47958, the wallets
# 47959 and 47960.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.18-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.18-check.py build/release/bin)
# --build FOLDER is the test build folder that holds unit_tests (default build/tests).
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import argparse, http.client, http.server, json, os, re, shutil, subprocess, tempfile, threading, time, urllib.request

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs")
p.add_argument("--build", default="build/tests", help="test build folder (default build/tests)")
args = p.parse_args()
BIN = os.path.abspath(args.bin)
UNIT = os.path.abspath(os.path.join(args.build, "tests", "unit_tests", "unit_tests"))
WALLET2, RPC_SERVER, API = "src/wallet/wallet2.cpp", "src/wallet/wallet_rpc_server.cpp", "src/wallet/api/wallet.cpp"
COLD, UNIT_TEST = "src/wallet/pending_tx_validation.cpp", "tests/unit_tests/wallet_storage.cpp"
PROOFS, SIGNING = "tests/functional_tests/proofs.py", "tests/functional_tests/sign_message.py"
if not os.path.isfile(WALLET2):
    sys.exit(f"{WALLET2} not found: run this from the Ombre source folder")
SENT = "InProofs are not allowed for transactions sent by this wallet."
NO_KEY = "Wallet does not have the requested message signing key"
FALSE_KEY = "Daemon returned invalid output public key"
ZERO_BYTE = "Reserve proof message must not contain NUL bytes"
WRONG_VIEW, WRONG_SPEND = (f"{which} secret key does not match main address" for which in ("view", "spend"))
UNIT_TESTS = ("wallet_sign.requires_the_selected_private_key",
              "wallet_sign.refuses_unsigned_transactions_with_an_invalid_ring_member")
# file: (what the fixes put there, what they removed)
FIXES = {
    WALLET2: (("      if (i > tx.vout.size() || !has_received(shared_secret[i], i - 1, i))\n",
               "    if (!main_received)\n    {\n      shared_secret[0] = rct::rct2pk(rct::pkGen());\n",
               "_IF(spends_one_of_ours(tx) || get_tx_key_cached(txid, tx_key, additional_tx_keys), error::",
               SENT, FALSE_KEY, NO_KEY, ZERO_BYTE),
              ("      check_tx_key_helper(tx, derivation, {}, address, received);\n      return received > 0;\n",)),
    COLD: (('"sanity_check_unsigned_tx: invalid ring member public key"',), ()),
    RPC_SERVER: ((WRONG_VIEW, WRONG_SPEND, "      res.signature = m_wallet->sign(req.data, signature_type, "),
                 ("\n    res.signature = m_wallet->sign(req.data, signature_type, ",)),
    API: (("        if (wallet_address != info.address) {\n",), ()),
    UNIT_TEST: (tuple(f"TEST({name.replace('.', ', ')})\n" for name in UNIT_TESTS), ()),
    PROOFS: (("    def check_tx_proof_sent_tx(self):\n",), ()),
    SIGNING: (("    def check_view_only_signing(self):\n",), ()),
}
P2P, RPC, RELAY, PAYER, PAID = 47956, 47957, 47958, 47959, 47960
COIN = 10**9
MESSAGE = "for the check"
ENV = {**os.environ, "LANG": "en"}
TMP = tempfile.mkdtemp(prefix="ombre-3.18-")
procs, results = [], []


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


def call(port, method, **params):
    """The whole JSON-RPC answer: "result" or "error"."""
    return post(port, "/json_rpc", {"jsonrpc": "2.0", "id": "0", "method": method, "params": params})


def rpc(port, method, **params):
    r = call(port, method, **params)
    if "error" in r:
        raise RuntimeError(f"{method}: {r['error'].get('message')}")
    return r["result"]


def refusal(port, method, **params):
    """Why a method did not work, or what it answered if it did, or that the program is gone."""
    try:
        r = call(port, method, **params)
    except (OSError, http.client.HTTPException) as e:
        return f"no answer: {type(e).__name__}"
    return r["error"]["message"] if "error" in r else f"it worked: {json.dumps(r['result'])[:80]}"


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
    while not all(tx["relayed"] for tx in post(RPC, "/get_transaction_pool", {}).get("transactions", [])):
        if time.time() > end:
            raise RuntimeError("ombred did not pass on a payment of its pool within 30 s")
        time.sleep(0.05)


def start(cmd, log):
    with open(log, "w") as f:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, env=ENV)
    procs.append(proc)
    return proc


def wallet_rpc(name, port, node):
    os.makedirs(f"{TMP}/{name}")
    proc = start([f"{BIN}/ombre-wallet-rpc", "--daemon-address", f"127.0.0.1:{node}", "--trusted-daemon",
                  "--daemon-ssl", "disabled", "--rpc-bind-port", str(port), "--disable-rpc-login",
                  "--wallet-dir", f"{TMP}/{name}", "--log-file", f"{TMP}/{name}.log",
                  "--shared-ringdb-dir", f"{TMP}/{name}-ringdb", "--non-interactive"], f"{TMP}/{name}.txt")
    wait_rpc(proc, port, "get_version")
    rpc(port, "auto_refresh", enable=False)              # it refreshes only when this check says so
    rpc(port, "create_wallet", filename=name, password="", language="English")
    return proc


class Relay(http.server.BaseHTTPRequestHandler):
    """Hands everything on between a wallet and the daemon. While it lies, one of the keys in an answer of
    /get_outs.bin is none: no point of the curve has these 32 bytes. It is one in the middle, since the first or the
    last is often the wallet's own on this short chain, and without its own key it stops for another reason."""
    protocol_version = "HTTP/1.1"
    lies = False
    KEY = b"\x03key\x0a\x80"                             # in epee's binary format: the name, a string, of 32 bytes

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        req = urllib.request.Request(f"http://127.0.0.1:{RPC}{self.path}", body,
                                     {"Content-Type": self.headers.get("Content-Type", "application/json")})
        with urllib.request.urlopen(req, timeout=600) as r:
            answer, kind = r.read(), r.headers.get("Content-Type", "application/json")
        if Relay.lies and self.path == "/get_outs.bin":
            places = [found.end() for found in re.finditer(re.escape(self.KEY), answer)]
            at = places[len(places) // 2]
            answer = answer[:at] + b"\xff" * 32 + answer[at + 32:]
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    def log_message(self, *args):
        pass


# ---------------------------------------------------------------- what a proof has in it
Q = 2**255 - 19                                          # ed25519: x*x*(-1) + y*y = 1 + D*x*x*y*y modulo Q
D = -121665 * pow(121666, -1, Q) % Q
B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def point(data):
    n = int.from_bytes(data, "little")
    y, sign = n & (2**255 - 1), n >> 255
    u, v = (y * y - 1) % Q, (D * y * y + 1) % Q
    x = u * v**3 * pow(u * v**7, (Q - 5) // 8, Q) % Q
    if (v * x * x - u) % Q:
        x = x * pow(2, (Q - 1) // 4, Q) % Q
    return (Q - x if x & 1 != sign else x), y


def add(a, b):
    (x1, y1), (x2, y2) = a, b
    k = D * x1 * x2 * y1 * y2
    return (x1 * y2 + x2 * y1) * pow(1 + k, -1, Q) % Q, (y1 * y2 + x1 * x2) * pow(1 - k, -1, Q) % Q


def times(k, a):
    r = (0, 1)
    while k:
        if k & 1:
            r = add(r, a)
        a, k = add(a, a), k >> 1
    return r


def shared_secret(view_key, tx_key):
    """view key * transaction key: what both sides of a payment know, and nobody else."""
    x, y = times(int.from_bytes(bytes.fromhex(view_key), "little"), point(tx_key))
    return (y | (x & 1) << 255).to_bytes(32, "little")


def base58(code):
    """The bytes of a Monero base58 text without a rest: 11 characters stand for 8 bytes."""
    return b"".join(sum(B58.index(c) * 58 ** (10 - i) for i, c in enumerate(code[n:n + 11])).to_bytes(8, "big")
                    for n in range(0, len(code), 11))


def secrets_in(proof, tx_keys, view_key):
    """The numbers of the transaction's keys (0 is the main one) whose secret a proof tells; how many places it has."""
    body, size = proof[len("InProofV2"):], 44 + 88       # base58 of a secret, 32 bytes, and of a signature, 64 bytes
    places = [base58(body[n:n + 44]) for n in range(0, len(body), size)]
    return {i for i, key in enumerate(tx_keys) if places[i] == shared_secret(view_key, key)}, len(places)


def keys_of(txid):
    """(the main public key and the additional ones, the output keys) of a transaction."""
    tx = json.loads(post(RPC, "/get_transactions", {"txs_hashes": [txid], "decode_as_json": True})["txs"][0]["as_json"])
    extra, main, more, i = bytes(tx["extra"]), None, [], 0
    while i < len(extra) and extra[i] in (1, 2, 4):
        if extra[i] == 1:                                # the key
            main, i = extra[i + 1:i + 33], i + 33
        elif extra[i] == 2:                              # a nonce, such as an encrypted payment ID
            i += 2 + extra[i + 1]
        else:                                            # one more key for each output
            more = [extra[i + 2 + 32 * n:i + 34 + 32 * n] for n in range(extra[i + 1])]
            i += 2 + 32 * len(more)
    return [main, *more], [out["target"]["tagged_key"]["key"] for out in tx["vout"]]


try:
    # 1. Source
    for path, (added, removed) in FIXES.items():
        source = text(path)
        problems = ([f"missing: {s.strip()[:60]!r}" for s in added if source.count(s) != 1]
                    + [f"still there: {s.strip()[:60]!r}" for s in removed if s in source])
        check(f"source: {path} has " + ("the tests" if path.startswith("tests/") else "the fixes"), not problems,
              "; ".join(problems[:3]))
    for path, files in ((f"{BIN}/ombre-wallet-rpc", (WALLET2, COLD, RPC_SERVER)),
                        (f"{BIN}/ombre-wallet-cli", (WALLET2, COLD)), (UNIT, (WALLET2, COLD, UNIT_TEST))):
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

    # 3. On regtest. One transaction pays a subaddress and the main address of the same wallet: it has a key for each of
    #    its outputs beside the main one. Another one pays only the main address, and has only the main key.
    daemon = start([f"{BIN}/ombred", "--regtest", "--offline", "--fixed-difficulty", "1", "--no-zmq",
                    "--non-interactive", "--data-dir", f"{TMP}/daemon", "--rpc-bind-port", str(RPC),
                    "--p2p-bind-port", str(P2P), "--log-level", "0"], f"{TMP}/ombred.txt")
    wait_rpc(daemon, RPC, "get_info")
    relay = http.server.ThreadingHTTPServer(("127.0.0.1", RELAY), Relay)
    threading.Thread(target=relay.serve_forever, daemon=True).start()
    payer, paid = wallet_rpc("payer", PAYER, RELAY), wallet_rpc("paid", PAID, RPC)
    home, away = (rpc(port, "get_address")["address"] for port in (PAYER, PAID))
    aside, sub = (rpc(port, "create_address", account_index=0)["address"] for port in (PAYER, PAID))
    keys = {port: {kind: rpc(port, "query_key", key_type=f"{kind}_key")["key"] for kind in ("view", "spend")}
            for port in (PAYER, PAID)}
    rpc(RPC, "generateblocks", amount_of_blocks=100, wallet_address=home)
    rpc(PAYER, "refresh")

    def pay(*to):
        orders = [{"address": address, "amount": coins * COIN} for address, coins in to]
        return rpc(PAYER, "transfer", destinations=orders)["tx_hash"]

    both, plain, own = pay((sub, 2), (away, 3)), pay((away, 1)), pay((aside, 1))
    wait_for_pool()
    rpc(RPC, "generateblocks", amount_of_blocks=1, wallet_address=home)
    for port in (PAYER, PAID):
        rpc(port, "refresh")
    mined = rpc(RPC, "get_block_header_by_height", height=1)["block_header"]
    about = lambda txid, address, message=MESSAGE: {"txid": txid, "address": address, "message": message}

    # what InProofs tell
    incoming = rpc(PAID, "incoming_transfers", transfer_type="all")["transfers"]
    minor = lambda one: one["subaddr_index"]["minor"]
    tx_keys, outputs = keys_of(both)
    place = {minor(one): 1 + outputs.index(one["pubkey"]) for one in incoming if one["tx_hash"] == both}
    seen, proofs = {}, {}
    for name, txid, address, want, coins in (("subaddress", both, sub, {place[1]}, 2),
                                             ("main address", both, away, {0}, 3),
                                             ("payment with one key", plain, away, {0}, 1)):
        proofs[name] = proof = rpc(PAID, "get_tx_proof", **about(txid, address))["signature"]
        told, places = secrets_in(proof, keys_of(txid)[0], keys[PAID]["view"])
        judged = [rpc(port, "check_tx_proof", **about(txid, address), signature=proof) for port in (PAYER, PAID)]
        seen[name] = {"tells": sorted(told), "of": places, "right": sorted(want),
                      "good": all(j["good"] and j["received"] == coins * COIN for j in judged)}
    check("the transaction to a subaddress and a main address has a main key and one for each output",
          len(tx_keys) == 1 + len(outputs) == 4 and set(place) == {0, 1},
          f"{len(tx_keys)} keys, {len(outputs)} outputs")
    check("an InProof tells the secret of the output that its address received, and of no other key in the transaction",
          all(one["tells"] == one["right"] for one in seen.values()) and seen["subaddress"]["of"] == 4,
          {name: f"key {one['tells']} of {one['of']}" for name, one in seen.items()})
    check("the wallet that paid and the one that was paid call these proofs good, each with its amount",
          all(one["good"] for one in seen.values()), {name: one["good"] for name, one in seen.items()})
    wrong = {"another message": about(both, sub, "for somebody else"), "the other address": about(both, away),
             "another transaction": about(plain, sub)}
    said = {name: call(PAYER, "check_tx_proof", **what, signature=proofs["subaddress"]) for name, what in wrong.items()}
    check("with another message, address or transaction they are bad",
          not any(r.get("result", {}).get("good") for r in said.values()),
          {name: r["error"]["message"] if "error" in r else r["result"]["good"] for name, r in said.items()})

    # InProofs of what the wallet has sent itself
    said = {"change": refusal(PAYER, "get_tx_proof", **about(both, home)),
            "to a subaddress of its own": refusal(PAYER, "get_tx_proof", **about(own, aside))}
    check("ombre-wallet-rpc makes no InProof for a transaction that the wallet has sent, and says why",
          set(said.values()) == {SENT}, said)
    rpc(PAYER, "store")
    os.makedirs(f"{TMP}/cli")
    for ending in ("", ".keys"):
        shutil.copy(f"{TMP}/payer/payer{ending}", f"{TMP}/cli/payer{ending}")
    r = subprocess.run([f"{BIN}/ombre-wallet-cli", "--wallet-file", "payer", "--password", "", "--daemon-address",
                        f"127.0.0.1:{RPC}", "--trusted-daemon", "--log-file", f"{TMP}/cli.log", "--shared-ringdb-dir",
                        f"{TMP}/cli-ringdb", "--command", "get_tx_proof", own, aside, MESSAGE], cwd=f"{TMP}/cli",
                       input="\n" * 4, capture_output=True, text=True, errors="replace", timeout=600, env=ENV)
    printed = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", r.stdout + r.stderr)
    check("ombre-wallet-cli makes none either, and writes no file",
          SENT in printed and not os.path.exists(f"{TMP}/cli/ombre_tx_proof"),
          ([line.strip() for line in printed.splitlines() if line.strip()] or ["nothing"])[-1][:100])
    good = {}
    for name, txid, address, begins, amount in (("mined", mined["miner_tx_hash"], home, "InProofV2", mined["reward"]),
                                                ("sent", both, sub, "OutProofV2", 2 * COIN)):
        proof = rpc(PAYER, "get_tx_proof", **about(txid, address))["signature"]
        r = rpc(PAID, "check_tx_proof", **about(txid, address), signature=proof)
        good[name] = proof.startswith(begins) and r["good"] and r["received"] == amount
    check("for coins that it has mined it still makes an InProof, for a payment to somebody else an OutProof; both are "
          "good", all(good.values()), good)

    # reserve proofs
    said = refusal(PAYER, "get_reserve_proof", all=True, message="a\0b")
    check("a reserve proof cannot have a zero byte in its message", said == ZERO_BYTE, said)
    proof = rpc(PAYER, "get_reserve_proof", all=True, message=MESSAGE)["signature"]
    r = rpc(PAID, "check_reserve_proof", address=home, message=MESSAGE, signature=proof)
    balance = rpc(PAYER, "get_balance", all_accounts=True)["balance"]
    check("without one it is made as before, and is good", r["good"] and r["total"] == balance and not r["spent"],
          f"{r['total']:,} of {balance:,}")

    # keys that do not belong together; the wallet that is open stays open
    made = lambda name, address, view, spend="": dict(filename=name, password="", restore_height=0, address=address,
                                                      viewkey=view, spendkey=spend)
    a, b = keys[PAYER], keys[PAID]
    said = {"the view key of another wallet": (WRONG_VIEW, made("x1", away, a["view"], b["spend"])),
            "the spend key of another wallet": (WRONG_SPEND, made("x2", away, b["view"], a["spend"])),
            "to watch, the view key of another wallet": (WRONG_VIEW, made("x3", away, a["view"])),
            "a subaddress": (WRONG_VIEW, made("x4", sub, b["view"], b["spend"]))}
    said = {name: (refusal(PAID, "generate_from_keys", **what), want) for name, (want, what) in said.items()}
    files = sorted(os.listdir(f"{TMP}/paid"))
    check("generate_from_keys refuses keys that are not those of the address, and says which one",
          all(got == want for got, want in said.values()), {name: got for name, (got, _) in said.items()})
    check("after that no new wallet is there, and the one that was open still is",
          not any(name.startswith("x") for name in files) and rpc(PAID, "get_address")["address"] == away, files)

    # signatures
    signed = {(kind, index): rpc(PAID, "sign", data=MESSAGE, address_index=index, signature_type=kind)["signature"]
              for kind in ("spend", "view") for index in (0, 1)}
    said = {f"{kind} key, address {index}": rpc(PAYER, "verify", data=MESSAGE, address=(away, sub)[index], signature=s)
            for (kind, index), s in signed.items()}
    check("a full wallet signs with either key, for its main address and a subaddress",
          all(r["good"] and name.startswith(r["signature_type"]) for name, r in said.items()),
          {name: r["good"] for name, r in said.items()})
    rpc(PAID, "generate_from_keys", **made("watcher", away, b["view"]))
    watching = rpc(PAID, "get_address")["address"]
    said = {f"{kind or 'no'} type, address {index}": refusal(PAID, "sign", data=MESSAGE, address_index=index,
                                                             signature_type=kind)
            for kind, index in (("", 0), ("spend", 0), ("spend", 1), ("view", 1))}
    check("a wallet that only watches does not sign with a key that it does not have, and says so",
          watching == away and set(said.values()) == {NO_KEY}, said)
    signature = rpc(PAID, "sign", data=MESSAGE, signature_type="view")["signature"]
    r = rpc(PAYER, "verify", data=MESSAGE, address=away, signature=signature)
    check("with the view key of its main address, which it has, it signs rightly", r["good"], r)
    rpc(PAID, "generate_from_keys", **made("again", away, b["view"], b["spend"]))
    signature = rpc(PAID, "sign", data=MESSAGE)["signature"]
    r = rpc(PAYER, "verify", data=MESSAGE, address=away, signature=signature)
    check("generate_from_keys with the right keys makes the wallet of that address, and it signs rightly",
          rpc(PAID, "get_address")["address"] == away and r["good"], r)

    # a node that lies about the ring of a spend proof
    Relay.lies = True
    said = refusal(PAYER, "get_spend_proof", txid=both, message=MESSAGE)
    Relay.lies = False
    check("when the node sends something that is no key, ombre-wallet-rpc says so, and goes on",
          said == FALSE_KEY and payer.poll() is None, f"{said}; exit code {payer.poll()}")
    proof = rpc(PAYER, "get_spend_proof", txid=both, message=MESSAGE)["signature"]
    r = rpc(PAID, "check_spend_proof", txid=both, message=MESSAGE, signature=proof)
    check("with the right keys from the node it makes a spend proof, and it is good", r["good"],
          f"{len(proof)} characters")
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
