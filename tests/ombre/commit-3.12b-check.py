#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.12b check, version 2 (commit 3.14 brought Monero v0.18.5.5's fixes, one of them in wallet2.cpp: part 1
# expects its two changes there as well). Standard library only; needs Python 3.15 or newer.
# Block 1 pays each claim to legacy Ombre's own keys, so a legacy wallet (1.x) owns its claim in Ombre. Commit 3.12b
# adds utils/ombre/legacy.py, which turns a legacy seed into the keys and the Ombre address of its claim, and a legacy
# address into its Ombre address. It also makes Ombre's wallet refuse legacy Ombre's wallet files: upstream's code
# rewrote their keys file, after which legacy Ombre's wallet could no longer open it, and then advised deleting the
# other file.
# The check:
#   1. source: wallet2.cpp and the unit tests' CMakeLists.txt are 3.12a's with exactly 3.12b's changes (and, in
#      wallet2.cpp, commit 3.14's two from Monero v0.18.5.5), the new unit tests cover what they should, and
#      legacy.py compiles;
#   2. legacy.py against what legacy Ombre's own wallet (1.5.0) made and said for throwaway wallets: 7 seeds (14 words
#      for kurz and long addresses, in English, Japanese, Chinese, Russian and German, and 25 words), the other forms
#      its wallet took (12 words with the kind, 24 and 26 words, words typed by their prefixes), and seeds it refused;
#      then legacy addresses: main addresses convert, integrated addresses and subaddresses are refused;
#   3. the unit tests legacy_wallet.* (from the test build folder);
#   4. ombre-wallet-cli and ombre-wallet-rpc refuse legacy Ombre's wallet files (the unit tests' two keys files) and
#      leave them as they were, and do not advise deleting anything;
#   5. on regtest, block 1 pays claims to three of the legacy wallets (14 words kurz, 14 words long, 25 words) at the
#      Ombre addresses legacy.py gives. Restored in ombre-wallet-rpc as legacy.py says, each has its claim and spends
#      it. The other four restore from legacy.py's keys at legacy.py's addresses.
# The daemon runs on regtest, offline, with RPC port 47844 and P2P port 47843; the wallet RPC uses port 47845.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.12b-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.12b-check.py build/release/bin)
# --build FOLDER is the test build folder that holds unit_tests (default build/tests).
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import argparse, hashlib, importlib.util, json, os, re, shutil, subprocess, tempfile, time, urllib.request

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs")
p.add_argument("--build", default="build/tests", help="test build folder (default build/tests)")
args = p.parse_args()
BIN = os.path.abspath(args.bin)
WALLET2 = "src/wallet/wallet2.cpp"
UNIT_CMAKE = "tests/unit_tests/CMakeLists.txt"
UNIT_TEST = "tests/unit_tests/legacy_wallet.cpp"
LEGACY_PY = "utils/ombre/legacy.py"
BLOCK1_PY = "utils/ombre/block1.py"
for path in (WALLET2, UNIT_CMAKE, BLOCK1_PY):
    if not os.path.isfile(path):
        sys.exit(f"{path} not found: run this from the Ombre source folder")
BASE_BLOB = {WALLET2: "1d84ab075fca216cd6e4f4721cfd1f0f940704b7",          # as commit 3.12a left them
             UNIT_CMAKE: "9b091d6a2ef8559e55f68493fa8638e4365e33e4"}
UNIT_TESTS = os.path.abspath(os.path.join(args.build, "tests", "unit_tests", "unit_tests"))
RPC, P2P, WALLET_RPC = 47844, 47843, 47845
COIN = 10**9
BLOCK1_REWARD = 19_999_999_600                           # regtest's block 1, paid whole to the claims
UNLOCK = 1 + 60                                          # block 1's outputs unlock at height 61
ENV = {**os.environ, "LANG": "en"}
TMP = tempfile.mkdtemp(prefix="ombre-3.12b-")
procs, results = [], []

