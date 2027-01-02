#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.12a check, version 4 (later commits list their unit tests in the CMake file too, so part 1 looks there for
# 3.12a's line only; and it knows what commit 3.30 changed in db_lmdb.cpp). Standard library only; needs Python 3.15 or
# newer, and the C compiler the build uses (cc).
# Legacy Ombre's daemon (1.x) and Ombre's keep their database in the same folder, <data folder>/lmdb, and both use
# ~/.ombre as the default data folder. Legacy Ombre's database is LMDB version 1; every Ombre database starts at
# version 5. Since the chain identity commit, BlockchainLMDB::open() refuses an older database instead of migrating
# it, but it read the version only after opening the database for writing. With --db-sync-mode fastest (LMDB's
# write map) that was too late: ombred grew legacy Ombre's data file to 1 GB and wrote into one of its free pages,
# then said "It has not been changed". With DBF_RDONLY, which the blockchain tools use, it failed on a missing table
# instead.
# Commit 3.12a reads the version through a read-only environment first, and adds two unit tests.
# The check:
#   1. source: db_lmdb.cpp is upstream's with exactly Ombre's changes, and the unit tests are listed in CMake and
#      cover LMDB versions 0 to 4 in every mode;
#   2. runs the unit tests legacy_database.* (from the test build folder);
#   3. builds a data folder as legacy Ombre's daemon leaves one (a version 1 database holding legacy Ombre's
#      genesis block, a peer list and a log), runs ombred on it in every --db-sync-mode, and checks that ombred
#      refuses it with its message and changes nothing in it but LMDB's lock file and the log it adds to;
#   4. runs ombred on Ombre's own database in every --db-sync-mode: it still opens.
# The legacy database is written with LMDB itself: the check links build/release's liblmdb.a, the library ombred
# uses, into a shared library in its temporary folder and calls it through ctypes. ombred runs offline, on mainnet
# (the folder legacy Ombre's daemon used), with RPC port 47744.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.12a-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.12a-check.py build/release/bin)
# --build FOLDER is the test build folder that holds unit_tests (default build/tests).
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import argparse, ctypes, hashlib, json, os, re, shutil, struct, subprocess, tempfile, time, urllib.request

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs")
p.add_argument("--build", default="build/tests", help="test build folder (default build/tests)")
args = p.parse_args()
BIN = os.path.abspath(args.bin)
DB_CPP = "src/blockchain_db/lmdb/db_lmdb.cpp"
UNIT_CMAKE = "tests/unit_tests/CMakeLists.txt"
UNIT_TEST = "tests/unit_tests/legacy_database.cpp"
for path in (DB_CPP, UNIT_CMAKE):
    if not os.path.isfile(path):
        sys.exit(f"{path} not found: run this from the Ombre source folder")
UPSTREAM_BLOB = {DB_CPP: "0e9638afa445b8f170c5e4026ff8aae8d839e08a"}       # Monero v0.18.5.4
LIBLMDB = os.path.join(os.path.dirname(BIN), "external", "db_drivers", "liblmdb", "liblmdb.a")
UNIT_TESTS = os.path.abspath(os.path.join(args.build, "tests", "unit_tests", "unit_tests"))
RPC, P2P = 47744, 47743
MODES = ("", "safe", "fast", "fastest")                   # "" is the default, fast:async:250000000bytes
OMBRE_GENESIS = "2332d5cb4390d0b05b54181b2ee43784092ec963cb417d5c291df69e68832a26"   # Ombre's mainnet block 0
# Legacy Ombre's mainnet genesis block as its daemon stores it: major and minor version 1, timestamp 0, no previous
# block, nonce 10000, the miner transaction GENESIS_TX of legacy Ombre's cryptonote_config.h, no other transaction.
LEGACY_GENESIS_BLOCK = bytes.fromhex(
    "0101000000000000000000000000000000000000000000000000000000000000000000102700"
    "00013c01ff00018094ebdc0302bc7ae26c871f8f18415e0fbd4776f9d4dbd5297c126bd99e26cf218ea0d6ec4a2101450a7665ca17a5ef3c"
    "691898068994569bb033012598c43068161b119459232700")
