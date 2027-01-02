#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.14 check, version 6 (commits 3.16, 3.19, 3.21, 3.29 and 3.30 brought later changes to seven files:
# portable_binary_iarchive.hpp, daemon.cpp, chaingen_main.cpp, net_ssl.cpp, abstract_tcp_server2.inl, net_node.h and
# test_peerlist.cpp. So part 2 looks at these in place of part 1). Standard library only; needs Python 3.15 or newer.
# Ombre 2.0.0 was made from Monero v0.18.5.4. Monero v0.18.5.5 followed on 3 December 2026 with fixes, and commit
# 3.14 brings them to Ombre:
#   - blockchain: a block of a side chain is held to the main chain's timestamp rule, the median of the 60 blocks
#     before it. Until then a side chain used all of its own blocks, however many, and when it took blocks from the
#     main chain it left the genesis block out, so a node that met a chain as a side chain could refuse a block
#     that a node following the same chain as its main chain accepted: the two would part ways;
#   - a varint cut off before its last byte is refused; the portable archive writes the smallest 64-bit integer
#     without overflow;
#   - epee: the end of an HTTP header block is found by the rules its parser uses, and the search goes on where it
#     stopped; no data race on the TLS write queue; it compiles with OpenSSL 4;
#   - p2p: a failed handshake always closes its connection; pingbacks are limited in number, per host and per
#     subnet, and stop with the node; outgoing connection attempts are remembered by address; DNS seed lookup is
#     removed (Ombre had no seed domains);
#   - wallet: a signed transaction set may leave out the key images that the wallet already has; the vendored
#     supercop refuses the point encodings that the reference decoder refuses;
#   - ombred warns about a ZMQ endpoint that is not bound to a loopback address.
# Not taken: Monero's version number, checkpoints and README, and changes to files that Ombre removed.
# The check:
#   1. 14 files are upstream's, byte for byte: 11 of Monero v0.18.5.5 that Ombre had not changed, and the 3 of
#      supercop's commit 7934c2ee4. Their git blob ids are upstream's;
#   2. the 7 other files that Ombre had changed, and the 7 named above, hold upstream's changes beside Ombre's own and
#      later ones, and nothing names what upstream removed;
#   3. the unit tests that came with the fixes pass, and so does peerlist_storage.store, which they changed;
#   4. the core test gen_block_ts_alt_chain, which came with the timestamp fix, passes: a block that the main
#      chain's rule accepts is accepted on a side chain of 62 blocks;
#   5. ombred --help warns at --zmq-rpc-bind-ip and --zmq-pub.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.14-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.14-check.py build/release/bin)
# --build FOLDER is the test build folder that holds unit_tests and core_tests (default build/tests).
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import argparse, os, re, shutil, subprocess, tempfile, time

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs")
p.add_argument("--build", default="build/tests", help="test build folder (default build/tests)")
args = p.parse_args()
BIN = os.path.abspath(args.bin)
UNIT = os.path.abspath(os.path.join(args.build, "tests", "unit_tests", "unit_tests"))
CORE = os.path.abspath(os.path.join(args.build, "tests", "core_tests", "core_tests"))
if not os.path.isfile("src/cryptonote_config.h"):
    sys.exit("src/cryptonote_config.h not found: run this from the Ombre source folder")
