#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.29 check. Standard library only; needs Python 3.15 or newer.
# Commit 3.29 repairs two things in the wallet code that came with Monero:
#   - Rings. The wallet keeps the ring of every output that it spends, and takes the same ring if it has to spend the
#     output again. But a deep reorganization can move an output to another place among all outputs of the chain. Then the
#     wallet took a ring without the output, did not ask the node for the output itself, and could not spend it any more.
#     Now it makes a new ring.
#   - TLS. Every client made a certificate before it connected, with a 4096-bit RSA key. That took a second or more for
#     nothing, because no server can know it. Now a client has only the certificate that somebody gives it. And the library
#     for GUI and phone wallets (src/wallet/api) ignored whether the app wants TLS. The unit tests try that one: no program
#     here uses it.
# The check:
#   1. source: the changes are in place, and the programs are built after them;
#   2. a wallet spends eight outputs, and the payment gets lost. When it spends them again, every ring is the same;
#   3. a reorganization moves the eight outputs. The wallet spends them once more, with new rings, and ombred takes it;
#   4. TLS works without a certificate of the wallet's. An ombred that knows only certain wallets refuses this one, and
#      takes one that has the right certificate.
# Everything runs on 127.0.0.1, on regtest. It takes about a minute.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.29-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.29-check.py build/release/bin)
import sys

if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import argparse, hashlib, json, os, re, shutil, ssl, subprocess, tempfile, time
import urllib.request

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs")
args = p.parse_args()
BIN = os.path.abspath(args.bin)
WALLET2, RINGDB, API = "src/wallet/wallet2.cpp", "src/wallet/ringdb.cpp", "src/wallet/api/wallet.cpp"
MINER, SSL, HELPER = "src/cryptonote_basic/miner.cpp", "contrib/epee/src/net_ssl.cpp", "contrib/epee/include/net/net_helper.h"
# file: what the commit puts there, once
CHANGES = {
    WALLET2: ("          existing_rings.erase(it);\n", "          if (!seen_indices.count(i)) // Ombre: ", "          if (!all_outs[i].empty())\n"),
    RINGDB: ("    all_outs.emplace_back();\n    continue;\n",),
    API: ("upper_transaction_size_limit, true, support))\n",),
    MINER: ("height == 1 && m_nettype != UNDEFINED && ",),
    SSL: ("  if (auth.private_key_path.empty() && type == boost::asio::ssl::stream_base::client)\n    return ssl_context;\n",),
    HELPER: ("ssl_options.create_context(boost::asio::ssl::stream_base::client);\n",),
}
NO_OUTPUT, NEW_KEY = "Known ring does not include the spent output", "Generating SSL certificate"
KEY, CERTIFICATE = (os.path.abspath(f"tests/data/ssl/test.{kind}") for kind in ("key", "crt"))  # public, only for tests
P2P, RPC, WALLETS = 28600, 28640, 28680  # first ports
BLOCKS, OUTPUTS, RING_SIZE, COIN = 400, 8, 16, 10**9
ENV = {**os.environ, "LANG": "en"}
TLS = ssl._create_unverified_context()  # ombred's certificate is one that it made itself
TLS.load_cert_chain(CERTIFICATE, KEY)
OPEN = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=TLS))
results, programs = [], []


def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))
    return ok


def text(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", f.read())


class Program:
    """One of Ombre's programs with an RPC server."""

    def __init__(self, name, port, *command):
        self.name, self.port, self.command, self.proc, self.scheme = name, port, command, None, "http"
        self.output = f"{TMP}/{name}.out"
        programs.append(self)

    def start(self, *options):
        self.scheme = "https" if "enabled" in options and "--rpc-ssl" in options else "http"
        with open(self.output, "a") as f:
            self.proc = subprocess.Popen([*self.command, *options], stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, env=ENV)
        end = time.monotonic() + 120
        while time.monotonic() < end:
            if self.proc.poll() is not None:
                raise RuntimeError(f"{self.name} stopped with exit code {self.proc.returncode}: {text(self.output)[-300:]}")
            try:
                self.rpc("get_version")
                return self
            except OSError:
                time.sleep(0.2)
        raise RuntimeError(f"no RPC answer from {self.name} within 120 s")

    def ask(self, path, **params):
        request = urllib.request.Request(f"{self.scheme}://127.0.0.1:{self.port}/{path}", json.dumps(params).encode())
        with OPEN.open(request, timeout=600) as answer:
            return json.load(answer)

    def rpc(self, method, **params):
        answer = self.ask("json_rpc", jsonrpc="2.0", id="0", method=method, params=params)
        if "error" in answer:
            raise RuntimeError(f"{self.name}, {method}: {answer['error']['message']}")
        return answer["result"]

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=120)
        return self


