#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 2.5c check. Standard library only; needs Python 3.15 or newer. Its clock is ahead of testnet's launch (clock.py).
# tx_sanity_check, run by wallets before they send a transaction and by the daemon's send_raw_transaction, keeps all
# its rules except one for the chain's first 5,760 blocks (4 days): a ring's median member need not be among the
# newest 40% of RingCT outputs. The check builds launch-like conditions on testnet (--fixed-difficulty 1, so a block
# costs one hash): the 9,004-claim block 1, then transactions with 16 outputs each until the chain holds more than
# 10,000 RingCT outputs (where the rules start to apply) at height about 100. Then:
# - the daemon passes a ring of the 16 oldest outputs and logs that it skipped the median rule at that height;
# - the rule that 80% of a ring's members must be distinct is unchanged: 12 distinct of 16 pass, 11 are refused;
# - 10 wallet spends in a row succeed; the wallet and the daemon each log the skip with the same height;
# - at height 5,759 the oldest-outputs ring still passes; at 5,760 the median rule refuses it, a ring of recent
#   outputs passes, and a wallet spend succeeds with no skip logged by the wallet or the daemon.
# The test rings are written into a real transaction that is never relayed: send_raw_transaction runs
# tx_sanity_check before it verifies signatures, so its answer "sanity_check_failed" shows the rule's decision; the
# rewritten transaction then fails verification and never enters the pool.
# Run from the source folder:
#   python3.15 tests/ombre/commit-2.5c-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-2.5c-check.py build/release/bin)
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import importlib.util, json, os, re, shutil, subprocess, tempfile, time, urllib.request

BIN = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "build/release/bin")
TOOL = "utils/ombre/block1.py"
if not os.path.exists(TOOL):
    sys.exit(f"{TOOL} not found: run this from the Ombre source folder, at commit 2.5b or later")
sys.dont_write_bytecode = True                            # no __pycache__ in the source folder
import clock                                              # tests/ombre/clock.py
clock.after_launch()
_spec = importlib.util.spec_from_file_location("block1", TOOL)
b1 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(b1)

VERSION = re.search(r'#define DEF_MONERO_VERSION "([^"]+)"', open("src/version.cpp.in").read())[1]
COIN = 10**9
MIN_HEIGHT = 5_760                                        # TX_SANITY_MEDIAN_MIN_HEIGHT: 4 days of 60-second blocks
SPENDABLE_AGE = 10                                        # CRYPTONOTE_DEFAULT_TX_SPENDABLE_AGE
TESTNET = b1.network_config("testnet")
PORT = TESTNET["rpc_port"]                                # 29744
WALLET_PORT = 29746
L = TESTNET["launch"]
BURN = bytes.fromhex("8130f91ac529e0fc9813944348461b1446de347c70b5f92417e1305542c4d029")  # a key nobody holds
BURN_ADDRESS = b1.address(TESTNET["standard"], BURN, BURN)
SKIP = "not checking the median offset"                   # tx_sanity_check's log line (DEBUG, category verify)
UNIQUE = "amount of unique indices is too low"
MEDIAN = "median offset index is too low"
ENV = {**os.environ, "LANG": "en"}
TMP = tempfile.mkdtemp(prefix="ombre-2.5c-")
DLOG, WLOG = f"{TMP}/testnet.log", f"{TMP}/wallet.log"
procs, results = [], []

def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))

def post(port, path, payload):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/{path}", json.dumps(payload).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.load(r)

def rpc(port, method, params=None):
    return post(port, "json_rpc", {"jsonrpc": "2.0", "id": "0", "method": method, "params": params or {}})

def result(port, method, params=None):
    r = rpc(port, method, params)
    if "error" in r:
        raise RuntimeError(f"{method}: {r['error']}")
    return r["result"]

def wait_rpc(port, method, secs=180):
    end = time.time() + secs
    while time.time() < end:
        try:
            return rpc(port, method)
        except Exception:
            time.sleep(1)
    raise RuntimeError(f"no RPC answer on port {port} within {secs} s")

def start(args, name):
    p = subprocess.Popen(args, stdin=subprocess.DEVNULL, env=ENV,
                         stdout=open(f"{TMP}/{name}.out", "a"), stderr=subprocess.STDOUT)
    procs.append(p)
    return p

def stop(p):
    p.terminate()
    try:
        p.wait(timeout=60)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()

def log_count(path, text):
    with open(path, errors="replace") as f:
        return f.read().count(text)

def logged(path, text, before, n=1):
    """True once the log holds at least n more lines with `text` than `before` (the log is written promptly)."""
    for _ in range(40):
        if log_count(path, text) >= before + n:
            return True
        time.sleep(0.25)
    return False

def height():
    return result(PORT, "get_info")["height"]

