#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.15 check, version 3 (the runner lists later checks before it; its clock is ahead of testnet's launch, see
# clock.py). Standard library only; needs Python 3.15 or newer.
# Block 1's transaction followed from the public claims manifest alone, so anyone could build block 1 and from it
# mine blocks 2 and later in private before the launch, dated after LAUNCH_TIMESTAMP, and publish that stored-up work
# after the launch. Commit 3.15 gives utils/ombre/block1.py a launch secret: the transaction key takes 32 secret bytes
# besides the manifest, so BLOCK1_CLAIMS_TX_HASH commits to them and nobody can build block 1 before the launcher
# publishes it. It adds the commands `secret` and `submit`; `submit` and `mine --submit` refuse before the network's
# LAUNCH_TIMESTAMP. The daemon's code does not change: it already accepts block 1 only with the transaction whose hash
# BLOCK1_CLAIMS_TX_HASH names. The check:
# - without a secret, the synthetic test manifest still gives testnet's BLOCK1_CLAIMS_TX_HASH;
# - with a secret, R, every output key and the hash change as the documented formula says, the format stays, and
#   each test wallet still finds its claim with its view key; two secrets give two hashes, one secret one hash;
# - `secret` writes 64 hex digits and a line feed, readable by its owner only, a new secret each time, and never
#   overwrites a file; `hash --secret` uses the secret without printing it, and refuses a file that holds none;
# - `submit` and `mine --submit` refuse on mainnet, whose LAUNCH_TIMESTAMP is still the year-2100 placeholder,
#   before they contact a daemon, counting down to the second; `submit` refuses a block file that is cut short or
#   empty with a reason;
# - on testnet (offline, --fixed-difficulty 1): a block 1 whose transaction was built with a secret is refused by
#   `submit`, and rejected by the daemon, because testnet's BLOCK1_CLAIMS_TX_HASH was computed without one; then
#   `mine --out` writes the real block 1 readable by its owner only, even over an older file, and `submit --block`
#   sends it, and the daemon accepts it;
# - README.md and docs/RELEASE_CHECKLIST.md describe the secret, and the runner lists this check.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.15-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.15-check.py build/release/bin)
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import hashlib, importlib.util, json, os, re, shutil, stat, subprocess, tempfile, time, urllib.request

BIN = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "build/release/bin")
TOOL = "utils/ombre/block1.py"
if not os.path.exists(TOOL):
    sys.exit(f"{TOOL} not found: run this from the Ombre source folder")
sys.dont_write_bytecode = True                            # no __pycache__ in the source folder
import clock                                              # tests/ombre/clock.py
clock.after_launch()
_spec = importlib.util.spec_from_file_location("block1", TOOL)
b1 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(b1)

TESTNET = b1.network_config("testnet")
PORT = TESTNET["rpc_port"]                                # 29744
L = TESTNET["launch"]                                     # testnet's launch time
CLAIMS_HASH = "eb452d82098722d04313a8050b95706ad4c0db43c81eee001f0502432ba49657"
NOT_CLAIMS = "does not carry the claims transaction"
SECRET_1 = hashlib.sha256(b"Ombre commit 3.15 check, secret 1").digest()   # fixed test secrets
SECRET_2 = hashlib.sha256(b"Ombre commit 3.15 check, secret 2").digest()
ENV = {**os.environ, "LANG": "en"}        # the programs pick their translation from LANG; keep them in English
TMP = tempfile.mkdtemp(prefix="ombre-3.15-")
procs, results = [], []

def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))

def tool(*args):
    return subprocess.run([sys.executable, TOOL, *args], capture_output=True, text=True, env=ENV, timeout=600)

def rpc(method, params=None):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/json_rpc",
                                 json.dumps({"jsonrpc": "2.0", "id": "0", "method": method,
                                             "params": params or {}}).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.load(r)

def height():
    return rpc("get_info")["result"]["height"]

def header(h):
    return rpc("get_block_header_by_height", {"height": h})["result"]["block_header"]

def log_count(path, text):
    with open(path, errors="replace") as f:
        return f.read().count(text)

def scalar(data: bytes) -> int:
    """H_s: Keccak-256 read as a little-endian number, reduced mod l."""
    return int.from_bytes(b1.keccak256(data), "little") % b1.L