MDB_INTEGERKEY, MDB_DUPSORT, MDB_DUPFIXED, MDB_CREATE, MDB_RDONLY = 0x08, 0x04, 0x10, 0x40000, 0x20000
DUP = MDB_INTEGERKEY | MDB_DUPSORT | MDB_DUPFIXED
# the 13 tables legacy Ombre's daemon keeps, with its flags
LEGACY_TABLES = (("blocks", MDB_INTEGERKEY), ("block_info", DUP), ("block_heights", DUP), ("txs", MDB_INTEGERKEY),
                 ("tx_indices", DUP), ("tx_outputs", MDB_INTEGERKEY), ("output_txs", DUP), ("output_amounts", DUP),
                 ("spent_keys", DUP), ("txpool_meta", 0), ("txpool_blob", 0), ("hf_versions", MDB_INTEGERKEY),
                 ("properties", 0))
MESSAGE = ("The database in {folder} was made by another chain (LMDB version 1). It has not been changed. Move that "
           "folder elsewhere and start again.")
ENV = {**os.environ, "LANG": "en"}
TMP = tempfile.mkdtemp(prefix="ombre-3.12a-")
procs, results = [], []

# ---------------------------------------------------------------- the source, as commit 3.12a leaves it
HELPERS = r'''
// Ombre: every Ombre database starts at LMDB version 5. An older one was made by another chain, such as legacy
// Ombre, whose daemon keeps a version 1 database in the same folder (~/.ombre/lmdb). It is refused, never migrated.
static constexpr uint32_t OMBRE_FIRST_DB_VERSION = 5;

static DB_ERROR other_chain_database(const std::string& folder, uint32_t db_version)
{
  return DB_ERROR(("The database in " + folder + " was made by another chain (LMDB version "
    + std::to_string(db_version) + "). It has not been changed. Move that folder elsewhere and start again.").c_str());
}

// Ombre: reads the version of an existing database through a read-only environment, and refuses a database of
// another chain before anything can write to it. The version check in open() comes too late for that with LMDB's
// write map (--db-sync-mode fastest): mapping the file for writing grows it to the map size, and pages of the
// transaction that open() then aborts still reach the file. Anything this cannot read is left to open() to report.
static void refuse_other_chain_database(const std::string& folder)
{
  if (!boost::filesystem::exists(boost::filesystem::path(folder) / CRYPTONOTE_BLOCKCHAINDATA_FILENAME))
    return;
  MDB_env *env = nullptr;
  if (mdb_env_create(&env))
    return;
  uint32_t db_version = 0;
  bool found = false;
  MDB_txn *txn = nullptr;
  if (!mdb_env_set_maxdbs(env, 32) && !mdb_env_open(env, folder.c_str(), MDB_RDONLY | MDB_NORDAHEAD, 0644)
      && !mdb_txn_begin(env, NULL, MDB_RDONLY, &txn))
  {
    MDB_dbi dbi;
    MDB_val_str(k, "version");
    MDB_val v;
    if (!mdb_dbi_open(txn, LMDB_PROPERTIES, 0, &dbi) && !mdb_get(txn, dbi, &k, &v)
        && v.mv_size == sizeof(db_version))
    {
      memcpy(&db_version, v.mv_data, sizeof(db_version));
      found = true;
    }
    mdb_txn_abort(txn);
  }
  mdb_env_close(env);
  if (found && db_version < OMBRE_FIRST_DB_VERSION)
    throw0(other_chain_database(folder, db_version));
}

'''[1:]
OPEN = "void BlockchainLMDB::open(const std::string& filename, const int db_flags)\n"
OLD_FILES_END = '    throw DB_ERROR("Database could not be opened");\n  }\n\n'
CALL = "  refuse_other_chain_database(filename); // Ombre: before anything below can touch the file\n\n"
LATER = ("      MWARNING(\"Existing lmdb database was made by a later version (\" << db_version << \"). "
         "We don't know how it will change yet.\");\n      compatible = false;\n    }\n")