# ---------------------------------------------------------------- the source, as commit 3.12b leaves it
OLD_REWRITE = '''
  // Rewrite with encrypted keys if unencrypted, ignore errors
  if (r && keys_to_encrypt != boost::none)
  {
    if (m_ask_password == AskPasswordToDecrypt && !m_unattended && !m_watch_only)
      encrypt_keys(keys_to_encrypt.get());
    bool saved_ret = store_keys(keys_file_name, password, m_watch_only);
    if (!saved_ret)
    {
      // just moan a bit, but not fatal
      MERROR("Error saving keys file with encrypted keys, not fatal");
    }
    if (m_ask_password == AskPasswordToDecrypt && !m_unattended && !m_watch_only)
      decrypt_keys(keys_to_encrypt.get());
    m_keys_file_locker.reset();
  }
'''[1:]
NEW_REFUSAL = '''
  // Ombre: upstream rewrote a keys file whose secret keys were not encrypted, to encrypt them. Every keys file
  // Ombre's wallet writes has them encrypted, so such a file was made by another wallet, such as legacy Ombre's, and
  // that wallet can no longer open it once it is rewritten. It is refused, unchanged.
  THROW_WALLET_EXCEPTION_IF(r && keys_to_encrypt != boost::none, error::wallet_internal_error,
    "The wallet file " + keys_file_name + " was made by another wallet, such as legacy Ombre's, and has not been "
    "changed. Restore the wallet in Ombre from its seed or keys instead: for legacy Ombre's, see "
    "utils/ombre/legacy.py");
'''[1:]
SPEND_KEY_OUT = "  spend_key_out = (!no_spend_key && r) ? keys.m_spend_secret_key : crypto::null_skey;\n"
NOT_VERIFIED = '''
  // Ombre: a keys file whose secret keys are not encrypted is one that load_keys() refuses; not verifying it keeps
  // the wallets from advising to delete its cache, which belongs to the other wallet
  r = r && encrypted_secret_keys;
'''[1:]
# Commit 3.14's two changes to wallet2.cpp, from Monero v0.18.5.5 ("wallet2: accept omitted key images when already
# synchronized"): a signed transaction set may leave out the key images that the wallet already has.
OLD_KEY_IMAGES_NOTE = ("    // Manually check `signed_txs.key_images` so local state is not mutated before we "
                       "validate.\n")
NEW_KEY_IMAGES_NOTE = "    // Manually check key images so local state is not mutated before we validate.\n"
OLD_KEY_IMAGE_OF = '''
      boost::optional<std::function<const crypto::key_image(const size_t)>>{ [&kis](const size_t i) {
'''[1:]
NEW_KEY_IMAGE_OF = '''
      boost::optional<std::function<const crypto::key_image(const size_t)>>{ [this, &kis](const size_t i) {
        if (kis.empty())
        {
          // Stateless signers may omit key images already synchronized with this wallet.
          CHECK_AND_ASSERT_THROW_MES(i < m_transfers.size(), "failed loading signed tx: ptx selected transfer "
            "is outside the bounds of wallet transfers");
          const auto &td = m_transfers.at(i);
          CHECK_AND_ASSERT_THROW_MES(td.m_key_image_known && !td.m_key_image_partial,
            "failed loading signed tx: selected transfer key image is unknown or partial");
          return td.m_key_image;
        }
'''[1:]
WALLET2_EDITS = ((OLD_REWRITE, NEW_REFUSAL), (SPEND_KEY_OUT, NOT_VERIFIED + SPEND_KEY_OUT),
                 (OLD_KEY_IMAGES_NOTE, NEW_KEY_IMAGES_NOTE), (OLD_KEY_IMAGE_OF, NEW_KEY_IMAGE_OF))
CMAKE_EDITS =(("  legacy_database.cpp\n  levin.cpp\n", "  legacy_database.cpp\n  legacy_wallet.cpp\n  levin.cpp\n"),)
REFUSED = "was made by another wallet, such as legacy Ombre's, and has not been changed"
DELETE_ADVICE = "You may want to remove the file"

