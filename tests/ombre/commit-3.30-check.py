#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.30 check. Standard library only; needs Python 3.15 or newer.
# Commit 3.30 brings eighteen fixes that Monero has made in its master since October 2026, most of them in December. The
# unit tests try them one by one, and also the freeze of programs that read the node's database while it grows. This check
# tries with the real programs what their users see:
#   1. source: the changes are in place, and the programs are built after them;
#   2. ombred says that --sync-pruned-blocks needs --fast-block-sync, and does not start without it;
#   3. a node sends its own transactions over Tor, but has no connection there. It no longer marks them as sent, and
#      relay_tx says so. Without --tx-proxy the same transaction gets to the other node, and into a block, whose fee
#      get_coinbase_tx_sum knows;
#   4. a wallet pays through a node that lies about the rules of the chain. What it sends there has rings of 16 all the
#      same. Before, such a node got smaller rings, and could guess more easily which output is the real one.
# Everything runs on 127.0.0.1, on regtest and on a stagenet of its own. It takes less than a minute.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.30-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.30-check.py build/release/bin)
import sys

if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import argparse, http.server, json, os, re, shutil, subprocess, tempfile, threading, time
import urllib.request

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs")
args = p.parse_args()
BIN = os.path.abspath(args.bin)
WALLET2 = "src/wallet/wallet2.cpp"
# file: what the commit puts there, once
CHANGES = {
    "src/blockchain_db/lmdb/db_lmdb.cpp": ("    lmdb_resized(mdb_txn_env(txn), 1);\n", "  // Ombre: give up our own place before we ask for the gate."),
    "src/cryptonote_core/cryptonote_core.cpp": ("get_pruned_tx_blob(tx_hash, tx_blob)", "--sync-pruned-blocks requires --fast-block-sync"),
    "src/cryptonote_core/blockchain.h": ("    mutable epee::critical_section m_invalid_blocks_lock;\n",),
    "src/cryptonote_protocol/cryptonote_protocol_handler.inl": ("::get_needed_pruning_stripes(", "::can_sync_pruned_blocks("),
    "src/cryptonote_protocol/block_queue.cpp": ("    const uint64_t next_unpruned_height = ",),
    "src/p2p/net_node.inl": ("    if (m_network_zones.size() == 1)\n", ".set_peer_just_seen(*peer_id, "),
    "src/rpc/core_rpc_server.cpp": ('std::string("transaction not relayed: ")',),
    "src/multisig/multisig_account_kex_impl.cpp": ("pubkey_origins_map.size() == expected_distinct_pubkeys",),
    "contrib/epee/include/net/abstract_tcp_server2.inl": ("    const bool running = m_state.status == status_t::RUNNING;\n",),
    WALLET2: (
        "bool wallet2::locally_requires_ring_size_16() const\n",
        "void wallet2::prepare_generate(",
        "void check_output_indices(",
        "  m_skip_to_height = std::min(m_skip_to_height, height);\n",
    ),
}
RPC = 28720  # first port
TOR, COIN, RING_SIZE, FAR = "tor,127.0.0.1:9", 10**9, 16, 10**9
ENV = {**os.environ, "LANG": "en", "OMBRE_RANDOMX_UMASK": "4"}  # a miner needs no RandomX dataset of 2 GB here
OPEN = urllib.request.build_opener(urllib.request.ProxyHandler({}))
results, programs = [], []


def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))
    return ok


def text(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", f.read())


def until(test, seconds):
    end = time.monotonic() + seconds
    while not (found := test()) and time.monotonic() < end:
        time.sleep(0.05)
    return found


class Program:
    """One of Ombre's programs with an RPC server."""

    def __init__(self, name, port, *command):
        self.name, self.port, self.command, self.proc, self.output = name, port, command, None, f"{TMP}/{name}.out"
        programs.append(self)

    def start(self, *options):
        with open(self.output, "a") as f:
            self.proc = subprocess.Popen([*self.command, *options], stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, env=ENV)

        def answers():
            if self.proc.poll() is not None:
                raise RuntimeError(f"{self.name} stopped with exit code {self.proc.returncode}: {text(self.output)[-300:]}")
            try:
                return self.rpc("get_version")
            except OSError:
                return None

        if not until(answers, 120):
            raise RuntimeError(f"no RPC answer from {self.name} within 120 s")
        return self

    def ask(self, path, **params):
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}/{path}", json.dumps(params).encode())
        with OPEN.open(request, timeout=600) as answer:
            return json.load(answer)

    def rpc(self, method, **params):
        answer = self.ask("json_rpc", jsonrpc="2.0", id="0", method=method, params=params)
        if "error" in answer:
            raise RuntimeError(f"{self.name}, {method}: {answer['error']['message']}")
        return answer["result"]

    def attempt(self, method, **params):
        """The result, and why there is none."""
        try:
            return self.rpc(method, **params), ""
        except RuntimeError as e:
            return {}, str(e)

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=120)
        return self