FALLBACK = '''
    else if (db_version < OMBRE_FIRST_DB_VERSION) // Ombre: if the read-only check above could not read it
    {
      txn.abort();
      mdb_env_close(m_env);
      m_open = false;
      throw0(other_chain_database(filename, db_version));
    }
'''[1:]
DB_EDITS = (  # (upstream text, Ombre's text), each found exactly once in upstream's file
    (OPEN, HELPERS + OPEN),
    (OLD_FILES_END, OLD_FILES_END + CALL),
    (LATER, LATER + FALLBACK),
    ('MFATAL("Please run monerod once to convert the database.");',
     'MFATAL("Please run ombred once to convert the database.");'),
    # commit 3.30: readers go on while the database grows
    ("void lmdb_resized(MDB_env *env, int isactive)\n{\n",
     "void lmdb_resized(MDB_env *env, int isactive)\n{\n"
     "  // Ombre: give up our own place before we ask for the gate. Another thread may hold the gate already, for the same\n"
     "  // reason, and wait until no transaction is active.\n"
     "  if (isactive)\n    mdb_txn_safe::increment_txns(-1);\n"),
    ("  uint64_t old = mei.me_mapsize;\n\n  if (isactive)\n    mdb_txn_safe::increment_txns(-1);\n",
     "  uint64_t old = mei.me_mapsize;\n\n"),
    ("    lmdb_resized(mdb_txn_env(txn), 0);\n", "    lmdb_resized(mdb_txn_env(txn), 1);\n"),
)

def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))

def upstream(path):
    r = subprocess.run(["git", "cat-file", "blob", UPSTREAM_BLOB[path]], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"upstream's {path} (blob {UPSTREAM_BLOB[path]}) is not in this repository")
    return r.stdout

def rebuild(path, edits):
    """Upstream's file with the edits; None and the reason if an edit's upstream text is not there exactly once."""
    text = upstream(path)
    for old, new in edits:
        if text.count(old) != 1:
            return None, f"{old[:60]!r} is in upstream's file {text.count(old)} times"
        text = text.replace(old, new)
    return text, ""

def first_difference(a, b):
    la, lb = a.splitlines(), b.splitlines()
    for n, (x, y) in enumerate(zip(la, lb), 1):
        if x != y:
            return f"line {n}: expected {x[:70]!r}, found {y[:70]!r}"
    return f"expected {len(la)} lines, found {len(lb)}"

def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()

def snapshot(folder):
    """Relative path -> (size, SHA-256) of every file under folder."""
    out = {}
    for root, _, files in os.walk(folder):
        for name in files:
            full = os.path.join(root, name)
            out[os.path.relpath(full, folder)] = (os.path.getsize(full), sha256(full))
    return out

# ---------------------------------------------------------------- LMDB through ctypes
class MDB_val(ctypes.Structure):
    _fields_ = [("mv_size", ctypes.c_size_t), ("mv_data", ctypes.c_void_p)]

def lmdb_library():
    """build/release's liblmdb.a (compiled with -fPIC) linked into a shared library."""
    if not os.path.isfile(LIBLMDB):
        raise RuntimeError(f"{LIBLMDB} not found: build the programs first")
    cc = shutil.which("cc") or shutil.which("gcc")
    if not cc:
        raise RuntimeError("no C compiler (cc) found")
    so = os.path.join(TMP, "liblmdb.so")
    subprocess.run([cc, "-shared", "-o", so, "-Wl,--whole-archive", LIBLMDB, "-Wl,--no-whole-archive", "-lpthread"],
                   check=True, capture_output=True, text=True)
    lib = ctypes.CDLL(so)
    lib.mdb_strerror.restype = ctypes.c_char_p
    return lib

def lmdb_call(lib, rc, what):
    if rc:
        raise RuntimeError(f"LMDB {what}: {lib.mdb_strerror(rc).decode()}")