# upstream's files, as git stores them: their blob ids in Monero v0.18.5.5 (tag v0.18.5.5, commit 618450bc6)
MONERO_BLOB = {
    "contrib/epee/include/net/http_protocol_handler.h": "c301a05011fa31942687c329487b6d9d2a7013a5",
    "contrib/epee/include/net/http_protocol_handler.inl": "3d2c56241daa17f2e59fccb4f32440059bfb9d4a",
    "contrib/epee/include/net/levin_protocol_handler_async.h": "ae958afd66ca160febcbbe06ba2fa3742c8e1c74",
    "contrib/epee/include/net/net_utils_base.h": "41412716bb9d26ce6a5fdf24e6bb79ce8530f299",
    "external/boost/archive/portable_binary_oarchive.hpp": "d97b50b0126cffd0d0586400798324c0463ca06c",
    "src/common/varint.h": "8a7f2b7939f37b006d4f23e41c3d9b949afb1282",
    "src/rpc/zmq_server.cpp": "1cc3b7dbf69b888b120b842e56962c92045730c5",
    "tests/core_tests/block_validation.cpp": "bc6461c2ceb86b7962dd01aecaf54f9b5926cd4f",
    "tests/core_tests/block_validation.h": "e61d7316212ee46d2a1607e2929badff7f356c08",
    "tests/unit_tests/levin.cpp": "de4e50eacbde6511bb28209e7c4bd66ee6ff7c2f",
    "tests/unit_tests/varint.cpp": "0bf89dbe2b61a7bca636ed5c1b9c0d528d8d4cba",
}
# the vendored supercop's files that Monero v0.18.5.5's submodule update changed: their blob ids in
# github.com/monero-project/supercop at commit 7934c2ee48ec167e2bd8b2b049f8e1c99d757b7e
SUPERCOP_BLOB = {
    "external/supercop/crypto_sign/ed25519/amd64-64-24k/ge25519_scalarmult_base.c":
        "4c4e40711546716960343efc80dfb20c094e93cd",
    "external/supercop/crypto_sign/ed25519/amd64-64-24k/sc25519.h": "f4be2e72b299f8dec676487fb86deb71cff3191f",
    "external/supercop/src/amd64/amd64.c.inc": "b5463654a8f645d6ae6dc051ca16cf7fb30612dc",
}
BLOCKCHAIN, NET_NODE, CONFIG = "src/cryptonote_core/blockchain.cpp", "src/p2p/net_node.inl", "src/cryptonote_config.h"
ARGS, WALLET2, WALLET2_H = "src/daemon/command_line_args.h", "src/wallet/wallet2.cpp", "src/wallet/wallet2.h"
NODE_TEST, NET_SSL = "tests/unit_tests/node_server.cpp", "contrib/epee/src/net_ssl.cpp"
ARCHIVE, DAEMON = "external/boost/archive/portable_binary_iarchive.hpp", "src/daemon/daemon.cpp"
CORE_TESTS = "tests/core_tests/chaingen_main.cpp"
TCP_SERVER, NET_NODE_H = "contrib/epee/include/net/abstract_tcp_server2.inl", "src/p2p/net_node.h"
PEERLIST_TEST = "tests/unit_tests/test_peerlist.cpp"
# file: (what upstream's changes put there, what they removed, Ombre's own text that must still be there)
MERGED = {
    ARCHIVE: (("    if(negative && l != std::numeric_limits<boost::intmax_t>::min())\n",), ("    if(negative)\n"
               "        l = -l;\n",), ()),
    DAEMON: ((" Exposing ZMQ RPC to untrusted clients is unsafe, \"\n        \"even in restricted mode. Limit access "
              "to trusted clients, for example with an SSH tunnel. Override with --\" +\n",),
             ("Consider SSH tunnel or SSL proxy instead",), ("    tools::signal_handler::ignore();\n",)),
    CORE_TESTS: (("    GENERATE_AND_PLAY(gen_block_ts_alt_chain);\n",), (),
                 ("    GENERATE_AND_PLAY(txpool_future_receive_time);\n",)),
    BLOCKCHAIN: (("  const size_t count = std::min<uint64_t>(need_elements, start_top_height + 1);\n",
                  "    timestamps.push_back(m_db->get_block_timestamp(start_top_height - i));\n",
                  "      if (timestamps.size() < BLOCKCHAIN_TIMESTAMP_CHECK_WINDOW)\n"
                  "        timestamps.push_back(bei.bl.timestamp);\n"),
                 ("size_t stop_offset = start_top_height > need_elements",),
                 ("bool Blockchain::check_block_launch_time(", "uint64_t Blockchain::first_difficulty_height() const",
                  'expected_block_hashes_hash[] = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"')),
    NET_NODE: (("pending_pingbacks::reserve(const epee::net_utils::network_address& host)",
                "if (available == m_slots.end() || group_count >= max_per_group)",
                "    std::set<epee::net_utils::network_address> tried_addresses;\n",
                "      zone.m_net_server.get_config_object().close(context_.m_connection_id, false);\n    }\n"
                "    else if (!just_take_peerlist)",
                "bool node_server<t_payload_net_handler>::connect_to_seed(const network_zone& zone)"),
               ("get_dns_seed_nodes", "MIN_WANTED_SEED_NODES", "tried_peers", "if (!timeout)",
                "m_fallback_seed_nodes_added", "blocklist.moneropulse"),
               ("    // Ombre: no seed nodes yet (Monero's are removed); Ombre's are added here before launch\n"
                "    return {};\n",
                "      return {}; // Ombre: no Tor seed nodes yet (Monero's are removed)\n",
                "      return {}; // Ombre: no I2P seed nodes yet (Monero's are removed)\n",
                "    static const std::vector<std::string> dns_urls = {};\n")),
    CONFIG: ((), ("CRYPTONOTE_DNS_TIMEOUT_MS",),
             ("#define OMBRE_EMISSION_DIVISOR", "#define OMBRE_LAUNCH_HEIGHT", "BLOCK1_CLAIMS_TX_HASH")),
    ARGS: (('"IP for ZMQ RPC server to listen on. Only allow access from trusted clients"',
            '"Address for ZMQ PUB - tcp://ip:port or ipc://path. Only allow access from trusted clients"'),
           ('"IP for ZMQ RPC server to listen on"\n', '"Address for ZMQ pub - tcp://ip:port or ipc://path"\n'),
           ('WINDOWS_SERVICE_NAME = "Ombre Daemon";',)),
    WALLET2: (("std::function<const crypto::key_image(const size_t)>>{ [this, &kis](const size_t i) {\n"
               "        if (kis.empty())\n",),
              ("{ [&kis](const size_t i) {",),
              ("was made by another wallet, such as legacy Ombre's, and has not been ", '"ombre:" + address')),
    WALLET2_H: (("      // May be empty if the receiving wallet already knows the complete key images of all selected "
                 "transfers.\n",), (), ('MAGIC_FIELD("ombre wallet cache")',)),
    NODE_TEST: (("TEST(node_server, peer_group)", "TEST(node_server, pending_pingbacks_per_host)",
                 "TEST(node_server, pending_pingbacks_per_group)", "TEST(node_server, pending_pingbacks_total_limit)",
                 "TEST(node_server, pending_pingbacks_shutdown)"), (),
                ('"--p2p-bind-ip=127.0.0.2",', '"--regtest",', "cryptonote::txout_to_tagged_key{}")),
    NET_SSL: (("  X509_set_issuer_name(cert, X509_get_subject_name(cert));\n",), ("X509_NAME *name", "X509_set_issuer_name(cert, name)"),
              ("  if (auth.private_key_path.empty() && type == boost::asio::ssl::stream_base::client)\n",)),
    TCP_SERVER: (("        [this, self, on_write, buf]{\n",), ("        [this, self, on_write]{\n",),
                 ("    const bool running = m_state.status == status_t::RUNNING;\n",)),
    NET_NODE_H: (("  class pending_pingbacks\n", "    pending_pingbacks m_pending_pingbacks;\n",
                  "    bool connect_to_seed(const network_zone& zone);\n"),
                 ("m_seed_nodes_lock", "connect_to_seed(epee::net_utils::zone)", "boost/optional/optional_fwd.hpp"),
                 ("    boost::optional<peerid_type> check_connection_and_handshake_with_peer(",)),
    PEERLIST_TEST: (("  constexpr std::uint64_t high_bit_peer_id = std::uint64_t{1} << 63;\n",), ("EXPECT_EQ(84u, types.gray[0].id);",),
                    ("TEST(peer_list, a_gray_peer_that_has_stopped_pruning)",)),
}
# names that upstream's changes removed, and where no source file may use them any more
REMOVED = re.compile(r"CRYPTONOTE_DNS_TIMEOUT_MS|m_seed_nodes_list|get_dns_seed_nodes|m_enable_dns_seed_nodes|"
                     r"m_fallback_seed_nodes_added|m_seed_nodes_initialized|m_seed_nodes_lock|MIN_WANTED_SEED_NODES")
