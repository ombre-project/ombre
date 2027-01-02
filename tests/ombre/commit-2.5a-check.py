#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 2.5a check. Standard library only; needs Python 3.15 or newer.
# Checks the Ombre names: the program names, the version line, that no program contains Monero's names, texts,
# file headers or translations, and that the wallets write and read only Ombre-named files with Ombre headers
# (a full cold-signing round trip on a private regtest chain, plus a Monero-header file that must be refused).
# Also checks the RPC login file and realm, the OMBRE_LOGS variable, that Ledger support and its USB library
# (HIDAPI) are gone, and that the Monero-only files are removed.
# Run from the source folder:
#   python3.15 tests/ombre/commit-2.5a-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-2.5a-check.py build/release/bin)
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import json, os, re, shutil, subprocess, tempfile, time, urllib.error, urllib.request

BIN = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "build/release/bin")
PROGRAMS = ("ombred", "ombre-wallet-cli", "ombre-wallet-rpc", "ombre-gen-ssl-cert", "ombre-gen-trusted-multisig",
            *(f"ombre-blockchain-{t}" for t in ("ancestry", "depth", "export", "import", "mark-spent-outputs",
                                                "prune", "prune-known-spent-data", "stats", "usage")))
# Removed by `git rm` in this commit (git pathspecs)
REMOVED = ("translations/*.ts", "translations/ready", "utils/translations", "utils/gpg_keys", "utils/doxygen-publish.sh",
           "utils/fish", "utils/munin_plugins", "contrib/gitian", "contrib/rlwrap", "contrib/tor", ".github", "Dockerfile",
           "src/debug_utilities/dns_checks.cpp", "utils/systemd/monerod.service", "utils/conf/monerod.conf")
# Monero texts that the programs contained until this commit (each one is in at least one 2.4 program)
MONERO_TEXT = frozendict(
    version_line=b"Monero '",                        # Monero 'Fluorine Fermi' (v0.18.5.4-...)
    welcome=b"Welcome to Monero",
    website=b"getmonero",                            # compared in lower case: GetMonero.org, donate.getmonero.org
    daemon_name=b"monerod",
    wallet_cli=b"monero-wallet-cli",
    wallet_rpc=b"monero-wallet-rpc",
    tool_names=b"monero-blockchain-",
    file_names=b"_monero_tx",                        # unsigned_monero_tx, signed_monero_tx, multisig_monero_tx, ...
    proof_names=b"monero_reserve_proof",
    unsigned_header=b"Monero unsigned tx set",
    signed_header=b"Monero signed tx set",
    key_image_header=b"Monero key image export",
    output_header=b"Monero output export",
    ascii_armor=b"MoneroAsciiDataV1",
    wallet_cache=b"monero wallet cache",
    openalias=b"oa1:xmr",
    log_variable=b"MONERO_LOGS",
    randomx_variables=b"MONERO_RANDOMX_",            # MONERO_RANDOMX_FULL_MEM, MONERO_RANDOMX_UMASK
    aes_variable=b"MONERO_USE_SOFTWARE_AES",
    rpc_realm=b"monero-rpc",
    service_name=b"Monero Daemon",
    ledger=b"Monero Ledger App",
)
QM_NAME = re.compile(rb"(?:monero|ombre)(?:_[A-Za-z_-]+)?\.qm(?:\.qm)?\x00")   # names of embedded translation files
HEADERS = frozendict(unsigned=b"Ombre unsigned tx set\x05", signed=b"Ombre signed tx set\x05",
                     outputs=b"Ombre output export\x04", key_images=b"Ombre key image export\x03")
DAEMON_RPC, WALLET_RPC = 19744, 19746
ENV = {**os.environ, "LANG": "en"}
TMP = tempfile.mkdtemp(prefix="ombre-2.5a-")
RINGDB = ["--shared-ringdb-dir", f"{TMP}/ringdb"]   # keep the test wallets' ring data out of ~/.shared-ringdb
procs, results = [], []

def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))

def rpc(port, method, params=None):
    body = json.dumps({"jsonrpc": "2.0", "id": "0", "method": method, "params": params or {}}).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/json_rpc", body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.load(r)

def result(port, method, params=None):
    r = rpc(port, method, params)
    if "error" in r:
        raise RuntimeError(f"{method}: {r['error']}")
    return r["result"]