def node(name, *options):
    port = RPC + 2 * len(programs)
    command = [f"{BIN}/ombred", *options, "--fixed-difficulty", "1", "--data-dir", f"{TMP}/{name}", "--no-igd", "--no-zmq", "--non-interactive"]
    command += ["--p2p-bind-ip", "127.0.0.1", "--p2p-bind-port", str(port + 1), "--rpc-bind-port", str(port), "--allow-local-ip"]
    return Program(name, port, *command)


def wallet(name, daemon_port, *options):
    port = RPC + 2 * len(programs)
    os.makedirs(f"{TMP}/{name}")
    command = [f"{BIN}/ombre-wallet-rpc", *options, "--daemon-address", f"127.0.0.1:{daemon_port}", "--trusted-daemon", "--rpc-bind-port", str(port)]
    command += ["--disable-rpc-login", "--wallet-dir", f"{TMP}/{name}", "--shared-ringdb-dir", f"{TMP}/{name}/rings", "--no-initial-sync"]
    program = Program(name, port, *command).start()
    program.rpc("create_wallet", filename=name, password="", language="English")
    program.rpc("auto_refresh", enable=False)
    return program


def ring_sizes(blob):
    """How many outputs each input of a transaction names."""
    at, sizes = 0, []

    def number():
        nonlocal at
        value = shift = 0
        while True:
            value |= (blob[at] & 127) << shift
            at, shift = at + 1, shift + 7
            if blob[at - 1] < 128:
                return value

    number(), number()  # version, unlock time
    for _ in range(number()):
        at += 1  # the kind of input
        number()  # amount
        sizes.append(number())
        for _ in range(sizes[-1]):
            number()
        at += 32  # key image
    return sizes


class Liar(http.server.BaseHTTPRequestHandler):
    """Passes everything on to an honest ombred, but says that version 15 of the rules, with its rings of 16, is far away.
    It keeps the sizes of the rings in the transactions that it gets."""

    protocol_version, lies, sizes, honest = "HTTP/1.1", 0, [], None

    def do_POST(self):
        question = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.path in ("/sendrawtransaction", "/send_raw_transaction"):
            Liar.sizes += ring_sizes(bytes.fromhex(json.loads(question)["tx_as_hex"]))
        request = urllib.request.Request(f"http://127.0.0.1:{Liar.honest.port}{self.path}", question)
        with OPEN.open(request, timeout=600) as answer:
            data = answer.read()
        if b'"hard_fork_info"' in question and json.loads(question)["params"].get("version") == 15:
            info = json.loads(data)
            info["result"]["earliest_height"] = FAR
            data, Liar.lies = json.dumps(info).encode(), Liar.lies + 1
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        pass


if not os.path.isfile(WALLET2):
    sys.exit(f"{WALLET2} not found: run this from the Ombre source folder")