SOURCE_FOLDERS = ("src", "contrib/epee", "tests/unit_tests", "tests/core_tests")
SOURCE_KINDS = (".cpp", ".h", ".hpp", ".inl", ".c")
NEW_UNIT_TESTS = ("varint.truncated", "cn_format_utils.reject_truncated_final_varint", "levin.invoke_timer_refresh",
                  "node_server.peer_group", "node_server.pending_pingbacks_per_host",
                  "node_server.pending_pingbacks_per_group", "node_server.pending_pingbacks_total_limit",
                  "node_server.pending_pingbacks_shutdown")
CHANGED_UNIT_TESTS = ("peerlist_storage.store",)
CORE_TEST = "gen_block_ts_alt_chain"
ZMQ_WARNING = "Only allow access from trusted clients"
ENV = {**os.environ, "LANG": "en"}
TMP = tempfile.mkdtemp(prefix="ombre-3.14-")
results = []

def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))

def text(path):
    return open(path, encoding="utf-8", errors="replace").read()

def blob_id(path):
    """The id git gives the file's contents (git hash-object); the file need not be in the repository."""
    return subprocess.run(["git", "hash-object", "--no-filters", path], capture_output=True, text=True,
                          check=True).stdout.strip()

def differing(blobs):
    out = []
    for path, want in blobs.items():
        have = blob_id(path) if os.path.isfile(path) else "missing"
        if have != want:
            out.append(f"{path}: {have[:12]}, upstream's is {want[:12]}")
    return out