def outputs(prefix: bytes) -> tuple[list[tuple[int, int, bytes, int]], bytes, int]:
    """The outputs (amount, type, key, view tag), the extra and the unlock height of a claims prefix, read on
    their own."""
    rv = b1.read_varint
    version, i = rv(prefix, 0)
    unlock, i = rv(prefix, i)
    inputs, i = rv(prefix, i)
    assert version == 2 and inputs == 1 and prefix[i] == 0xFF
    gen_height, i = rv(prefix, i + 1)
    assert gen_height == 1
    count, i = rv(prefix, i)
    outs = []
    for _ in range(count):
        amount, i = rv(prefix, i)
        outs.append((amount, prefix[i], prefix[i + 1:i + 33], prefix[i + 33]))
        i += 34
    size, i = rv(prefix, i)
    assert i + size == len(prefix)
    return outs, prefix[i:i + size], unlock

try:
    assert b1.keccak256(b"").hex() == "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
    keys = b1.synthetic_testnet_keys()
    small = "".join(f"{k['address']} {k['total']}\n" for k in keys).encode()   # the 4 test wallets' claims
    synthetic = b1.synthetic_testnet_manifest()

    # 1. The transaction, with and without a secret
    tx0 = b1.claims_transaction(synthetic, "testnet")                       # about 20 s in pure Python
    check("without a launch secret, block1.py builds the transaction it built before: the synthetic test manifest "
          "still gives testnet's BLOCK1_CLAIMS_TX_HASH", tx0["hash"].hex() == CLAIMS_HASH == TESTNET["claims_tx_hash"]
          and not tx0["secret"], tx0["hash"].hex())

    plain, secret = b1.claims_transaction(small, "testnet"), b1.claims_transaction(small, "testnet", SECRET_1)
    outs0, extra0, _ = outputs(plain["prefix"])
    outs1, extra1, unlock = outputs(secret["prefix"])
    r = scalar(b1.TX_KEY_DOMAIN + hashlib.sha256(small).digest() + SECRET_1)
    formula_ok = secret["tx_pub"] == b1.public_key(r)
    for i, k in enumerate(keys):
        spend, view = b1.decode_address(k["address"], TESTNET)
        der = b1.pt_encode(b1.pt_mul(r, b1.pt_mul(8, b1.pt_decode(view))))
        want = b1.pt_encode(b1.pt_add(b1.mul_g(scalar(der + b1.varint(i))), b1.pt_decode(spend)))
        formula_ok &= outs1[i][2] == want and outs1[i][3] == b1.keccak256(b"view_tag" + der + b1.varint(i))[0]
    check("with a launch secret, the transaction key is H_s(\"OmbreBlock1TxKey|\" || SHA-256(manifest) || secret), "
          "and R, the output keys and view tags follow from it as before", formula_ok and secret["secret"])
    check("a launch secret changes R, every output key and the hash; the format stays: version 2, unlock height 61, "
          "one txin_gen at height 1, the manifest's amounts in order, tagged outputs, extra holding only R, no RingCT "
          "data", secret["tx_pub"] != plain["tx_pub"] and all(a[2] != b[2] for a, b in zip(outs0, outs1))
          and secret["hash"] != plain["hash"] and unlock == 61 and [o[0] for o in outs1] == [k["total"] for k in keys]
          and all(o[1] == 0x03 for o in outs1) and extra1 == b"\x01" + secret["tx_pub"]
          and extra0 == b"\x01" + plain["tx_pub"] and secret["blob"] == secret["prefix"] + b"\x00"
          and len(secret["blob"]) == len(plain["blob"]), f"{len(secret['blob'])} bytes")

    found = []
    for i, k in enumerate(keys):                          # as a wallet scans: 8*a*R with its private view key a
        a = int.from_bytes(bytes.fromhex(k["view_secret"]), "little")
        spend, _ = b1.decode_address(k["address"], TESTNET)
        der = b1.pt_encode(b1.pt_mul(a, b1.pt_mul(8, b1.pt_decode(secret["tx_pub"]))))
        found.append(b1.pt_encode(b1.pt_add(b1.mul_g(scalar(der + b1.varint(i))), b1.pt_decode(spend)))
                     == outs1[i][2])
    check("each of the 4 test wallets finds its claim in the transaction built with a secret, with its private view "
          "key and R, as wallets scan", found == [True] * 4, found)

    again, other = b1.claims_transaction(small, "testnet", SECRET_1), b1.claims_transaction(small, "testnet", SECRET_2)
    try:
        b1.claims_transaction(small, "testnet", SECRET_1[:31])
        short = "accepted"
    except ValueError as e:
        short = str(e)
    check("one secret always gives the same transaction, two secrets two hashes; a secret of 31 bytes is refused",
          again["blob"] == secret["blob"] and other["hash"] not in (secret["hash"], plain["hash"])
          and short == "a launch secret is 32 bytes, not 31", short)

    # 2. The commands secret and hash --secret
    files = [f"{TMP}/secret-{n}.txt" for n in (1, 2)]
    made = [tool("secret", "--out", f) for f in files]
    texts = [open(f).read() if os.path.exists(f) else "" for f in files]
    modes = [stat.S_IMODE(os.stat(f).st_mode) if os.path.exists(f) else 0 for f in files]
    third = tool("secret", "--out", files[0])
    check("block1.py secret writes 64 hex digits and a line feed into a file readable by its owner only (0600), a "
          "new secret each time, and never overwrites a file",
          all(m.returncode == 0 for m in made) and all(re.fullmatch(r"[0-9a-f]{64}\n", t) for t in texts)
          and texts[0] != texts[1] and modes == [0o600, 0o600] and third.returncode != 0
          and "never overwritten" in third.stderr and open(files[0]).read() == texts[0],
          f"modes {[oct(m) for m in modes]}, third run: {third.stderr.strip()}")

    with open(f"{TMP}/small.txt", "wb") as f:
        f.write(small)
    with open(f"{TMP}/not-a-secret.txt", "w") as f:
        f.write("0123\n")
    hashed = tool("hash", "--network", "testnet", "--manifest", f"{TMP}/small.txt", "--secret", files[0])
    want = b1.claims_transaction(small, "testnet", bytes.fromhex(texts[0].strip()))["hash"].hex()
    bad = tool("hash", "--network", "testnet", "--manifest", f"{TMP}/small.txt", "--secret", f"{TMP}/not-a-secret.txt")
    check("block1.py hash --secret computes the hash with the secret, says which file it read and does not print "
          "the secret; a file that holds no secret is refused",
          hashed.returncode == 0 and f"BLOCK1_CLAIMS_TX_HASH : {want}" in hashed.stdout
          and f"launch secret         : from {files[0]} (not shown)" in hashed.stdout
          and texts[0].strip() not in hashed.stdout and bad.returncode != 0
          and "secret refused:" in bad.stderr and "64 hex digits" in bad.stderr, bad.stderr.strip())

    # 3. Not before the launch: mainnet's LAUNCH_TIMESTAMP is the 2100 placeholder; port 1 has no daemon
    with open(f"{TMP}/any.hex", "w") as f:
        f.write("00")
    early = [tool("submit", "--network", "mainnet", "--block", f"{TMP}/any.hex", "--daemon", "127.0.0.1:1"),
             tool("mine", "--network", "mainnet", "--manifest", f"{TMP}/small.txt", "--daemon", "127.0.0.1:1",
                  "--submit")]
    refusal = "not submitting: mainnet launches at 2100-01-01 00:00:00 UTC, in "
    check("block1.py submit and mine --submit refuse before the network's LAUNCH_TIMESTAMP, without contacting a "
          "daemon: whoever has block 1 can mine blocks 2 and later; testnet, launched, has no such refusal",
          all(e.returncode != 0 and e.stderr.startswith(refusal) and "mine blocks 2 and later" in e.stderr
              for e in early) and b1.launch_refusal("testnet", int(time.time())) == "",
          early[0].stderr.strip()[:120])
    countdown = b1.launch_refusal("mainnet", b1.network_config("mainnet")["launch"] - 42)
    with open(f"{TMP}/cut-short.hex", "w") as f:
        f.write("10")                                      # one byte of a block header
    with open(f"{TMP}/empty.hex", "w") as f:
        f.write("")
    broken = [tool("submit", "--network", "testnet", "--block", f"{TMP}/{name}.hex", "--daemon", "127.0.0.1:1")
              for name in ("cut-short", "empty")]
    check("the refusal counts down to the second (42 s before the launch: 0 d 0 h 0 min 42 s); submit refuses a block "
          "file that is cut short or empty with a reason, not a Python error",
          ", in 0 d 0 h 0 min 42 s. " in countdown
          and all(b.returncode != 0 and b.stderr.startswith("not submitting: ") and "Traceback" not in b.stderr
                  and "it ends inside the block header" in b.stderr for b in broken),
          broken[0].stderr.strip()[-100:])

    # 4. Consensus on testnet: the hash in cryptonote_config.h decides, and submit checks it first
    log = f"{TMP}/testnet.log"
    procs.append(subprocess.Popen([f"{BIN}/ombred", "--testnet", "--offline", "--non-interactive", "--no-zmq",
                                   "--fixed-difficulty", "1", "--data-dir", f"{TMP}/testnet", "--log-file", log,
                                   "--log-level", "0,verify:INFO"], stdin=subprocess.DEVNULL, env=ENV,
                                  stdout=open(f"{TMP}/testnet.out", "w"), stderr=subprocess.STDOUT))
    for _ in range(180):
        try:
            height()
            break
        except Exception:
            time.sleep(1)
    with_secret = b1.claims_transaction(synthetic, "testnet", SECRET_1)     # about 20 s
    blob, block_id = b1.mine(f"127.0.0.1:{PORT}", with_secret, keys[0]["address"], L - 1)
    with open(f"{TMP}/block1-secret.hex", "w") as f:
        f.write(blob.hex())
    refused = tool("submit", "--network", "testnet", "--block", f"{TMP}/block1-secret.hex", "--daemon",
                   f"127.0.0.1:{PORT}")
    check("block1.py submit refuses a block 1 whose transaction was built with a secret on testnet, whose hash was "
          "computed without one, before sending it",
          refused.returncode != 0 and "not submitting: the block's miner transaction" in refused.stderr
          and with_secret["hash"].hex() in refused.stderr and height() == 1, refused.stderr.strip()[:160])
    before = log_count(log, NOT_CLAIMS)
    answer = rpc("submit_block", [blob.hex()])
    time.sleep(1)
    check("the daemon rejects that block 1: it does not carry the claims transaction",
          "error" in answer and height() == 1 and log_count(log, NOT_CLAIMS) == before + 1,
          answer.get("error", {}).get("message", answer))

    with open(f"{TMP}/synthetic.txt", "wb") as f:
        f.write(synthetic)
    with open(f"{TMP}/block1.hex", "w") as f:              # an older file, readable by all
        f.write("old")
    os.chmod(f"{TMP}/block1.hex", 0o644)
    mined = tool("mine", "--network", "testnet", "--manifest", f"{TMP}/synthetic.txt", "--daemon", f"127.0.0.1:{PORT}",
                 "--timestamp", str(L - 1), "--out", f"{TMP}/block1.hex")
    got = re.search(r"^block 1\s+: ([0-9a-f]{64}) ", mined.stdout, re.M)
    mode = stat.S_IMODE(os.stat(f"{TMP}/block1.hex").st_mode)
    held = height()
    sent = tool("submit", "--network", "testnet", "--block", f"{TMP}/block1.hex", "--daemon", f"127.0.0.1:{PORT}")
    h1 = header(1) if height() == 2 else {}
    check("block1.py mine --out writes block 1 without sending it, readable by its owner only (0600) even over an "
          "older file readable by all; submit --block then sends it, and the daemon accepts it as block 1 with the "
          "claims transaction",
          mined.returncode == 0 and got is not None and mode == 0o600 and held == 1 and sent.returncode == 0
          and f"block 1 transaction   : {CLAIMS_HASH}  (matches)" in sent.stdout
          and re.search(r"^submit_block\s+: OK$", sent.stdout, re.M) is not None and height() == 2
          and h1.get("hash") == got[1] and h1.get("miner_tx_hash") == CLAIMS_HASH,
          (sent.stderr or mined.stderr).strip()[-200:] or (f"mode {oct(mode)}, " + (got[1] if got else
                                                                                       mined.stdout[-200:])))

    # 5. Documents and the runner
    readme = open("README.md").read()
    checklist = open("docs/RELEASE_CHECKLIST.md").read()
    tool_text = open(TOOL).read()
    runner = open("tests/ombre/run-tests.py").read()
    check("README.md shows hash --secret and says that the secret is published with block 1; the release checklist "
          "and block1.py's header give the launch steps; the runner lists this check",
          "--secret <launch-secret.txt>" in readme and "The secret is published with Block 1 at launch" in readme
          and "`block1.py submit`" in checklist and "as private as the" in checklist
          and "4. At LAUNCH_TIMESTAMP, on a connected node: `submit" in tool_text
          and "once the nodes show block 1 (height 2), publish FILE" in tool_text
          and '"commit-3.15-check.py"' in runner)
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