# ---------------------------------------------------------------- what legacy Ombre's wallet (1.5.0) made and said
# Throwaway wallets, made for this check with legacy Ombre's ombre-wallet-cli: their seeds, the address it showed,
# and the keys its spendkey and viewkey commands showed (a kurz wallet has one key). The Ombre address is the one
# of the same keys; part 5 restores each wallet at it.
V = {
    "en-kurz": {
        "seed": "hashing snug myriad lunar assorted voice ecstatic hesitate justice womanly adapt gigantic anchor "
                "hoisting",
        "language": "english", "kind": "kurz",
        "legacy": "Shad3BCftVvgD2jpJkN1nq22d5sRkyuGUEy2HVLb4ERBdtr79nEsjde",
        "spend": "a6924e9a68d5e439acc7f29352652681b61cf350956db3da6c7dc5144101cc0a",
        "view": "a6924e9a68d5e439acc7f29352652681b61cf350956db3da6c7dc5144101cc0a",
        "ombre": "2KCUgEGsvL23Cv4Hc3FrSPGDrYup5inFVZgLqvryN1BPgHPAqU9qx4S3Cv4Hc3FrSPGDrYup5inFVZgLqvryN1BPTV51eTd"},
    "en-long": {
        "seed": "testing rogue faxed injury bounced sword eclipse album inundate ahead nutshell delayed gopher kisses",
        "language": "english", "kind": "long",
        "legacy": "cashLhq71fwWCAUY33NwiWE87CuzaUTxf2RaDEKX1BjGC7cvGJCB7AwP9eA5sJh9Ff3iubmDTGwHsdb3w7VSDin24DCio1o9TU",
        "spend": "06275b735fc5f0a161bf7ad8fd329d0d97c7af986438e062f65b343aadd88401",
        "view": "6ac76b122811e1bf0c86b03b0404dde2aba02d34c337faf6f6369c55631a4703",
        "ombre": "2EsaHd6Ms1GaLQXRMXP3BRG9NfeSLRM9KhrwSqNXpJQ1KfWDpuzn5P8Q7w5hWGAxh3fbVVVWUZRjAJDc8LQbMdHgEEJhRMH"},
    "ja-long": {
        "seed": "せすじ このよ いせき すずしい かのう てんすう けいたい そっこう いせかい たりょう てわけ きみつ あらためる けんさく",
        "language": "japanese", "kind": "long",
        "legacy": "cashEVU1zqeMxfjFcNbi5kH7d3PUHYE8UPRdvscsJTiKDQJrnLpNKCx9gBAAyDq9stSPSbCNMHaDadWpQAN4Vgbk4c2bLYGcqD",
        "spend": "79aa866cd168bb19ca02c87f7841593c7ef7789cd063191f3c91d5a17e153f03",
        "view": "0a4559cbed7f7d1ee03ddbb4a13b35be2a06c02ba8202257afa71fa806c59204",
        "ombre": "2CnXqerUyPCLffSbJFfSVC5nXo28L5tVWUpqDi4DR2sEFmetPGJBT1vi4wgv8Z1zMUDFVyM1fjxtLWbrZWK85uvxVZzqJFE"},
    "zh-kurz": {
        "seed": "取 使 冲 勒 唐 廷 首 敢 末 抽 悲 累 绕 桂",
        "language": "chinese_simplified", "kind": "kurz",
        "legacy": "Shad3BPHEvLg8kKBb5WGHsgyL4mopCKCUTQwWxLYuFTCHCn28TZGSBo",
        "spend": "68539825f6fffa300cd7e01f01208475337fd4a081fcb08abc3cd92ed847dc0f",
        "view": "68539825f6fffa300cd7e01f01208475337fd4a081fcb08abc3cd92ed847dc0f",
        "ombre": "2KUCxtXs8mRGG92oP8AqspMC4G9SwFo1tjHiW9PR9UBLJstoLobhLFdGG92oP8AqspMC4G9SwFo1tjHiW9PR9UBLD4RsAdR"},
    "ru-long": {
        "seed": "жара дюна апельсин наемный итог лабиринт лирика сумма могила обнимать зыбкий номер дюйм осуждать",
        "language": "russian", "kind": "long",
        "legacy": "cashawdhBg5Vusr9gSrJkRafShjHgYRR2KjuvtTt4NEo6eGiFxrGLmUFyKwLbqZQQWEDZTZvWmT9WUmvo64jWWBE1BhimSTPpK",
        "spend": "64918950b2ccc42497090c09927648fe184b1bb6d898c47802f6063544c7070a",
        "view": "fef79b7b27448b65c5eeb807269d7d660481f902551c1816c1a21f0017cea307",
        "ombre": "2KexEMesrjK1132CNH8j9JYorpTtzc5aQcGe5NAWt4Cj6s9znfzo44gWw3BShQpqUXBG5vo5UXLViXQfsgo3KR5fFMPaohD"},
    "de-long": {
        "seed": "Papagei Känguru Umgang Eiland Gage halten Ernte Nomade Sumpf Haube Gewand aufholen Ablösung Anis",
        "language": "german", "kind": "long",
        "legacy": "cashPsDjLs8MBwxrvBh7uwDi1umKmMZnDEraXo24tEMA38opsi3Vd4beHVmqoHMjcsZeg1p9m5HGtZQM3rwtzu993aYDV1QJzc",
        "spend": "6c2f84dea6de10dab7b6ce098677eb5f261f186e277cb8123cf5f3f68f43a209",
        "view": "c0615c041efbc84dbd2378f6bdfaa6ac07281c70d0aca097f7fd534a640a5200",
        "ombre": "2FwB1oMnUSvGr5dR4LFhzoTimk5gt3YYL58e18dNqjkE42SK7QTKdefWeeKWM74GGReyqXrtpkUKHcBsDKKHurhv4H3j8s2"},
    "en-25": {      # upstream's public test seed, restored in legacy Ombre's wallet
        "seed": "velvet lymph giddy number token physics poetry unquoted nibs useful sabotage limits benches lifestyle "
                "eden nitrogen anvil fewest avoid batch vials washing fences goat unquoted",
        "language": "english", "kind": "long",
        "legacy": "cashByguCwj3DCnubWiv1CBDBJWTCUcvTAZnE9ioE7pUMiqwXpce7GX5kfyaW4X8V523Rkyoa9NQ6LWj2DrEX7cE2PDLqYiQyL",
        "spend": "148d78d2aba7dbca5cd8f6abcfb0b3c009ffbdbea1ff373d50ed94d78286640e",
        "view": "49774391fa5e8d249fc2c5b45dadef13534bf2483dede880dac88f061e809100",
        "ombre": "2BwZrhenZr64886T7196doS9GPMzexD9gXpsZJDwVjeRVdFCSoHnv7KPbBeGpzJBzHRCAs9UxqeoyFQMYbqSWYTfJHDQ7xP"},
}
EN_25 = V["en-25"]["seed"]
# legacy Ombre's "Shade" form of the same long addresses (Sumokoin's time): its wallet still took them
SHADE = {
    "en-long": "Shade6pDPRMNrn42yVrGuefgxpdvD1shMVmwQT4q3peqGGLFy59rnenATHim6FoQQVNknDofBpSRTewmoDY4a8rxJHSV9vFrwTt",
    "en-25": "Shade4qYNZM1LuPhZbqYYiLwmDEw4zTeChBU8Vbz4rw1U1bbDiyUtsZ9iYSE7AsekiSRpwAQt7qmNZ2MtE5hi2nMLG2Zwe5gGFE"}