def write_legacy_database(lib, folder, version=1):
    """A database as legacy Ombre's daemon writes one: its 13 tables, its mainnet genesis block, and the version."""
    os.makedirs(folder)
    env, txn = ctypes.c_void_p(), ctypes.c_void_p()
    lmdb_call(lib, lib.mdb_env_create(ctypes.byref(env)), "mdb_env_create")
    try:
        lmdb_call(lib, lib.mdb_env_set_maxdbs(env, 32), "mdb_env_set_maxdbs")
        lmdb_call(lib, lib.mdb_env_open(env, folder.encode(), 0, 0o644), "mdb_env_open")
        lmdb_call(lib, lib.mdb_txn_begin(env, None, 0, ctypes.byref(txn)), "mdb_txn_begin")
        rows = {"blocks": (struct.pack("<Q", 0), LEGACY_GENESIS_BLOCK),
                "properties": (b"version\0", struct.pack("<I", version))}    # the key keeps its NUL
        for name, flags in LEGACY_TABLES:
            dbi = ctypes.c_uint()
            lmdb_call(lib, lib.mdb_dbi_open(txn, name.encode(), flags | MDB_CREATE, ctypes.byref(dbi)), name)
            if name in rows:
                k, v = (ctypes.create_string_buffer(b, len(b)) for b in rows[name])
                key = MDB_val(len(rows[name][0]), ctypes.cast(k, ctypes.c_void_p))
                val = MDB_val(len(rows[name][1]), ctypes.cast(v, ctypes.c_void_p))
                lmdb_call(lib, lib.mdb_put(txn, dbi, ctypes.byref(key), ctypes.byref(val), 0), f"put {name}")
        lmdb_call(lib, lib.mdb_txn_commit(txn), "mdb_txn_commit")
        txn = None
    finally:
        if txn:
            lib.mdb_txn_abort(txn)
        lib.mdb_env_close(env)

def read_version(lib, folder):
    """The database's version, read through a read-only environment."""
    env, txn = ctypes.c_void_p(), ctypes.c_void_p()
    lmdb_call(lib, lib.mdb_env_create(ctypes.byref(env)), "mdb_env_create")
    try:
        lmdb_call(lib, lib.mdb_env_set_maxdbs(env, 32), "mdb_env_set_maxdbs")
        lmdb_call(lib, lib.mdb_env_open(env, folder.encode(), MDB_RDONLY, 0o644), "mdb_env_open")
        lmdb_call(lib, lib.mdb_txn_begin(env, None, MDB_RDONLY, ctypes.byref(txn)), "mdb_txn_begin")
        dbi = ctypes.c_uint()
        lmdb_call(lib, lib.mdb_dbi_open(txn, b"properties", 0, ctypes.byref(dbi)), "properties")
        k = ctypes.create_string_buffer(b"version\0", 8)
        key, val = MDB_val(8, ctypes.cast(k, ctypes.c_void_p)), MDB_val()
        lmdb_call(lib, lib.mdb_get(txn, dbi, ctypes.byref(key), ctypes.byref(val)), "get version")
        return struct.unpack("<I", ctypes.string_at(val.mv_data, val.mv_size))[0]
    finally:
        if txn:
            lib.mdb_txn_abort(txn)
        lib.mdb_env_close(env)

# ---------------------------------------------------------------- ombred
def ombred(data, mode):
    cmd = [f"{BIN}/ombred", "--data-dir", data, "--offline", "--non-interactive", "--no-igd", "--no-zmq",
           "--p2p-bind-port", str(P2P), "--rpc-bind-port", str(RPC)]
    return cmd + (["--db-sync-mode", mode] if mode else [])