def run(cmd, limit, cwd=None):
    """Runs a test program; returns (exit code, its output). Exit code None when it was still running after
    `limit` seconds and was stopped."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=limit, cwd=cwd,
                           env={**ENV, "HOME": f"{TMP}/home"})
        out, rc = r.stdout + r.stderr, r.returncode
    except subprocess.TimeoutExpired as e:          # subprocess.run has stopped the program
        # what it printed on both of its streams; bytes here, whatever text=True asked for
        out = "".join(part.decode(errors="replace") if isinstance(part, bytes) else part
                      for part in (e.stdout, e.stderr) if part)
        rc = None
    out = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", out)            # the log lines' colour codes
    with open(f"{TMP}/run.log", "a") as log:
        log.write(f"=== {' '.join(cmd)}\n{out}\n")
    return rc, out

try:
    os.makedirs(f"{TMP}/home")

    # 1. Upstream's files
    wrong = differing(MONERO_BLOB)
    check(f"{len(MONERO_BLOB)} files are Monero v0.18.5.5's, byte for byte", not wrong, "; ".join(wrong[:3]))
    wrong = differing(SUPERCOP_BLOB)
    check(f"the {len(SUPERCOP_BLOB)} files of the vendored supercop are those of its commit 7934c2ee4", not wrong,
          "; ".join(wrong[:3]))
    decoder = text("external/supercop/src/amd64/amd64.c.inc")
    check("supercop's point decoder refuses an encoding that is not the canonical one, and x = 0 with the sign bit",
          "  if (memcmp(canonical, p, sizeof(canonical)) != 0)\n    return -1;\n" in decoder
          and "    if (fe25519_iseq_vartime(&r->x, &t))\n      return -1;\n" in decoder)

    # 2. The files where upstream's changes stand beside Ombre's own
    for path, (added, removed, ombre) in MERGED.items():
        source = text(path)
        problems = ([f"upstream's change is missing: {s.strip()[:50]!r}" for s in added if s not in source]
                    + [f"still there: {s.strip()[:50]!r}" for s in removed if s in source]
                    + [f"Ombre's own text is missing: {s.strip()[:50]!r}" for s in ombre if s not in source])
        check(f"{path} holds upstream's changes beside Ombre's own", not problems, "; ".join(problems[:3]))
    leftovers = []
    for folder in SOURCE_FOLDERS:
        for root, _, names in os.walk(folder):
            for name in sorted(names):
                if name.endswith(SOURCE_KINDS):
                    path = os.path.join(root, name)
                    leftovers += [f"{path}:{n}: {m[0]}" for n, line in enumerate(text(path).splitlines(), 1)
                                  if (m := REMOVED.search(line))]
    check("no source file names what upstream removed (the DNS seed lookup's variables and its timeout)",
          not leftovers, "; ".join(leftovers[:3]))

    # 3. The unit tests that came with the fixes
    wanted = NEW_UNIT_TESTS + CHANGED_UNIT_TESTS
    if not os.path.isfile(UNIT):
        check(f"the {len(wanted)} unit tests pass", False, f"{UNIT} not found: build unit_tests first")
    else:
        newest = max(os.path.getmtime(f"tests/unit_tests/{name}.cpp")
                     for name in ("levin", "node_server", "test_peerlist", "varint"))
        check("unit_tests is built, after the last change to its four test files that the fixes changed",
              os.path.getmtime(UNIT) > newest, UNIT)
        shutil.copytree("tests/data", f"{TMP}/data", symlinks=True)
        start = time.monotonic()
        rc, out = run([UNIT, "--data-dir", f"{TMP}/data", "--gtest_color=no",
                       f"--gtest_filter={':'.join(wanted)}"], 600)
        ok = set(re.findall(r"^\[       OK \] (\S+) \(", out, re.M))
        failed = sorted(set(re.findall(r"^\[  FAILED  \] (\S+?)(?:,| \()", out, re.M)))
        not_run = [name for name in wanted if name not in ok and name not in failed]
        check(f"the {len(NEW_UNIT_TESTS)} unit tests that came with the fixes pass, and peerlist_storage.store",
              rc == 0 and not failed and not not_run,
              ("stopped after 600 s; " if rc is None else "")
              + (f"failed: {', '.join(failed)}; " if failed else "")
              + (f"not run: {', '.join(not_run)}; " if not_run else "")
              + f"{len(ok)} passed in {time.monotonic() - start:.1f} s")

    # 4. The core test of the timestamp rule
    if not os.path.isfile(CORE):
        check(f"core test {CORE_TEST} passes", False, f"{CORE} not found: build core_tests first")
    else:
        check("core_tests is built, after the last change to block_validation.cpp and blockchain.cpp",
              os.path.getmtime(CORE) > max(os.path.getmtime("tests/core_tests/block_validation.cpp"),
                                           os.path.getmtime(BLOCKCHAIN)), CORE)
        start = time.monotonic()
        rc, out = run([CORE, "--generate_and_play_test_data", f"--filter={CORE_TEST}"], 600, cwd=TMP)
        check(f"core test {CORE_TEST} passes: a side chain of 62 blocks is held to the median of its last 60",
              rc == 0 and f"#TEST# Succeeded {CORE_TEST}" in out,
              ("stopped after 600 s" if rc is None else f"exit {rc}") + f", {time.monotonic() - start:.1f} s")

    # 5. The daemon's help
    if not os.path.isfile(f"{BIN}/ombred"):
        check("ombred --help warns at its two ZMQ options", False, f"{BIN}/ombred not found: build it first")
    else:
        help_text = subprocess.run([f"{BIN}/ombred", "--help"], capture_output=True, text=True, env=ENV,
                                   timeout=120).stdout
        joined = re.sub(r"\s+", " ", help_text)
        check("ombred --help warns at --zmq-rpc-bind-ip and at --zmq-pub: only allow access from trusted clients",
              f"IP for ZMQ RPC server to listen on. {ZMQ_WARNING}" in joined
              and f"ipc://path. {ZMQ_WARNING}" in joined, f"{joined.count(ZMQ_WARNING)} of 2 warnings")
except Exception as e:
    check("test run completed", False, f"{type(e).__name__}: {e}")

passed = sum(results)
if passed != len(results):
    print(f"\n{len(results) - passed} of {len(results)} checks FAILED. Logs kept in {TMP}")
    sys.exit(1)
shutil.rmtree(TMP)
print(f"\nALL {passed} CHECKS PASSED")