def words(name, first=None, last=None):
    return " ".join(V[name]["seed"].split()[first:last])

def prefixes(text, n, keep):
    """The words cut to their first n letters, all but word number `keep`: legacy Ombre's wallet matched them."""
    return " ".join(w if i == keep else w[:n] for i, w in enumerate(text.split()))

# Other forms legacy Ombre's wallet restored to the same wallet: (what, seed, legacy.py's options, wallet)
FORMS = (
    ("12 words with --kind kurz (its wallet asked: kurz? Yes)", words("en-kurz", 0, 12), ["--kind", "kurz"], "en-kurz"),
    ("12 words with --kind long (its wallet asked: kurz? No)", words("en-long", 0, 12), ["--kind", "long"], "en-long"),
    ("24 words (no checksum word)", words("en-25", 0, 24), [], "en-25"),
    ("26 words (the 26th is ignored)", EN_25 + " zero", [], "en-25"),
    ("14 words typed by their first 3 letters, but one", prefixes(V["en-kurz"]["seed"], 3, 3), [], "en-kurz"),
    ("25 words typed by their first 3 letters, but one", prefixes(EN_25, 3, 18), [], "en-25"),
    ("14 words with --kind matching the seed", V["en-long"]["seed"], ["--kind", "long"], "en-long"),
)
# Seeds refused: (what, seed, options, a part of legacy.py's reason). Legacy Ombre's wallet refused the first three.
REFUSALS = (
    ("25 words with a wrong checksum word", EN_25.replace("goat unquoted", "goat velvet"), [],
     "the checksum word (the 25th) is wrong"),
    ("14 words with a wrong 14th word", V["en-kurz"]["seed"].replace("hoisting", "hobby"), [],
     "the checksum words (the 13th and 14th) are wrong"),
    ("13 words", words("en-kurz", 0, 13), [], "13 words: a legacy Ombre seed has 14 or 25 words"),
    ("12 words without --kind", words("en-kurz", 0, 12), [], "add --kind kurz"),
    ("14 words of a kurz address with --kind long", V["en-kurz"]["seed"], ["--kind", "long"],
     "--kind long, but these 14 words are of a kurz address"),
    ("25 words with --kind kurz", EN_25, ["--kind", "kurz"], "a 25-word seed is always of a long address"),
    ("words of no list", "lorem ipsum " * 7, [], "no word is a whole word of any of the 12 word lists"),
)
# Integrated addresses legacy Ombre's wallet made (integrated_address 0123456789abcdef) for the long and the kurz
# wallet, and the subaddress it made (address new) for the long one; its kurz wallet made no subaddress.
LEGACY_INTEGRATED_LONG = ("casiLUBFzjBWCAUY33NwiWE87CuzaUTxf2RaDEKX1BjGC7cvGJCB7AwP9eA5sJh9Ff3iubmDTGwHsdb3w7VSDin2"
                          "FArjNSMW3Ri7Wciipqm94")
LEGACY_INTEGRATED_KURZ = ("casiZMAEpb3JNqL5Y4ZCe97F9JCPNXiM8NGTEMcQr96bRbCHxYKVaH7JNqL5Y4ZCe97F9JCPNXiM8NGTEMcQr96b"
                          "RbCHXzS72He7Wcih5CGH6")
LEGACY_SUBADDRESS = "SubaM1SdcRn14qx1rXBfAMU7VJQdznNAY49dGiupwaojWEJFRBWVYUj11yQvpJonVGQJqTu9EbrYk3gs4wzFFuuX6VQKQ3AMog"

# ---------------------------------------------------------------- helpers
def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))

def base(path):
    r = subprocess.run(["git", "cat-file", "blob", BASE_BLOB[path]], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"3.12a's {path} (blob {BASE_BLOB[path]}) is not in this repository")
    return r.stdout

