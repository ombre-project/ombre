#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 2.4 DNS probe test, version 3 (runs before and after the renames of commit 2.5a). Needs the network; standard library only; needs Python 3.15 or newer and
# libunbound, which is already installed because monerod and the wallets link it.
#
# When Ombre first needs DNS (today only for OpenAlias names in the wallet), DNSResolver asks the system resolver
# (/etc/resolv.conf) for a TXT record with DNSSEC validation, using the root trust anchors in
# src/common/dns_utils.cpp. If the answer isn't validated, it switches to public resolvers over TCP.
# Commit 2.4 changed that probe from Monero's updates.moneropulse.org to the DNS root ".".
#
# Part 1 repeats the probe through libunbound itself for "." and for updates.moneropulse.org, on your network.
# Part 2 runs the real compiled probe: an offline Ombre wallet resolving an OpenAlias name, with DNS logging on.
# Run from the source folder:
#   python3.15 tests/ombre/commit-2.4-dns-probe.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-2.4-dns-probe.py build/release/bin)
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import ctypes, ctypes.util, os, re, shutil, subprocess, tempfile

BIN = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "build/release/bin")
# From commit 2.5a on, the programs are ombred and ombre-* and the version is Ombre's own (src/version.cpp.in).
# This check takes both from the bin folder and the source, so it runs before and after that commit.
def program(name):
    new = "ombred" if name == "monerod" else name.replace("monero-", "ombre-", 1)
    return new if os.path.exists(f"{BIN}/{new}") else name
VERSION = re.search(r'#define DEF_MONERO_VERSION "([^"]+)"', open("src/version.cpp.in").read())[1]
OMBRE_PROBE, MONERO_PROBE = ".", "updates.moneropulse.org"
DNS_TYPE_TXT, DNS_CLASS_IN = 16, 1
ENV = {**os.environ, "LANG": "en"}
TMP = tempfile.mkdtemp(prefix="ombre-2.4-dns-")
RINGDB = ["--shared-ringdb-dir", f"{TMP}/ringdb"]   # keep the test wallets' ring data out of ~/.shared-ringdb
results = []

def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))

class UbResult(ctypes.Structure):              # struct ub_result in unbound.h
    _fields_ = [("qname", ctypes.c_char_p), ("qtype", ctypes.c_int), ("qclass", ctypes.c_int),
                ("data", ctypes.POINTER(ctypes.c_void_p)), ("len", ctypes.POINTER(ctypes.c_int)),
                ("canonname", ctypes.c_char_p), ("rcode", ctypes.c_int),
                ("answer_packet", ctypes.c_void_p), ("answer_len", ctypes.c_int),
                ("havedata", ctypes.c_int), ("nxdomain", ctypes.c_int), ("secure", ctypes.c_int),
                ("bogus", ctypes.c_int), ("why_bogus", ctypes.c_char_p),
                ("was_ratelimited", ctypes.c_int), ("ttl", ctypes.c_int)]

def probe(lib, anchors, name):
    """What DNSResolver's probe sees: system resolver, the same anchors, a TXT query. Returns a dict."""
    ctx = lib.ub_ctx_create()
    try:
        lib.ub_ctx_resolvconf(ctx, None)
        lib.ub_ctx_hosts(ctx, None)
        for ta in anchors:
            lib.ub_ctx_add_ta(ctx, ta.encode())
        res = ctypes.POINTER(UbResult)()
        rc = lib.ub_resolve(ctx, name.encode(), DNS_TYPE_TXT, DNS_CLASS_IN, ctypes.byref(res))
        if rc != 0:
            return {"error": lib.ub_strerror(rc).decode()}
        r = res.contents
        out = {"rcode": r.rcode, "havedata": r.havedata, "secure": r.secure, "bogus": r.bogus,
               "why_bogus": r.why_bogus.decode(errors="replace") if r.why_bogus else ""}
        lib.ub_resolve_free(res)
        out["valid"] = bool(out["secure"] and not out["bogus"])   # dnssec_valid in DNSResolver::get_record
        return out
    finally:
        lib.ub_ctx_delete(ctx)

try:
    # Part 1: libunbound, as DNSResolver uses it
    path = ctypes.util.find_library("unbound") or "libunbound.so.8"
    lib = ctypes.CDLL(path)
    lib.ub_ctx_create.restype = ctypes.c_void_p
    lib.ub_ctx_delete.argtypes = [ctypes.c_void_p]
    lib.ub_ctx_resolvconf.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    lib.ub_ctx_hosts.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    lib.ub_ctx_add_ta.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    lib.ub_resolve.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_int,
                               ctypes.POINTER(ctypes.POINTER(UbResult))]
    lib.ub_resolve_free.argtypes = [ctypes.POINTER(UbResult)]
    lib.ub_strerror.restype = ctypes.c_char_p
    anchors = [a + "\n" for a in re.findall(r'"(\. IN DS [0-9A-F ]+)\\n"', open("src/common/dns_utils.cpp").read())]
    check("libunbound loaded; root trust anchors read from src/common/dns_utils.cpp",
          len(anchors) == 2, f"{path}; key tags {[a.split()[3] for a in anchors]}")
    ombre, monero = probe(lib, anchors, OMBRE_PROBE), probe(lib, anchors, MONERO_PROBE)
    for name, r in ((OMBRE_PROBE, ombre), (MONERO_PROBE, monero)):
        print(f"INFO  TXT {name!r}: {r}")
    check("Ombre's probe (\".\") is validated whenever Monero's (updates.moneropulse.org) is",
          not (monero.get("valid") and not ombre.get("valid")),
          "both validated: the system resolver is used" if ombre.get("valid") and monero.get("valid") else
          "neither validated: your resolver does not pass DNSSEC, so Monero and Ombre both switch to public "
          "resolvers over TCP" if not ombre.get("valid") and not monero.get("valid") else
          "only Ombre's validated" if ombre.get("valid") else "ONLY MONERO'S VALIDATED")

    # Part 2: the compiled probe, through an offline wallet resolving an OpenAlias name
    wallet = f"{TMP}/wallet"
    subprocess.run([f"{BIN}/{program('monero-wallet-cli')}", "--offline", *RINGDB, "--generate-new-wallet", wallet, "--password", "",
                    "--mnemonic-language", "English", "--log-file", f"{TMP}/gen.log", "version"],
                   input="\n", capture_output=True, text=True, timeout=120, env=ENV, check=True)
    subprocess.run([f"{BIN}/{program('monero-wallet-cli')}", "--offline", *RINGDB, "--wallet-file", wallet, "--password", "",
                    "--log-file", f"{TMP}/dns.log", "--log-level", "0,net.dns:DEBUG",
                    "address_book", "add", "example.com"],
                   input="\n", capture_output=True, text=True, timeout=300, env=ENV)
    log = open(f"{TMP}/dns.log", errors="replace").read()
    queried = "Performing DNSSEC TXT record query for ." in log
    fell_back = "Failed to verify DNSSEC record from ." in log
    check("wallet: the compiled probe queries \".\" and its result matches part 1",
          queried and fell_back == (not ombre.get("valid")),
          f"probe {'failed, switched to public TCP resolvers' if fell_back else 'passed, system resolver kept'}")
except Exception as e:
    check("test run completed", False, f"{type(e).__name__}: {e}")

passed = sum(results)
if passed != len(results):
    print(f"\n{len(results) - passed} of {len(results)} checks FAILED. Logs kept in {TMP}")
    sys.exit(1)
shutil.rmtree(TMP)
print(f"\nALL {passed} CHECKS PASSED")