def node(name):
    at = len(programs)
    command = [f"{BIN}/ombred", "--regtest", "--offline", "--fixed-difficulty", "1", "--data-dir", f"{TMP}/{name}", "--no-igd", "--no-zmq"]
    return Program(name, RPC + at, *command, "--non-interactive", "--p2p-bind-port", str(P2P + at), "--rpc-bind-port", str(RPC + at))


def wallet(name, daemon, *options):
    """A new wallet in an ombre-wallet-rpc of its own, whose log is in <name>.log."""
    at = WALLETS + len(programs)
    os.makedirs(f"{TMP}/{name}")
    command = [f"{BIN}/ombre-wallet-rpc", "--daemon-address", f"127.0.0.1:{daemon.port}", "--trusted-daemon", "--rpc-bind-port", str(at)]
    command += ["--disable-rpc-login", "--rpc-ssl", "disabled", "--wallet-dir", f"{TMP}/{name}", "--shared-ringdb-dir", f"{TMP}/{name}/rings"]
    program = Program(name, at, *command, "--no-initial-sync", "--log-level", "2", "--log-file", f"{TMP}/{name}.log").start(*options)
    program.rpc("create_wallet", filename=name, password="", language="English")
    program.rpc("auto_refresh", enable=False)
    return program


def rings(daemon, tx):
    """The places of the outputs in each ring of a transaction, by the key image of the spent output."""
    found = {}
    for source in json.loads(daemon.ask("gettransactions", txs_hashes=[tx], decode_as_json=True)["txs"][0]["as_json"])["vin"]:
        places, last = [], 0
        for offset in source["key"]["key_offsets"]:
            places.append(last := last + offset)
        found[source["key"]["k_image"]] = places
    return found


def own_outputs(owner):
    """Where the wallet's outputs are, by their key images."""
    return {o["key_image"]: o["global_index"] for o in owner.rpc("incoming_transfers", transfer_type="available").get("transfers", [])}


def connects(owner):
    try:
        return "blocks_fetched" in owner.rpc("refresh")
    except RuntimeError:
        return False


def spend_all(owner, address):
    """The transaction that spends all outputs of a wallet, or why there is none."""
    try:
        hashes = owner.rpc("sweep_all", address=address)["tx_hash_list"]
        return hashes[0], f"{len(hashes)} transaction(s)"
    except RuntimeError as e:
        return None, str(e)


if not os.path.isfile(WALLET2):
    sys.exit(f"{WALLET2} not found: run this from the Ombre source folder")