def other(port, path, params=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/{path}", json.dumps(params or {}).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.load(r)

def wait_rpc(port, method, secs=180):
    end = time.time() + secs
    while time.time() < end:
        try:
            return rpc(port, method)
        except urllib.error.HTTPError:
            return None                           # the server answers (here: asks for a login)
        except Exception:
            time.sleep(1)
    raise RuntimeError(f"no RPC answer on port {port} within {secs} s")

def wait_for_pool():
    """ombred puts a payment into a block only once it has passed it on, a moment after it got it: this waits."""
    end = time.time() + 30
    while not all(tx["relayed"] for tx in other(DAEMON_RPC, "get_transaction_pool").get("transactions", [])):
        if time.time() > end:
            raise RuntimeError("ombred did not pass on a payment of its pool within 30 s")
        time.sleep(0.05)

def start(args, name, cwd=None, env=ENV):
    p = subprocess.Popen(args, stdin=subprocess.DEVNULL, env=env, cwd=cwd,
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

def cli(wallet, *args, answers="", cwd=None, env=ENV, online=False):
    """One ombre-wallet-cli command on an existing wallet; `answers` are typed at its prompts."""
    net = ["--daemon-address", f"127.0.0.1:{DAEMON_RPC}"] if online else ["--offline"]
    r = subprocess.run([f"{BIN}/ombre-wallet-cli", *net, *RINGDB, "--wallet-file", wallet, "--password", "",
                        "--log-file", f"{TMP}/cli.log", *args],
                       input=answers + "\n" * 8, capture_output=True, text=True, timeout=600, env=env, cwd=cwd)
    return r.stdout + r.stderr

def head_of(path, n):
    try:
        with open(path, "rb") as f:
            return f.read(n)
    except OSError:
        return b""

try:
    # 1. Program names and version line, both read from the source: src/version.cpp.in holds the version and name
    vfile = open("src/version.cpp.in").read()
    version = re.search(r'#define DEF_MONERO_VERSION "([^"]+)"', vfile)[1]
    name = re.search(r'#define DEF_MONERO_RELEASE_NAME "([^"]+)"', vfile)[1]
    head = subprocess.run(["git", "rev-parse", "--short=9", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    # a commit with a tag like v2.0.0-p2 goes by that name, see cmake/GitVersion.cmake
    tag_names = subprocess.run(["git", "tag", "-l", "--sort=version:refname", "--points-at", "HEAD"],
                               capture_output=True, text=True, check=True).stdout
    tag_names = re.findall(r"^v[0-9.]+(?:-((?:p|rc)\d\d?))?$", tag_names, re.M)
    head = "release" if "" in tag_names else tag_names[-1] if tag_names else head
    line = f"Ombre '{name}' (v{version}-{head})"
    for b in PROGRAMS[:3]:
        out = subprocess.run([f"{BIN}/{b}", "--version"], capture_output=True, text=True, env=ENV).stdout.strip()
        check(f"{b} --version is {line}", line in out, out)
    programs = sorted(f for f in os.listdir(BIN) if os.path.isfile(f"{BIN}/{f}") and os.access(f"{BIN}/{f}", os.X_OK))
    stale = [p for p in programs if p.startswith("monero")]
    check(f"the bin folder has the {len(PROGRAMS)} ombre programs and no monero program",
          set(PROGRAMS) <= set(programs) and not stale,
          f"missing {sorted(set(PROGRAMS) - set(programs))}; old Monero names {stale}: delete build/release/bin and build again"
          if stale or not set(PROGRAMS) <= set(programs) else f"{len(programs)} programs")

    # 2. Removed and renamed files
    left = subprocess.run(["git", "ls-files", "--", *REMOVED], capture_output=True, text=True, check=True).stdout.split()
    left = [path for path in left if not path.startswith(".github/")]  # Ombre's own workflows may be there
    tr = subprocess.run(["git", "ls-files", "translations"], capture_output=True, text=True, check=True).stdout.split()
    new_files = [f for f in ("utils/systemd/ombred.service", "utils/conf/ombred.conf") if os.path.isfile(f)]
    check("Monero-only files are gone; translations/ keeps only its build files; ombred unit and config exist",
          not left and tr == ["translations/CMakeLists.txt", "translations/generate_translations_header.c"]
          and len(new_files) == 2, f"still there: {left[:5]}" if left else f"translations/: {tr}; {new_files}")
    src = {f: open(f).read() for f in ("src/common/dns_utils.cpp", "src/wallet/wallet_args.cpp", "src/device/device.hpp")}
    check("source: OpenAlias reads oa1:omb records, translations are looked up as ombre_<lang>.qm, Ledger is off",
          's.find("oa1:omb")' in src["src/common/dns_utils.cpp"]
          and 'i18n_set_language("translations", "ombre", lang)' in src["src/wallet/wallet_args.cpp"]
          and "#define USE_DEVICE_LEDGER 0" in src["src/device/device.hpp"])

    # 3. Inside the programs: no Monero text, no embedded translation, and Ombre's OpenAlias tag in the wallets
    hits, qm = {}, {}
    for b in programs:
        raw = open(f"{BIN}/{b}", "rb").read()
        low = raw.lower()
        found = [k for k, v in MONERO_TEXT.items() if (v in low if k == "website" else v in raw)]
        if found:
            hits[b] = found
        if names := set(QM_NAME.findall(raw)):
            qm[b] = len(names)
    check("no program contains a Monero name, text, file name, file header, realm or OpenAlias tag",
          not hits, "; ".join(f"{b}: {', '.join(f)}" for b, f in hits.items()) or f"{len(MONERO_TEXT)} patterns")
    header = os.path.join(os.path.dirname(BIN), "translations", "translation_files.h")   # build/release/translations
    entries = len(re.findall(r"translation_file_name_\d+ =", open(header).read())) if os.path.isfile(header) else None
    check("no program embeds a translation file (.qm), and the generated translations header is empty",
          not qm and entries == 0, f"{qm or 'no .qm file'}; {os.path.relpath(header)}: {entries} entries")
    wallets = {b: b"oa1:omb" in open(f"{BIN}/{b}", "rb").read() for b in ("ombre-wallet-cli", "ombre-wallet-rpc")}
    check("both wallet programs contain the OpenAlias tag oa1:omb", all(wallets.values()), wallets)

    # 4. Texts the user reads: version, help, welcome, usage; and English even in a French locale
    cold = f"{TMP}/cold"
    os.makedirs(cold)
    subprocess.run([f"{BIN}/ombre-wallet-cli", "--offline", *RINGDB, "--generate-new-wallet", f"{cold}/A", "--password", "",
                    "--mnemonic-language", "English", "--log-file", f"{TMP}/cli.log", "version"],
                   input="\n", capture_output=True, text=True, timeout=120, env=ENV, check=True)
    texts = {"wallet help": cli(f"{cold}/A", "help") + cli(f"{cold}/A", "help", "all"),
             "wallet welcome": cli(f"{cold}/A", "welcome"),
             **{f"{b} --help": subprocess.run([f"{BIN}/{b}", "--help"], capture_output=True, text=True, env=ENV,
                                              timeout=120).stdout for b in PROGRAMS}}
    bad = {k: sorted(set(re.findall(r"(?i)[a-z_]*(?:monero|xmr)[a-z_.]*", v))) for k, v in texts.items()}
    bad = {k: v for k, v in bad.items() if v}
    check("no help, usage or welcome text names Monero or XMR",
          not bad and "Welcome to Ombre, the private cryptocurrency." in texts["wallet welcome"]
          and "Send OMB to an address" in texts["wallet help"],
          "; ".join(f"{k}: {v}" for k, v in bad.items()) or f"{len(texts)} texts")
    fr = {**ENV, "LANG": "fr_FR.UTF-8"}
    fr_help = subprocess.run([f"{BIN}/ombre-wallet-cli", "--help"], capture_output=True, text=True, env=fr).stdout
    fr_run = cli(f"{cold}/A", "version", env=fr)
    check("in a French locale the wallet still speaks English (Monero's translations are gone)",
          "This is the command line Ombre wallet" in fr_help and "Logging to " in fr_run
          and "Ceci est" not in fr_help and "Journalisation" not in fr_run,
          (fr_run.strip().splitlines() or ["no output"])[-1])

    # 5. Logging variables: OMBRE_LOGS is read, MONERO_LOGS is not
    def log_setting(var):
        log = f"{TMP}/env-{var}.log"
        subprocess.run([f"{BIN}/ombre-wallet-cli", "--offline", *RINGDB, "--wallet-file", f"{cold}/A", "--password", "",
                        "--log-file", log, "version"], input="\n", capture_output=True, text=True, timeout=120,
                       env={**ENV, var: "*:INFO"})
        return "New log categories: *:INFO" in open(log, errors="replace").read() if os.path.isfile(log) else False
    ombre_logs, monero_logs = log_setting("OMBRE_LOGS"), log_setting("MONERO_LOGS")
    check("the wallet takes its log levels from OMBRE_LOGS and ignores MONERO_LOGS",
          ombre_logs and not monero_logs, f"OMBRE_LOGS {ombre_logs}, MONERO_LOGS {monero_logs}")

    # 6. Ledger: the device is no longer known
    out = subprocess.run([f"{BIN}/ombre-wallet-cli", "--offline", *RINGDB, "--generate-from-device", f"{TMP}/ledger",
                          "--password", "", "--log-file", f"{TMP}/ledger.log"],
                         input="\n" * 4, capture_output=True, text=True, timeout=120, env=ENV)
    text = out.stdout + out.stderr + (open(f"{TMP}/ledger.log", errors="replace").read()
                                      if os.path.isfile(f"{TMP}/ledger.log") else "")
    check("wallet: Ledger is not a known device", "device not found: Ledger" in text,
          next((l.strip() for l in text.splitlines() if "Ledger" in l), "no message"))
    hid = [b for b in programs if any(t in open(f"{BIN}/{b}", "rb").read() for t in (b"libhidapi", b"hid_enumerate"))]
    check("no program links HIDAPI, the USB library that only Ledger support used", not hid,
          f"HIDAPI in {hid}" if hid else f"{len(programs)} programs")

    # 7. Cold signing on a private regtest chain: every file the wallets write is ombre_* with an Ombre header
    d = start([f"{BIN}/ombred", "--regtest", "--offline", "--non-interactive", "--no-zmq", "--fixed-difficulty", "1",
               "--data-dir", f"{TMP}/regtest", "--log-file", f"{TMP}/regtest.log"], "regtest")
    wait_rpc(DAEMON_RPC, "get_info")
    addr = re.search(r"\b0\s+(\S{95})\s", cli(f"{cold}/A", "address"))[1]
    viewkey = re.search(r"secret: ([0-9a-f]{64})", cli(f"{cold}/A", "viewkey"))[1]
    result(DAEMON_RPC, "generateblocks", {"amount_of_blocks": 150, "wallet_address": addr})   # 90 unlocked outputs
    watch = f"{TMP}/watch"
    os.makedirs(watch)
    subprocess.run([f"{BIN}/ombre-wallet-cli", "--daemon-address", f"127.0.0.1:{DAEMON_RPC}", *RINGDB,
                    "--generate-from-view-key", f"{watch}/B", "--password", "", "--restore-height", "0",
                    "--log-file", f"{TMP}/cli.log", "refresh"],
                   input=f"{addr}\n{viewkey}\n" + "\n" * 8, capture_output=True, text=True, timeout=600, env=ENV)
    for w, online in ((f"{cold}/A", False), (f"{watch}/B", True)):      # no password prompts from here on
        cli(w, "set", "ask-password", "0", online=online)
    cli(f"{watch}/B", "export_outputs", f"{TMP}/outputs", online=True)
    cli(f"{cold}/A", "import_outputs", f"{TMP}/outputs")
    cli(f"{cold}/A", "export_key_images", f"{TMP}/key_images")
    cli(f"{watch}/B", "import_key_images", f"{TMP}/key_images", online=True)
    check("export_outputs and export_key_images write files with Ombre headers",
          head_of(f"{TMP}/outputs", len(HEADERS["outputs"])) == HEADERS["outputs"]
          and head_of(f"{TMP}/key_images", len(HEADERS["key_images"])) == HEADERS["key_images"],
          f"{head_of(f'{TMP}/outputs', 22)!r}, {head_of(f'{TMP}/key_images', 24)!r}")
    out = cli(f"{watch}/B", "transfer", addr, "1", answers="y\n", cwd=watch, online=True)
    check("view-only wallet: transfer writes unsigned_ombre_tx with the Ombre header",
          head_of(f"{watch}/unsigned_ombre_tx", len(HEADERS["unsigned"])) == HEADERS["unsigned"]
          and not os.path.exists(f"{watch}/unsigned_monero_tx"),
          next((l.strip() for l in out.splitlines() if "unsigned" in l.lower() or "rror" in l), "no message"))
    shutil.copy(f"{watch}/unsigned_ombre_tx", f"{cold}/unsigned_ombre_tx")
    monero_file = f"{cold}/monero_header_tx"
    with open(monero_file, "wb") as f:
        f.write(b"Monero" + open(f"{cold}/unsigned_ombre_tx", "rb").read()[len(b"Ombre"):])
    refused = cli(f"{cold}/A", "sign_transfer", monero_file, answers="y\n", cwd=cold)
    check("cold wallet refuses a transaction set with Monero's header",
          not os.path.exists(f"{cold}/signed_ombre_tx") and "Failed to sign" in refused,
          next((l.strip() for l in refused.splitlines() if "Failed" in l or "magic" in l), "no message"))
    out = cli(f"{cold}/A", "sign_transfer", answers="y\n", cwd=cold)
    check("cold wallet: sign_transfer reads unsigned_ombre_tx and writes signed_ombre_tx with the Ombre header",
          head_of(f"{cold}/signed_ombre_tx", len(HEADERS["signed"])) == HEADERS["signed"],
          next((l.strip() for l in out.splitlines() if "signed" in l.lower() or "rror" in l), "no message"))
    shutil.copy(f"{cold}/signed_ombre_tx", f"{watch}/signed_ombre_tx")
    out = cli(f"{watch}/B", "submit_transfer", answers="y\n", cwd=watch, online=True)
    txid = re.search(r"transaction <?([0-9a-f]{64})>?", out)
    pool = other(DAEMON_RPC, "get_transaction_pool_hashes")
    height = result(DAEMON_RPC, "get_info")["height"]
    wait_for_pool()
    result(DAEMON_RPC, "generateblocks", {"amount_of_blocks": 1, "wallet_address": addr})
    tx = other(DAEMON_RPC, "get_transactions", {"txs_hashes": [txid[1]]}) if txid else {}
    mined = bool(tx.get("txs")) and not tx["txs"][0].get("in_pool", True) and tx["txs"][0].get("block_height") == height
    check(f"view-only wallet: submit_transfer sends the signed transaction, and it is mined in block {height}",
          txid is not None and txid[1] in pool.get("tx_hashes", []) and mined,
          txid[1] if txid else next((l.strip() for l in out.splitlines() if "rror" in l or "ail" in l), "no txid"))
    balance = re.search(r"Balance: ([0-9.]+)", cli(f"{watch}/B", "balance"))
    check("view-only wallet reopened offline still has its balance (the ombre wallet cache loads)",
          balance is not None and float(balance[1]) > 0, balance[1] if balance else "no balance line")
    stop(d)

    # 8. Wallet RPC: login file ombre-wallet-rpc.<port>.login with user ombre, realm ombre-rpc
    rpcdir = f"{TMP}/rpc"
    os.makedirs(rpcdir)
    w = start([f"{BIN}/ombre-wallet-rpc", "--offline", *RINGDB, "--rpc-bind-port", str(WALLET_RPC), "--wallet-dir", rpcdir,
               "--log-file", f"{TMP}/wallet-rpc.log"], "wallet-rpc", cwd=rpcdir)
    login_file = f"{rpcdir}/ombre-wallet-rpc.{WALLET_RPC}.login"
    for _ in range(120):
        if os.path.isfile(login_file):
            break
        time.sleep(0.5)
    wait_rpc(WALLET_RPC, "get_version")
    login = open(login_file).read() if os.path.isfile(login_file) else ""
    try:
        rpc(WALLET_RPC, "get_version")
        realm = "no login asked"
    except urllib.error.HTTPError as e:
        realm = re.search(r'realm="([^"]*)"', e.headers.get("WWW-authenticate", "") or "")
        realm = realm[1] if realm else "none"
    stop(w)
    check("wallet RPC writes ombre-wallet-rpc.19746.login for user ombre and asks for realm ombre-rpc",
          login.startswith("ombre:") and realm == "ombre-rpc", f"user {login.split(':')[0]!r}, realm {realm!r}")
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