def rebuild(path, edits):
    """3.12a's file with the edits; None and the reason if an edit's old text is not there exactly once."""
    text = base(path)
    for old, new in edits:
        if text.count(old) != 1:
            return None, f"{old[:60]!r} is in 3.12a's file {text.count(old)} times"
        text = text.replace(old, new)
    return text, ""

def first_difference(a, b):
    la, lb = a.splitlines(), b.splitlines()
    for n, (x, y) in enumerate(zip(la, lb), 1):
        if x != y:
            return f"line {n}: expected {x[:70]!r}, found {y[:70]!r}"
    return f"expected {len(la)} lines, found {len(lb)}"

def sha256(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()

def snapshot(folder):
    """File name -> SHA-256 of every file in the folder."""
    return {name: sha256(os.path.join(folder, name)) for name in sorted(os.listdir(folder))}

def legacy_py(command, *options, stdin=""):
    """(exit code, standard output, standard error) of legacy.py."""
    r = subprocess.run([sys.executable, LEGACY_PY, command, *options], input=stdin, capture_output=True, text=True,
                       env=ENV, timeout=120)
    return r.returncode, r.stdout, r.stderr

def seed_json(seed, *options):
    code, out, err = legacy_py("seed", "--json", *options, stdin=seed)
    if code:
        raise ValueError(err.strip() or f"exit code {code}")
    return json.loads(out)

def post(port, path, payload, timeout=600):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/{path}", json.dumps(payload).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)

def call(port, method, params=None):
    """The whole JSON-RPC answer: "result" or "error"."""
    return post(port, "json_rpc", {"jsonrpc": "2.0", "id": "0", "method": method, "params": params or {}})

def rpc(port, method, params=None):
    r = call(port, method, params)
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

def start(cmd, log):
    with open(log, "w") as f:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, env=ENV)
    procs.append(proc)
    return proc

def legacy_keys_files():
    """The unit tests' two keys files, made by legacy Ombre's wallet: name -> bytes."""
    text = open(UNIT_TEST, encoding="utf-8").read()
    out = {}
    for name, var in (("kurz", "LEGACY_KURZ_KEYS"), ("long", "LEGACY_LONG_KEYS")):
        m = re.search(r"const char " + var + r'\[\] =\n((?:\s*"[0-9a-f]*"\n)+?\s*"[0-9a-f]*";)', text)
        if not m:
            raise RuntimeError(f"{var} not found in {UNIT_TEST}")
        out[name] = bytes.fromhex("".join(re.findall(r'"([0-9a-f]*)"', m[1])))
    return out

def place_legacy_wallets(folder, keys_files):
    """Each legacy wallet as two files, NAME.keys and a stand-in for legacy Ombre's cache file, NAME."""
    os.makedirs(folder, exist_ok=True)
    for name, data in keys_files.items():
        with open(os.path.join(folder, f"legacy-{name}.keys"), "wb") as f:
            f.write(data)
        with open(os.path.join(folder, f"legacy-{name}"), "wb") as f:
            f.write(b"legacy Ombre's wallet cache\n")