TMP = tempfile.mkdtemp(prefix="ombre-3.29-")
try:
    # 1. Source
    problems = [f"{path}: {n} times instead of once: {s.strip()[:60]!r}" for path, wanted in CHANGES.items() for s in wanted if (n := text(path).count(s)) != 1]
    check("source: rings, TLS clients, the wallet library and the miner's guard are changed", not problems, "; ".join(problems[:3]))
    built = [f"{BIN}/{name}" for name in ("ombred", "ombre-wallet-rpc")]
    ok = all(os.path.isfile(name) and os.path.getmtime(name) > max(map(os.path.getmtime, CHANGES)) for name in built)
    check("ombred and ombre-wallet-rpc are built, after the last change to these files", ok, BIN)

    # 2. A payment gets lost
    daemon = node("node").start()
    payer, owner = wallet("payer", daemon), wallet("owner", daemon)
    home, address = (w.rpc("get_address")["address"] for w in (payer, owner))

    def mine(count):
        # ombred puts a payment into a block only once it has passed it on, a moment after it got it
        end = time.monotonic() + 30
        while not all(tx["relayed"] or tx["do_not_relay"] for tx in daemon.ask("get_transaction_pool").get("transactions", [])):
            if time.monotonic() > end:
                raise RuntimeError("ombred did not pass on a payment of its pool within 30 s")
            time.sleep(0.05)
        daemon.rpc("generateblocks", amount_of_blocks=count, wallet_address=home)
        return daemon.ask("get_info")["height"]

    mine(BLOCKS)
    payer.rpc("refresh")
    paid = payer.rpc("transfer", destinations=[{"address": address, "amount": n * COIN} for n in range(1, OUTPUTS + 1)], get_tx_hex=True)
    block = mine(1) - 1
    mine(12)
    owner.rpc("refresh")
    old_places = own_outputs(owner)
    lost, detail = spend_all(owner, home)
    first = rings(daemon, lost) if lost else {}
    ok = len(old_places) == OUTPUTS and {k: old_places[k] for k in first if old_places[k] in first[k]} == old_places
    check(f"a wallet spends {OUTPUTS} outputs", ok, detail)
    daemon.rpc("flush_txpool")
    owner.rpc("rescan_blockchain", hard=True)
    again, detail = spend_all(owner, home)
    ok = again and again != lost and rings(daemon, again) == first
    check("the payment gets lost, and the next one has the same rings", ok, detail)

    # 3. A reorganization: twenty more blocks are before the payment, and what the wallet sent is lost. The first rings
    # cannot have the new places, because the chain was too short for that.
    daemon.ask("pop_blocks", nblocks=daemon.ask("get_info")["height"] - block)
    daemon.rpc("flush_txpool")
    mine(20)
    daemon.ask("send_raw_transaction", tx_as_hex=paid["tx_blob"], do_not_relay=True)
    mine(15)
    owner.rpc("refresh")
    places = own_outputs(owner)
    ok = places == {k: place + 20 for k, place in old_places.items()}
    check("a reorganization moves the outputs", ok, f"{sorted(old_places.values())[0]} is now {sorted(places.values())[0]}")
    moved, detail = spend_all(owner, home)
    second = rings(daemon, moved) if moved else {}
    ok = second.keys() == places.keys() and all(places[k] in ring and len(set(ring)) == RING_SIZE for k, ring in second.items())
    check("the wallet spends them once more, with rings of 16 that include them", ok, detail)
    warned = len(re.findall(f"WARNING.*{NO_OUTPUT}", text(f"{TMP}/owner.log")))
    check("it says that the known rings are of no use", warned == OUTPUTS, f"{warned} rings")
    mine(1)
    block_of = daemon.ask("gettransactions", txs_hashes=[moved])["txs"][0].get("block_height") if moved else None
    check("and the payment gets into a block", block_of, block_of or "")
    check("neither wallet has made a certificate to talk to ombred", not any(NEW_KEY in text(f"{TMP}/{w}.log") for w in ("payer", "owner")))

    # 4. TLS
    secure, tls = node("secure").start("--rpc-ssl", "enabled"), ("--daemon-ssl", "enabled", "--daemon-ssl-allow-any-cert")
    stranger = wallet("stranger", secure, *tls)
    known = wallet("known", secure, *tls, "--daemon-ssl-private-key", KEY, "--daemon-ssl-certificate", CERTIFICATE)
    ok = connects(stranger) and connects(known) and not any(NEW_KEY in text(f"{TMP}/{w}.log") for w in ("stranger", "known"))
    check("wallets talk TLS with ombred, and have made no certificate either", ok)
    with open(CERTIFICATE) as f:
        fingerprint = hashlib.sha256(ssl.PEM_cert_to_DER_cert(f.read())).hexdigest()
    secure.stop().start("--rpc-ssl", "enabled", "--rpc-ssl-allowed-fingerprints", fingerprint)
    check("an ombred that knows only one certificate takes the wallet that has it, and no other", connects(known) and not connects(stranger))
finally:
    for program in programs[::-1]:
        program.stop()
    if all(results):
        shutil.rmtree(TMP, ignore_errors=True)
    else:
        print(f"      the logs are in {TMP}")

passed = sum(results)
print(f"\nALL {passed} CHECKS PASSED" if passed == len(results) else f"\n{len(results) - passed} of {len(results)} checks FAILED")
sys.exit(passed != len(results))