TMP = tempfile.mkdtemp(prefix="ombre-3.30-")
server = None
try:
    # 1. Source
    problems = [f"{path}: {n} times instead of once: {s.strip()[:60]!r}" for path, wanted in CHANGES.items() for s in wanted if (n := text(path).count(s)) != 1]
    check("source: the fixes are in place", not problems, "; ".join(problems[:3]))
    built = [f"{BIN}/{name}" for name in ("ombred", "ombre-wallet-rpc")]
    ok = all(os.path.isfile(name) and os.path.getmtime(name) > max(map(os.path.getmtime, CHANGES)) for name in built)
    check("ombred and ombre-wallet-rpc are built, after the last change to these files", ok, BIN)

    # 2. Pruned blocks
    command = [f"{BIN}/ombred", "--regtest", "--offline", "--data-dir", f"{TMP}/pruned", "--sync-pruned-blocks", "--fast-block-sync", "0"]
    command += ["--no-zmq", "--non-interactive", "--rpc-bind-port", str(RPC - 2), "--p2p-bind-port", str(RPC - 1)]
    try:
        r = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30, env=ENV)
        code, output = r.returncode, r.stdout + r.stderr
    except subprocess.TimeoutExpired:
        code, output = 0, ""
    ok = code != 0 and "--sync-pruned-blocks requires --fast-block-sync to be enabled" in output
    check("ombred refuses --sync-pruned-blocks without --fast-block-sync, and says why", ok, "" if ok else "it has started" if not code else output[-200:])

    # 3. Tor without a connection
    other = node("other", "--regtest").start()
    daemon = node("tor", "--regtest", "--keep-fakechain", "--add-exclusive-node", f"127.0.0.1:{other.port + 1}").start("--tx-proxy", TOR)
    payer = wallet("payer", daemon.port)
    home = payer.rpc("get_address")["address"]

    def both_have_all_blocks():
        states = [n.ask("get_info") for n in (daemon, other)]
        return all(state["synchronized"] for state in states) and states[0]["height"] == states[1]["height"]

    def in_pool(which):
        """Whether this node has the payment, and has marked it as sent."""
        return {tx["id_hash"]: tx["relayed"] for tx in which.ask("get_transaction_pool").get("transactions", [])}.get(paid["tx_hash"])

    connected = until(both_have_all_blocks, 60)
    daemon.rpc("generateblocks", amount_of_blocks=100, wallet_address=home)
    connected = connected and until(both_have_all_blocks, 60)
    payer.rpc("refresh")
    paid = payer.rpc("transfer", destinations=[{"address": home, "amount": COIN}])
    time.sleep(1)
    ok = connected and in_pool(daemon) is False and in_pool(other) is None
    check("a payment that cannot leave over Tor is not marked as sent", ok, f"{in_pool(daemon)}, {in_pool(other)}")
    _, error = daemon.attempt("relay_tx", txids=[paid["tx_hash"]])
    check("relay_tx says that it was not relayed", f"transaction not relayed: {paid['tx_hash']}" in error and not in_pool(daemon), error)
    daemon.stop().start()
    until(both_have_all_blocks, 60)
    _, error = daemon.attempt("relay_tx", txids=[paid["tx_hash"]])
    ok = not error and until(lambda: in_pool(daemon) and in_pool(other) is not None, 30)
    check("without --tx-proxy the same transaction gets to the other node", ok, error)
    daemon.rpc("generateblocks", amount_of_blocks=1, wallet_address=home)
    header = daemon.rpc("get_last_block_header")["block_header"]
    sums = daemon.rpc("get_coinbase_tx_sum", height=header["height"], count=1)
    ok = header["num_txes"] == 1 and sums["fee_amount"] == paid["fee"] and sums["emission_amount"] + paid["fee"] == header["reward"]
    check("get_coinbase_tx_sum knows the fee in its block", ok, f"{sums['fee_amount']} of {header['reward']}")

    # 4. A node that lies
    Liar.honest = node("honest", "--stagenet", "--offline").start()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Liar)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    owner = wallet("owner", server.server_port, "--stagenet")
    home = owner.rpc("get_address")["address"]
    Liar.honest.ask("start_mining", miner_address=home, threads_count=1, do_background_mining=False, ignore_battery=True)
    mined = until(lambda: Liar.honest.ask("get_info")["height"] > 100, 300)
    Liar.honest.ask("stop_mining")
    owner.rpc("refresh")
    owner.attempt("transfer", destinations=[{"address": home, "amount": COIN}])  # no honest node takes it: the lie is also about view tags
    ok = mined and Liar.lies and Liar.sizes and set(Liar.sizes) == {RING_SIZE}
    check("a node that denies the rings of 16 gets them all the same", ok, f"rings of {Liar.sizes} after {Liar.lies} lie(s)")
finally:
    if server:
        server.shutdown()
    for program in programs[::-1]:
        program.stop()
    if all(results):
        shutil.rmtree(TMP, ignore_errors=True)
    else:
        print(f"      the logs are in {TMP}")

passed = sum(results)
print(f"\nALL {passed} CHECKS PASSED" if passed == len(results) else f"\n{len(results) - passed} of {len(results)} checks FAILED")
sys.exit(passed != len(results))