def wait_for_pool():
    """ombred puts a payment into a block only once it has passed it on, a moment after it got it: this waits."""
    end = time.time() + 30
    while not all(tx["relayed"] for tx in post(PORT, "get_transaction_pool", {}).get("transactions", [])):
        if time.time() > end:
            raise RuntimeError("ombred did not pass on a payment of its pool within 30 s")
        time.sleep(0.05)

def mine_to(target):
    """Adds blocks that pay a key nobody holds until the chain has `target` blocks."""
    wait_for_pool()
    h = height()
    while h < target:
        t = result(PORT, "get_block_template", {"wallet_address": BURN_ADDRESS, "reserve_size": 0})
        r = rpc(PORT, "submit_block", [t["blocktemplate_blob"]])
        if "error" in r or r["result"].get("status") != "OK":
            raise RuntimeError(f"block {t['height']} was not accepted: {r}")
        h = t["height"] + 1

def mature_outputs():
    """RingCT outputs at least SPENDABLE_AGE blocks deep: the count the daemon's tx_sanity_check compares with."""
    d = result(PORT, "get_output_distribution", {"amounts": [0], "cumulative": True, "binary": False})
    d = d["distributions"][0]                     # blocks start_height .. top; "binary": False gives a JSON list
    return d["distribution"][height() - SPENDABLE_AGE - d["start_height"]]

def with_ring(tx_blob, ring):
    """The one-input transaction `tx_blob` with its ring replaced by the global output indices `ring` (sorted;
    repeats allowed). Everything after the input's key offsets is kept byte for byte."""
    rv, v = b1.read_varint, b1.varint
    version, i = rv(tx_blob, 0)
    unlock, i = rv(tx_blob, i)
    inputs, i = rv(tx_blob, i)
    if inputs != 1 or tx_blob[i] != 0x02:                 # txin_to_key
        raise ValueError("expected a transaction with one txin_to_key input")
    amount, i = rv(tx_blob, i + 1)
    count, i = rv(tx_blob, i)
    if count != len(ring):
        raise ValueError(f"the ring has {count} members, not {len(ring)}")
    for _ in range(count):
        _, i = rv(tx_blob, i)
    offsets = [ring[0]] + [b - a for a, b in zip(ring, ring[1:])]
    return (v(version) + v(unlock) + v(1) + b"\x02" + v(amount) + v(count)
            + b"".join(v(x) for x in offsets) + tx_blob[i:])

def sanity(tx_blob):
    """send_raw_transaction's answer for a rewritten transaction (never valid, so never relayed)."""
    return post(PORT, "send_raw_transaction", {"tx_as_hex": tx_blob.hex(), "do_not_relay": True,
                                               "do_sanity_checks": True})

def answer(r):
    return f"sanity_check_failed {r.get('sanity_check_failed')}, status {r.get('status')}, reason {r.get('reason')!r}"

def passes(r):
    return r.get("sanity_check_failed") is False and r.get("status") != "OK"

def refused(r):
    return r.get("sanity_check_failed") is True and r.get("reason") == "Sanity check failed"