try:
    # 1. Source
    for path, edits in ((WALLET2, WALLET2_EDITS), (UNIT_CMAKE, CMAKE_EDITS)):
        want, why = rebuild(path, edits)
        have = open(path).read()
        also = " and commit 3.14's two" if path == WALLET2 else ""
        check(f"source: {path} is 3.12a's with exactly 3.12b's changes{also}", want == have,
              why or ("" if want == have else first_difference(want, have)))
    test = open(UNIT_TEST, encoding="utf-8").read() if os.path.isfile(UNIT_TEST) else ""
    needs = {"the refusal's message": '".keys was made by another wallet, such as legacy Ombre\'s, and has "',
             "unchanged files": "void expect_unchanged(",
             "verify_password": "EXPECT_FALSE(tools::wallet2::verify_password(path + \".keys\", LEGACY_PASSWORD",
             "a wrong password": "EXPECT_THROW(w.load((folder.path / wallet.name).string(), \"wrong\"), "
                                 "tools::error::invalid_password);",
             "Ombre's own wallet": "TEST(legacy_wallet, ombre_wallet_opens)"}
    missing = [what for what, s in needs.items() if s not in test]
    sizes = {name: len(data) for name, data in legacy_keys_files().items()} if test else {}
    check(f"source: {UNIT_TEST} checks " + ", ".join(needs) + "; it holds legacy Ombre's two keys files",
          test and not missing and sizes == {"kurz": 1283, "long": 1243},
          ("missing: " + ", ".join(missing) + "; " if missing else "") + f"keys files {sizes}")
    try:
        compile(open(LEGACY_PY, encoding="utf-8").read(), LEGACY_PY, "exec")
        check(f"source: {LEGACY_PY} compiles", True)
    except (OSError, SyntaxError) as e:
        check(f"source: {LEGACY_PY} compiles", False, f"{type(e).__name__}: {e}")

    # 2. legacy.py against legacy Ombre's wallet
    for name, v in V.items():
        try:
            out = seed_json(v["seed"])
            legacy = out["legacy_address"]
            keys = (out["spend_key"], out["view_key"])
            restore = out["restore"] + (" with the 25 words as given" if out.get("seed25") == v["seed"] else "")
            ok = (out["language"] == v["language"] and out["kind"] == v["kind"] and v["legacy"] in legacy.values()
                  and keys == (v["spend"], v["view"]) and out["ombre_address"] == v["ombre"]
                  and SHADE.get(name, v["legacy"]) in legacy.values()
                  and restore == ("seed with the 25 words as given" if name == "en-25" else "keys"))
            detail = f"{out['words']} words, {out['language']}, {out['kind']}; restore from {restore}"
        except (ValueError, KeyError) as e:
            ok, detail = False, f"{type(e).__name__}: {e}"
        check(f"legacy.py: the seed of {name} gives legacy Ombre's address and keys for it", ok, detail)
    for what, seed, options, name in FORMS:
        try:
            out = seed_json(seed, *options)
            ok = (V[name]["legacy"] in out["legacy_address"].values() and out["ombre_address"] == V[name]["ombre"]
                  and (out["spend_key"], out["view_key"]) == (V[name]["spend"], V[name]["view"])
                  and (name != "en-25" or out.get("seed25") == EN_25))
            detail = f"{name}" + ("; seed25 is the 25 words in full" if out.get("seed25") == EN_25 else "")
        except (ValueError, KeyError) as e:
            ok, detail = False, f"{type(e).__name__}: {e}"
        check(f"legacy.py: {what} gives the same wallet as legacy Ombre's wallet did", ok, detail)
    for what, seed, options, reason in REFUSALS:
        code, out, err = legacy_py("seed", *options, stdin=seed)
        check(f"legacy.py refuses {what}", code == 1 and not out and reason in err, err.strip()[:110])
    code, out, err = legacy_py("address", "--json", *(v["legacy"] for v in V.values()), *SHADE.values())
    got = json.loads(out) if code == 0 else []
    want = [v["ombre"] for v in V.values()] + [V[name]["ombre"] for name in SHADE]
    check("legacy.py address: the 7 legacy addresses and 2 in the Shade form give the Ombre addresses of the same "
          "keys", code == 0 and [g.get("ombre_address") for g in got] == want,
          f"exit code {code}; " + ", ".join(sorted({g.get('kind', '?') for g in got})) if got else err.strip()[:100])
    bad_checksum = V["en-long"]["legacy"][:-1] + ("U" if V["en-long"]["legacy"][-1] != "U" else "V")
    refused = {"an integrated address (long)": (LEGACY_INTEGRATED_LONG, "integrated address"),
               "an integrated address (kurz)": (LEGACY_INTEGRATED_KURZ, "integrated address"),
               "a subaddress": (LEGACY_SUBADDRESS, "a legacy subaddress: the claim goes to the wallet's main address"),
               "a bad checksum": (bad_checksum, "bad address checksum"),
               "an Ombre address": (V["en-long"]["ombre"], "is not one of legacy Ombre's mainnet prefixes")}
    for what, (address, reason) in refused.items():
        code, out, err = legacy_py("address", "--json", address)
        got = json.loads(out) if out else [{}]
        check(f"legacy.py address refuses {what}", code == 1 and reason in got[0].get("error", ""),
              got[0].get("error", err.strip())[:100])

    # 3. The unit tests
    if not os.path.isfile(UNIT_TESTS):
        check("unit tests legacy_wallet.* pass", False, f"{UNIT_TESTS} not found: build unit_tests first")
    else:
        os.makedirs(f"{TMP}/unit", exist_ok=True)
        r = subprocess.run([UNIT_TESTS, "--gtest_filter=legacy_wallet.*"], capture_output=True, text=True,
                           env={**ENV, "TMPDIR": f"{TMP}/unit"}, timeout=600)
        out = re.sub(r"\x1b\[[0-9;]*m", "", r.stdout + r.stderr)
        ran = re.findall(r"^\[       OK \] (legacy_wallet\.\w+)", out, re.M)
        failed = re.findall(r"^\[  FAILED  \] (legacy_wallet\.\w+) \(", out, re.M)
        check("unit tests legacy_wallet.* pass: legacy keys files refused and unchanged, a wrong password still "
              "named, Ombre's own wallet opens", r.returncode == 0 and len(ran) == 3 and not failed,
              f"passed {', '.join(ran) or 'none'}" + (f"; failed {', '.join(failed)}" if failed else "")
              + ("" if r.returncode == 0 else f"; exit code {r.returncode}"))
        left = os.listdir(f"{TMP}/unit")
        check("unit tests left no temporary folder", not left, ", ".join(left))

    # 4. ombre-wallet-cli refuses legacy Ombre's wallet files
    keys_files = legacy_keys_files()
    cli_dir = f"{TMP}/cli"
    place_legacy_wallets(cli_dir, keys_files)
    before = snapshot(cli_dir)
    for name in keys_files:
        for password, expect in (("test", REFUSED), ("wrong", "invalid password")):
            # the ring database folder: the wallet makes it before it loads anything; its default is in ~
            r = subprocess.run([f"{BIN}/ombre-wallet-cli", "--wallet-file", f"{cli_dir}/legacy-{name}", "--password",
                                password, "--offline", "--log-file", f"{TMP}/cli-{name}-{password}.log",
                                "--shared-ringdb-dir", f"{TMP}/ringdb-cli", "--command", "address"],
                               stdin=subprocess.DEVNULL, capture_output=True, text=True, env=ENV, timeout=300)
            out = r.stdout + r.stderr
            with open(f"{TMP}/cli-{name}-{password}.txt", "w") as f:
                f.write(out)
            said = next((line.strip() for line in out.splitlines() if line.startswith("Error")), "no error line")
            check(f"ombre-wallet-cli refuses legacy Ombre's {name} wallet with the " + ("right password, and does not "
                  "advise deleting a file" if password == "test" else "wrong password: invalid password"),
                  r.returncode != 0 and expect in out and DELETE_ADVICE not in out,
                  f"exit code {r.returncode}; " + said.replace(cli_dir + "/", "")[:100])
    after = snapshot(cli_dir)
    new = sorted(after.keys() - before.keys())
    states = [f"{k} {'unchanged' if after.get(k) == h else 'CHANGED'}" for k, h in before.items()]
    check("ombre-wallet-cli left both legacy wallets' files as they were, and wrote nothing else there",
          after == before, ", ".join(states) + (f"; new: {', '.join(new)}" if new else ""))

    # 5. Regtest: block 1 pays legacy wallets' claims; they restore as legacy.py says and spend them
    b1_spec = importlib.util.spec_from_file_location("block1", BLOCK1_PY)
    b1 = importlib.util.module_from_spec(b1_spec)
    b1_spec.loader.exec_module(b1)
    daemon = start([f"{BIN}/ombred", "--regtest", "--offline", "--fixed-difficulty", "1", "--no-zmq",
                    "--non-interactive", "--data-dir", f"{TMP}/daemon", "--rpc-bind-port", str(RPC),
                    "--p2p-bind-port", str(P2P), "--log-level", "0"], f"{TMP}/ombred.txt")
    wait_rpc(daemon, RPC, "get_info")
    wallets = f"{TMP}/wallets"
    os.makedirs(wallets)
    wallet = start([f"{BIN}/ombre-wallet-rpc", "--daemon-address", f"127.0.0.1:{RPC}", "--rpc-bind-port",
                    str(WALLET_RPC), "--disable-rpc-login", "--wallet-dir", wallets, "--log-file",
                    f"{TMP}/wallet-rpc.log", "--shared-ringdb-dir", f"{TMP}/ringdb", "--non-interactive"],
                   f"{TMP}/wallet-rpc.txt")
    wait_rpc(wallet, WALLET_RPC, "get_version")

    # ombre-wallet-rpc refuses legacy Ombre's wallet files too
    place_legacy_wallets(wallets, keys_files)
    before = snapshot(wallets)
    for name in keys_files:
        r = call(WALLET_RPC, "open_wallet", {"filename": f"legacy-{name}", "password": "test"})
        message = r.get("error", {}).get("message", "")
        check(f"ombre-wallet-rpc open_wallet refuses legacy Ombre's {name} wallet",
              "error" in r and REFUSED in message, message.replace(wallets + "/", "")[:100] or "it opened")
    after = snapshot(wallets)
    new = sorted(after.keys() - before.keys())
    check("ombre-wallet-rpc left both legacy wallets' files as they were, and wrote nothing else there",
          after == before, f"new: {', '.join(new)}" if new else "")

    rpc(WALLET_RPC, "create_wallet", {"filename": "receiver", "password": "", "language": "English"})
    receiver = rpc(WALLET_RPC, "get_address")["address"]
    rpc(WALLET_RPC, "close_wallet")
    claims = {"en-kurz": 5 * COIN, "en-long": 4 * COIN, "en-25": 3 * COIN}
    tools = {name: seed_json(V[name]["seed"]) for name in claims}
    manifest = "".join(f"{tools[name]['ombre_address']} {amount}\n" for name, amount in claims.items())
    manifest += f"{receiver} {BLOCK1_REWARD - sum(claims.values())}\n"
    tx = b1.claims_transaction(manifest.encode(), "mainnet")
    template = rpc(RPC, "get_block_template", {"wallet_address": receiver, "reserve_size": 0})
    blob = bytes.fromhex(template["blocktemplate_blob"])
    block = b1.block_header(blob[0], blob[1], int(time.time()), bytes.fromhex(template["prev_hash"]), 0) \
        + tx["blob"] + b1.varint(0)
    r = call(RPC, "submit_block", [block.hex()])
    miner_tx = rpc(RPC, "get_block_header_by_height", {"height": 1})["block_header"]["miner_tx_hash"] \
        if "error" not in r else ""
    check("regtest: block 1 with the claims transaction is accepted: 3 legacy wallets' claims and the rest to a "
          "receiver", "error" not in r and miner_tx == tx["hash"].hex(), f"miner transaction {miner_tx[:16]}..."
          if miner_tx else str(r.get("error")))
    rpc(RPC, "generateblocks", {"amount_of_blocks": 90, "wallet_address": receiver})
    height = rpc(RPC, "get_info")["height"]
    sweeps = {}
    for name, amount in claims.items():
        out = tools[name]
        if out["restore"] == "seed":
            res = rpc(WALLET_RPC, "restore_deterministic_wallet", {"filename": name, "password": "",
                                                                   "restore_height": 0, "seed": out["seed25"],
                                                                   "language": "English"})
            how = "restore_deterministic_wallet from legacy.py's 25 words"
        else:
            res = rpc(WALLET_RPC, "generate_from_keys", {"filename": name, "password": "", "restore_height": 0,
                                                         "address": out["ombre_address"], "spendkey": out["spend_key"],
                                                         "viewkey": out["view_key"]})
            how = "generate_from_keys with legacy.py's keys"
        rpc(WALLET_RPC, "refresh")
        balance = rpc(WALLET_RPC, "get_balance")
        incoming = rpc(WALLET_RPC, "incoming_transfers", {"transfer_type": "all"}).get("transfers", [])
        seen = [(t["block_height"], t["amount"]) for t in incoming]
        check(f"regtest: {name}, restored by {how}, is at legacy.py's Ombre address and has its claim of "
              f"{amount // COIN} OMB from block 1, unlocked", res.get("address") == V[name]["ombre"]
              and seen == [(1, amount)] and balance["balance"] == amount and balance["unlocked_balance"] == amount,
              f"incoming {seen}; balance {balance['balance']}, unlocked {balance['unlocked_balance']} at height "
              f"{height}")
        sweep = rpc(WALLET_RPC, "sweep_all", {"address": receiver, "account_index": 0})
        sweeps[name] = sweep.get("tx_hash_list", [])
        rpc(WALLET_RPC, "close_wallet")
    rpc(RPC, "generateblocks", {"amount_of_blocks": 1, "wallet_address": receiver})
    mined = set(rpc(RPC, "get_block", {"height": height}).get("tx_hashes", []))
    sent = {h for hashes in sweeps.values() for h in hashes}
    check(f"regtest: the 3 wallets spent their claims: block {height} holds their 3 transactions",
          len(sent) == 3 and sent == mined, f"{len(mined)} transactions in block {height}; sent "
          + ", ".join(f"{name} {len(h)}" for name, h in sweeps.items()))
    for name in [n for n in V if n not in claims]:
        out = seed_json(V[name]["seed"])
        r = call(WALLET_RPC, "generate_from_keys", {"filename": name, "password": "", "restore_height": 0,
                                                     "address": out["ombre_address"], "spendkey": out["spend_key"],
                                                     "viewkey": out["view_key"]})
        address = r.get("result", {}).get("address", "")
        check(f"regtest: {name} restores from legacy.py's keys at legacy.py's Ombre address",
              address == V[name]["ombre"], str(r.get("error", {}).get("message", ""))[:100])
        if "result" in r:
            rpc(WALLET_RPC, "close_wallet")
    r = call(WALLET_RPC, "restore_deterministic_wallet", {"filename": "fourteen", "password": "", "restore_height": 0,
                                                          "seed": V["en-kurz"]["seed"], "language": "English"})
    check("regtest: Ombre's wallet itself does not take a 14-word seed: legacy.py's keys are the way",
          "error" in r, r.get("error", {}).get("message", "it restored")[:100])
except Exception as e:
    detail = f"{type(e).__name__}: {e}"
    if isinstance(e, subprocess.TimeoutExpired):           # keep what the stopped program printed
        with open(f"{TMP}/timeout-output.txt", "w") as f:
            for part in (e.stdout, e.stderr):
                f.write(part.decode(errors="replace") if isinstance(part, bytes) else (part or ""))
        detail += f"; its output is in {TMP}/timeout-output.txt"
    check("test run completed", False, detail)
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