def rpc(method, path="json_rpc", timeout=10):
    body = {"jsonrpc": "2.0", "id": "0", "method": method} if path == "json_rpc" else {}
    req = urllib.request.Request(f"http://127.0.0.1:{RPC}/{path}", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        out = json.load(r)
    return out["result"] if path == "json_rpc" else out

def wait_rpc(proc, secs=180):
    end = time.time() + secs
    while time.time() < end:
        if proc.poll() is not None:
            raise RuntimeError(f"no RPC answer on port {RPC}: ombred stopped with exit code {proc.returncode}")
        try:
            return rpc("get_info")
        except Exception:
            time.sleep(1)
    raise RuntimeError(f"no RPC answer on port {RPC} within {secs} s")

def mode_name(mode):
    return mode or "default"

try:
    # 1. Source
    have = open(DB_CPP).read()
    want, why = rebuild(DB_CPP, DB_EDITS)
    check(f"source: {DB_CPP} is upstream's with exactly Ombre's changes", want == have,
          why or ("" if want == have else first_difference(want, have)))
    listed = open(UNIT_CMAKE).read().count("\n  legacy_database.cpp\n")
    check(f"source: {UNIT_CMAKE} lists legacy_database.cpp", listed == 1, "" if listed == 1 else f"{listed} times")
    body = have[have.index(OPEN):]
    order = [body.find(s) for s in ("refuse_other_chain_database(filename);", "#ifdef WIN32", "mdb_env_create(&m_env)",
                                    "mdb_txn_begin(m_env")]
    check("source: open() refuses another chain's database before the NTFS settings, the environment and the first "
          "transaction", -1 not in order and order == sorted(order), f"offsets {order}")
    test = open(UNIT_TEST).read() if os.path.isfile(UNIT_TEST) else ""
    needs = {"versions 0 to 4": "for (uint32_t version = 0; version < 5; ++version)",
             "every mode": "const int MODES[] = {0, DBF_SAFE, DBF_FAST, DBF_FASTEST, DBF_RDONLY};",
             "the message": '"made by another chain (LMDB version " + std::to_string(version) + ")"',
             "the file's size": "EXPECT_EQ(before.size(), size_after)",
             "its bytes": "EXPECT_TRUE(before == read_file(data_file))",
             "the folder's files": "EXPECT_EQ(file_names(folder.path)",
             "legacy Ombre's 13 tables": '{"hf_versions", MDB_INTEGERKEY}, {"properties", 0}};',
             "Ombre's own database": "TEST(legacy_database, ombre_database_opens)"}
    missing = [what for what, s in needs.items() if s not in test]
    check(f"source: {UNIT_TEST} checks " + ", ".join(needs), test and not missing,
          "missing: " + ", ".join(missing) if missing else "")

    # 2. The unit tests
    if not os.path.isfile(UNIT_TESTS):
        check("unit tests legacy_database.* pass", False, f"{UNIT_TESTS} not found: build unit_tests first")
    else:
        os.makedirs(f"{TMP}/unit", exist_ok=True)
        r = subprocess.run([UNIT_TESTS, "--gtest_filter=legacy_database.*"], capture_output=True, text=True,
                           env={**ENV, "TMPDIR": f"{TMP}/unit"}, timeout=600)
        out = re.sub(r"\x1b\[[0-9;]*m", "", r.stdout + r.stderr)
        ran = re.findall(r"^\[       OK \] (legacy_database\.\w+)", out, re.M)
        failed = re.findall(r"^\[  FAILED  \] (legacy_database\.\w+) \(", out, re.M)
        check("unit tests legacy_database.* pass: versions 0 to 4 refused unchanged in all 5 modes, and Ombre's own "
              "database opens", r.returncode == 0 and len(ran) == 2 and not failed,
              f"passed {', '.join(ran) or 'none'}" + (f"; failed {', '.join(failed)}" if failed else "")
              + ("" if r.returncode == 0 else f"; exit code {r.returncode}"))
        left = os.listdir(f"{TMP}/unit")
        check("unit tests left no temporary folder", not left, ", ".join(left))

    # 3. ombred on a data folder as legacy Ombre's daemon leaves one
    lib = lmdb_library()
    legacy, LOG_BEFORE = f"{TMP}/legacy", b"legacy Ombre's log\n"
    write_legacy_database(lib, f"{legacy}/lmdb")
    with open(f"{legacy}/p2pstate.bin", "wb") as f:
        f.write(b"legacy Ombre's peer list\n")
    with open(f"{legacy}/ombre.log", "wb") as f:
        f.write(LOG_BEFORE)
    check("the legacy data folder is ready: a version 1 database with legacy Ombre's genesis block",
          read_version(lib, f"{legacy}/lmdb") == 1, f"data.mdb {os.path.getsize(f'{legacy}/lmdb/data.mdb'):,} bytes")
    for mode in MODES:
        data = f"{TMP}/legacy-{mode_name(mode)}"
        shutil.copytree(legacy, data)
        before = snapshot(data)
        r = subprocess.run(ombred(data, mode), capture_output=True, text=True, env=ENV, timeout=300,
                           stdin=subprocess.DEVNULL)
        out = re.sub(r"\x1b\[[0-9;]*m", "", r.stdout + r.stderr)
        with open(f"{TMP}/ombred-legacy-{mode_name(mode)}.txt", "w") as f:
            f.write(out)
        after = snapshot(data)
        said = MESSAGE.format(folder=f"{data}/lmdb") in out
        same = after.get("lmdb/data.mdb") == before["lmdb/data.mdb"]
        check(f"ombred --db-sync-mode {mode_name(mode)} refuses the legacy database with its message, and leaves "
              "data.mdb byte for byte as it was", r.returncode != 0 and said and same,
              f"exit code {r.returncode}; message {'printed' if said else 'missing'}; data.mdb "
              f"{after.get('lmdb/data.mdb', (0, ''))[0]:,} bytes, " + ("unchanged" if same else "CHANGED from "
              f"{before['lmdb/data.mdb'][0]:,} bytes"))
        with open(f"{data}/ombre.log", "rb") as f:
            log = f.read()
        changed = sorted(k for k in after.keys() | before.keys() if after.get(k) != before.get(k))
        others = [k for k in changed if k not in ("lmdb/lock.mdb", "ombre.log", "lmdb/data.mdb")]
        check(f"ombred --db-sync-mode {mode_name(mode)} changes nothing else in the folder but LMDB's lock file and "
              "the log it adds to; the peer list stays", not others and after.get("p2pstate.bin") == before[
              "p2pstate.bin"] and log.startswith(LOG_BEFORE) and len(log) > len(LOG_BEFORE),
              f"changed: {', '.join(changed) or 'nothing'}" + (f"; unexpected: {', '.join(others)}" if others else ""))
    check("the legacy database still reads as version 1 after the four runs",
          all(read_version(lib, f"{TMP}/legacy-{mode_name(m)}/lmdb") == 1 for m in MODES))

    # 4. ombred on Ombre's own database
    own = f"{TMP}/ombre"
    for mode in MODES + ("",):                            # the first run makes the database
        with open(f"{TMP}/ombred-own.txt", "a") as log:
            proc = subprocess.Popen(ombred(own, mode), stdin=subprocess.DEVNULL, env=ENV, stdout=log,
                                    stderr=subprocess.STDOUT)
        procs.append(proc)
        info = wait_rpc(proc)
        rpc("stop_daemon", path="stop_daemon")
        code = proc.wait(timeout=180)
        check(f"ombred --db-sync-mode {mode_name(mode)} opens Ombre's own mainnet database and stops cleanly",
              info.get("height") == 1 and info.get("top_block_hash") == OMBRE_GENESIS and code == 0,
              f"height {info.get('height')}, block 0 {info.get('top_block_hash', '')[:16]}..., exit code {code}")
except Exception as e:
    detail = f"{type(e).__name__}: {e}"
    if isinstance(e, subprocess.TimeoutExpired):           # keep what the stopped program printed
        with open(f"{TMP}/timeout-output.txt", "w") as f:
            for part in (e.stdout, e.stderr):
                f.write(part.decode(errors="replace") if isinstance(part, bytes) else (part or ""))
        detail += f"; its output is in {TMP}/timeout-output.txt"
    check("test run completed", False, detail)
finally:
    for proc in procs:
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