def median_too_low(ring, outputs):
    """tx_sanity_check's median rule, as the daemon applies it, for one ring of distinct indices."""
    s = sorted(set(ring))
    return (s[len(s) // 2 - 1] + s[len(s) // 2]) // 2 < outputs * 6 // 10 if len(s) % 2 == 0 \
        else s[len(s) // 2] < outputs * 6 // 10

try:
    # 1. Programs and source
    head = subprocess.run(["git", "rev-parse", "--short=9", "HEAD"],
                          capture_output=True, text=True, check=True).stdout.strip()
    # a commit with a tag like v2.0.0-p2 goes by that name, see cmake/GitVersion.cmake
    tag_names = subprocess.run(["git", "tag", "-l", "--sort=version:refname", "--points-at", "HEAD"],
                               capture_output=True, text=True, check=True).stdout
    tag_names = re.findall(r"^v[0-9.]+(?:-((?:p|rc)\d\d?))?$", tag_names, re.M)
    head = "release" if "" in tag_names else tag_names[-1] if tag_names else head
    for prog in ("ombred", "ombre-wallet-cli", "ombre-wallet-rpc"):
        out = subprocess.run([f"{BIN}/{prog}", "--version"], capture_output=True, text=True, env=ENV).stdout.strip()
        check(f"{prog} --version is v{VERSION}-{head}", f"(v{VERSION}-{head})" in out, out)

    header_src = open("src/cryptonote_core/tx_sanity_check.h").read()
    rule_src = open("src/cryptonote_core/tx_sanity_check.cpp").read()
    target = int(re.search(r"#define DIFFICULTY_TARGET_V2\s+(\d+)", open("src/cryptonote_config.h").read())[1])
    unique_at = rule_src.find("if (rct_indices.size() < n_indices * 8 / 10)")
    skip_at = rule_src.find("if (blockchain_height < TX_SANITY_MEDIAN_MIN_HEIGHT)")
    check("source: TX_SANITY_MEDIAN_MIN_HEIGHT is 4 days of blocks, 5,760 at 60 s; the skip comes after the "
          "distinct-members rule; the daemon and the wallet pass the chain height",
          "constexpr uint64_t TX_SANITY_MEDIAN_MIN_HEIGHT = 4 * 24 * 60 * 60 / DIFFICULTY_TARGET_V2;" in header_src
          and 4 * 24 * 60 * 60 // target == MIN_HEIGHT and 0 < unique_at < skip_at
          and "get_num_mature_outputs(0), m_core.get_current_blockchain_height())"
          in open("src/rpc/core_rpc_server.cpp").read()
          and "std::max<uint64_t>(get_blockchain_current_height(), rct_offsets.size());"
          in open("src/wallet/wallet2.cpp").read(), f"DIFFICULTY_TARGET_V2 {target}")

    # 2. A launch-like testnet chain: block 1 with 9,004 claims, then more than 10,000 RingCT outputs by height ~100
    start([f"{BIN}/ombred", "--testnet", "--offline", "--non-interactive", "--no-zmq", "--fixed-difficulty", "1",
           "--data-dir", f"{TMP}/testnet", "--log-file", DLOG, "--log-level", "0,verify:DEBUG"], "testnet")
    wait_rpc(PORT, "get_info")
    keys = b1.synthetic_testnet_keys()
    claims = b1.claims_transaction(b1.synthetic_testnet_manifest(), "testnet")    # about 20 s in pure Python
    genesis = bytes.fromhex(result(PORT, "get_block_header_by_height", {"height": 0})["block_header"]["hash"])
    r = rpc(PORT, "submit_block", [b1.block_blob(b1.block_header(16, 16, L - 1, genesis, 0), claims["blob"]).hex()])
    if "error" in r or r["result"].get("status") != "OK":
        raise RuntimeError(f"the claims block was not accepted: {r}")
    mine_to(63)                                           # block 1's outputs unlock at height 61

    os.makedirs(f"{TMP}/wallets")
    start([f"{BIN}/ombre-wallet-rpc", "--testnet", "--daemon-address", f"127.0.0.1:{PORT}",
           "--rpc-bind-port", str(WALLET_PORT), "--disable-rpc-login", "--wallet-dir", f"{TMP}/wallets",
           "--log-file", WLOG, "--log-level", "0,verify:DEBUG", "--shared-ringdb-dir", f"{TMP}/ringdb"], "wallet")
    wait_rpc(WALLET_PORT, "get_version")

    def wallet(k, create=False):
        """Opens test wallet k (1-4), creating it from its keys with restore height 0, and refreshes it."""
        w = keys[k - 1]
        if create:
            result(WALLET_PORT, "generate_from_keys", {"restore_height": 0, "filename": f"w{k}", "password": "",
                                                       "address": w["address"], "spendkey": w["spend_secret"],
                                                       "viewkey": w["view_secret"]})
        else:
            result(WALLET_PORT, "open_wallet", {"filename": f"w{k}", "password": ""})
        result(WALLET_PORT, "auto_refresh", {"enable": False})
        result(WALLET_PORT, "refresh")

    def send(destinations, **extra):
        return result(WALLET_PORT, "transfer", {"destinations": [{"amount": a, "address": d} for a, d in destinations],
                                                "account_index": 0, "priority": 0, **extra})

    # The template: a one-input transaction from test wallet 2, built (never sent) while the rules do not apply yet
    wallet(2, create=True)
    template = bytes.fromhex(send([(COIN, keys[2]["address"])], do_not_relay=True, get_tx_hex=True)["tx_blob"])
    result(WALLET_PORT, "close_wallet")

    # Wallet 1 fans its claim out to itself in three waves of 16-output transactions: 16, then 256, then 960 outputs
    me = keys[0]["address"]
    wallet(1, create=True)
    send([(100 * COIN, me)] * 15)
    mine_to(height() + 1 + SPENDABLE_AGE)
    for amount, count, per_block in ((COIN, 16, 8), (COIN // 20, 60, 10)):
        wallet(1)
        for n in range(1, count + 1):
            send([(amount, me)] * 15)
            if n % per_block == 0:
                mine_to(height() + 1)
        mine_to(height() + 1 + SPENDABLE_AGE)
        result(WALLET_PORT, "close_wallet")

    h = height()
    mature = mature_outputs()
    check(f"a young chain: height {h}, below {MIN_HEIGHT:,}, with {mature:,} mature RingCT outputs, at least 10,000",
          h < MIN_HEIGHT and mature >= 10_000)

    # 3. Below height 5,760
    line = f"blockchain height is only {h}, {SKIP}"
    before = log_count(DLOG, line)
    r = sanity(with_ring(template, list(range(16))))
    check(f"daemon at height {h}: a ring of the 16 oldest outputs passes, and the log says the median rule was "
          f"skipped at height {h}", passes(r) and logged(DLOG, line, before), answer(r))

    before_skip, before_unique = log_count(DLOG, line), log_count(DLOG, UNIQUE)
    r12 = sanity(with_ring(template, sorted(list(range(12)) + [0, 1, 2, 3])))
    r11 = sanity(with_ring(template, sorted(list(range(11)) + [0, 1, 2, 3, 4])))
    check(f"daemon at height {h}: the distinct-members rule is unchanged: 12 distinct of 16 pass, 11 are refused",
          passes(r12) and logged(DLOG, line, before_skip) and refused(r11) and logged(DLOG, UNIQUE, before_unique),
          f"12: {r12.get('sanity_check_failed')}, 11: {r11.get('sanity_check_failed')}")

    wallet(1)
    before_w, before_d = log_count(WLOG, line), log_count(DLOG, line)
    sent = [send([(COIN // 100, keys[2]["address"])])["tx_hash"] for _ in range(10)]
    result(WALLET_PORT, "close_wallet")
    mine_to(h + 1)
    in_block = result(PORT, "get_block", {"height": h}).get("tx_hashes", [])
    txs = post(PORT, "get_transactions", {"txs_hashes": sent, "decode_as_json": True}).get("txs", [])
    rings = []
    for t in txs:
        offsets = json.loads(t["as_json"])["vin"][0]["key"]["key_offsets"]
        rings.append([sum(offsets[:k + 1]) for k in range(len(offsets))])
    low = sum(median_too_low(ring, mature) for ring in rings)
    check(f"10 wallet spends in a row at height {h} all succeed; the wallet and the daemon each log the skip with "
          f"height {h}", sorted(in_block) == sorted(sent) and logged(WLOG, line, before_w, 10)
          and logged(DLOG, line, before_d, 10),
          f"{low} of the 10 rings have their median among the oldest 60%: the rule would refuse them")

    # 4. The boundary
    mine_to(MIN_HEIGHT - 1)
    oldest = with_ring(template, list(range(16)))
    line = f"blockchain height is only {MIN_HEIGHT - 1}, {SKIP}"
    before = log_count(DLOG, line)
    r = sanity(oldest)
    check(f"daemon at height {MIN_HEIGHT - 1:,}: the ring of the 16 oldest outputs still passes",
          height() == MIN_HEIGHT - 1 and passes(r) and logged(DLOG, line, before), answer(r))

    mine_to(MIN_HEIGHT)
    before = log_count(DLOG, MEDIAN)
    r = sanity(oldest)
    check(f"daemon at height {MIN_HEIGHT:,}: the median rule refuses the same ring",
          height() == MIN_HEIGHT and refused(r) and logged(DLOG, MEDIAN, before), answer(r))

    mature = mature_outputs()
    before = log_count(DLOG, SKIP)
    r = sanity(with_ring(template, list(range(mature - 16, mature))))
    time.sleep(0.5)
    check(f"daemon at height {MIN_HEIGHT:,}: a ring of the 16 newest mature outputs passes, with no skip logged",
          passes(r) and log_count(DLOG, SKIP) == before, f"{mature:,} mature outputs")

    wallet(1)
    before_w, before_d = log_count(WLOG, SKIP), log_count(DLOG, SKIP)
    spend = send([(COIN // 100, keys[2]["address"])])["tx_hash"]
    result(WALLET_PORT, "close_wallet")
    mine_to(MIN_HEIGHT + 1)
    in_block = result(PORT, "get_block", {"height": MIN_HEIGHT}).get("tx_hashes", [])
    time.sleep(0.5)
    check(f"a wallet spend at height {MIN_HEIGHT:,} succeeds, and neither the wallet nor the daemon skips the "
          f"median rule", in_block == [spend] and log_count(WLOG, SKIP) == before_w
          and log_count(DLOG, SKIP) == before_d)
except Exception as e:
    check("test run completed", False, f"{type(e).__name__}: {e}")
finally:
    for p in procs:
        if p.poll() is None:
            stop(p)

passed = sum(results)
if passed != len(results):
    print(f"\n{len(results) - passed} of {len(results)} checks FAILED. Logs kept in {TMP}")
    sys.exit(1)
shutil.rmtree(TMP)
print(f"\nALL {passed} CHECKS PASSED")
