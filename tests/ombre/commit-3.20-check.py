#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Commit 3.20 check. Standard library only; needs Python 3.15 or newer.
# Commit 3.20 repairs file names with other letters than a to z on Windows, takes two fixes from Monero's master, and
# closes two gaps in the signal handler:
#   - Windows passed options and file names in the code page of the system, and the programs took them for UTF-8. With a
#     folder like C:\José ombred.exe crashed, and ombre-wallet-rpc.exe could not save a wallet. Now a manifest in each
#     program asks for UTF-8, which Windows 10 gives from version 1903 on;
#   - pull request #11899, by selsta: ombre-wallet-cli made the key for its ring database from the spend key after that
#     had been encrypted, so the key was another one each time, and no ring was found again;
#   - #11901, by jpk68: an address from OpenAlias is shown only if it is one. Before, any text of the right length was;
#   - a signal that comes while a program installs its handler waits for it. Before, it could end the program;
#   - on Windows, Ctrl+C or Ctrl+Break can come while a program ends already. The handler's mutex is never destroyed.
# The check:
#   1. source: the changes are in place, the manifest is as Windows wants it, and the programs are built after them;
#   2. the unit tests for the signal handler and for OpenAlias pass;
#   3. ombre-wallet-cli finds a ring again after it was closed.
# ombre-wallet-cli runs offline, in a terminal that Python makes, so all this needs Linux or macOS.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.20-check.py build/release/bin
#   (or: uv run --python 3.15 tests/ombre/commit-3.20-check.py build/release/bin)
# --build FOLDER is the test build folder that holds unit_tests (default build/tests).
# --windows FOLDER does something else: it looks for the manifest in every .exe file of a folder. That needs neither the
# source nor Linux.
import sys

if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import argparse, os, pathlib, re, shutil, signal, struct, subprocess, tempfile, time
import xml.etree.ElementTree as xml

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs")
p.add_argument("--build", default="build/tests", help="test build folder (default build/tests)")
p.add_argument("--windows", metavar="FOLDER", help="look for the manifest in the .exe files of this folder, no more")
args = p.parse_args()
BIN = os.path.abspath(args.bin)
UNIT = os.path.abspath(os.path.join(args.build, "tests", "unit_tests", "unit_tests"))
UTIL_H, UTIL, DNS, WALLET2 = (
    "src/common/util.h",
    "src/common/util.cpp",
    "src/common/dns_utils.cpp",
    "src/wallet/wallet2.cpp",
)
CMAKE, RC, MANIFEST = "src/CMakeLists.txt", "src/common/utf-8.rc", "src/common/utf-8.manifest"
UTIL_TEST, DNS_TEST = "tests/unit_tests/util.cpp", "tests/unit_tests/address_from_url.cpp"
UNIT_TESTS = (
    "signal_handler.gets_a_signal_that_comes_during_install",
    "AddressFromTXT.Success",
    "AddressFromTXT.Failure",
)
RT_MANIFEST, CODE_PAGE = 24, "{http://schemas.microsoft.com/SMI/2019/WindowsSettings}activeCodePage"
# file: (what the commit puts there, once each; what it removed)
CHANGES = {
    UTIL_H: (
        (
            "        m_handler = t;\n        m_ignoring = false;\n      }\n      return TRUE == ::SetConsoleCtrl",
            "      m_handler = t;\n      /* Only blocks SIGINT, SIGTERM and SIGPIPE */\n      sigaction(SIGINT, ",
            "      pthread_sigmask(SIG_BLOCK, &sa.sa_mask, &before);\n      m_thread = pthread_self();\n",
            "      pthread_sigmask(SIG_SETMASK, &before, NULL);\n      return true;\n",
            "        if (!m_ignoring)\n          m_handler(type);\n",
            "    static boost::mutex &m_mutex;\n",
        ),
        (),
    ),
    UTIL: (("  boost::mutex &signal_handler::m_mutex = *new boost::mutex;\n",), ()),
    DNS: (
        ("  if (!tools::base58::decode_addr(addr, tag, data))\n    return {};\n  return addr;\n",),
        ("      return s.substr(pos, 95);\n",),
    ),
    WALLET2: (
        ("void wallet2::setup_keys(const epee::wipeable_string &password)\n{\n  get_ringdb_key();\n",),
        ("HASH_KEY_WALLET_CACHE);\n\n  get_ringdb_key();\n",),
    ),
    CMAKE: (
        (
            "  if (WIN32)\n    # The code takes options and file names for UTF-8. ",
            '"${monero_SOURCE_DIR}/src/common/utf-8.rc")\n  endif()\n',
        ),
        (),
    ),
    RC: (('\n1 24 "utf-8.manifest"\n',), ()),
}
KEY_IMAGE, RING = "ab" * 32, "3 14 15 35 65 79 89 92"
ENV = {**os.environ, "LANG": "en", "TERM": "xterm"}
procs, results = [], []


# ---------------------------------------------------------------- helpers
def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))


def text(path):
    return open(path, encoding="utf-8", errors="replace").read()


def code_page(manifest):
    """What a manifest asks for."""
    try:
        root = xml.fromstring(manifest)
    except xml.ParseError as e:
        return f"no XML: {e}"
    pages = [page.text for page in root.iter(CODE_PAGE)]
    right = root.tag == "{urn:schemas-microsoft-com:asm.v1}assembly" and root.get("manifestVersion") == "1.0"
    return pages[0] if right and len(pages) == 1 else f"root {root.tag}, code pages {pages}"


def manifests(path):
    """The manifests in a Windows program: a list of (id, language, content)."""
    data = pathlib.Path(path).read_bytes()
    u16, u32 = (lambda at, form=form: struct.unpack_from(form, data, at)[0] for form in ("<H", "<I"))
    pe = u32(0x3C)
    if data[:2] != b"MZ" or data[pe : pe + 4] != b"PE\0\0":
        raise ValueError("this is no Windows program")
    optional = pe + 24
    directories = optional + {0x20B: 112, 0x10B: 96}[u16(optional)]
    sections = [struct.unpack_from("<IIII", data, optional + u16(pe + 20) + 40 * n + 8) for n in range(u16(pe + 6))]

    def place(rva):
        return next(raw + rva - start for size, start, raw_size, raw in sections if start <= rva < start + raw_size)

    if not (table := u32(directories + 2 * 8)):
        return []
    base = place(table)

    def entries(at):
        """The entries of one folder of the resource tree: (id or place of the name, where it points to)."""
        count = u16(at + 12) + u16(at + 14)
        return [(u32(at + 16 + 8 * n), base + (u32(at + 20 + 8 * n) & 0x7FFFFFFF)) for n in range(count)]

    return [
        (name, language, data[place(u32(at)) :][: u32(at + 4)])
        for kind, names in entries(base)
        if kind == RT_MANIFEST
        for name, languages in entries(names)
        for language, at in entries(languages)
    ]


def wallet_cli(name, new, *steps):
    """Opens a wallet with ombre-wallet-cli in a terminal, and types something each time that a text comes. What it
    printed, and its exit code."""
    ours, its = os.openpty()
    out = f"{TMP}/{name}.txt"
    with open(out, "w") as f:
        proc = subprocess.Popen(
            [
                f"{BIN}/ombre-wallet-cli",
                "--offline",
                "--generate-new-wallet" if new else "--wallet-file",
                f"{TMP}/w",
                "--password",
                "x",
                *(["--mnemonic-language", "English"] if new else []),
                "--log-file",
                f"{TMP}/{name}.log",
                "--shared-ringdb-dir",
                f"{TMP}/ringdb",
            ],
            stdin=its,
            stdout=f,
            stderr=subprocess.STDOUT,
            env=ENV,
            start_new_session=True,
        )
    procs.append(proc)
    os.close(its)
    seen = 0
    for comes, answer in steps:
        end = time.time() + 120
        while not (found := re.search(comes, text(out)[seen:])):
            if proc.poll() is not None or time.time() > end:
                raise RuntimeError(f"ombre-wallet-cli did not get to {comes!r}: {text(out)[-200:]!r}")
            time.sleep(0.05)
        seen += found.end()
        os.write(ours, answer.encode() + b"\n")
    code = proc.wait(timeout=120)
    os.close(ours)
    return text(out), code


def windows(folder):
    """The other thing that this script does: looks for the manifest in every .exe file of a folder."""
    names = sorted(pathlib.Path(folder).glob("*.exe"))
    if not names:
        sys.exit(f"there is no .exe file in {folder}")
    for path in names:
        try:
            found = manifests(path)
            pages = [code_page(content) for name, _, content in found if name == 1]
            check(
                f"{path.name} asks Windows for UTF-8",
                pages == ["UTF-8"],
                "" if pages == ["UTF-8"] else found or "no manifest",
            )
        except (ValueError, KeyError, StopIteration, struct.error) as e:
            check(f"{path.name} asks Windows for UTF-8", False, f"{type(e).__name__}: {e}")


def finish():
    failed = results.count(False)
    print(f"\n{failed} of {len(results)} checks FAILED" if failed else f"\nALL {len(results)} CHECKS PASSED")
    return failed


if args.windows:
    windows(args.windows)
    sys.exit(1 if finish() else 0)
if not os.path.isfile(WALLET2):
    sys.exit(f"{WALLET2} not found: run this from the Ombre source folder")
TMP = tempfile.mkdtemp(prefix="ombre-3.20-")

try:
    # 1. Source
    for path, (added, removed) in CHANGES.items():
        source = text(path)
        problems = [f"{source.count(s)} times: {s.strip()[:60]!r}" for s in added if source.count(s) != 1] + [
            f"still there: {s.strip()[:60]!r}" for s in removed if s in source
        ]
        check(f"source: {path} is as it should be", not problems, "; ".join(problems[:3]))
    page = code_page(pathlib.Path(MANIFEST).read_bytes())
    check(f"source: {MANIFEST} asks Windows for UTF-8", page == "UTF-8", "" if page == "UTF-8" else page)
    for path, files in (
        (f"{BIN}/ombred", (UTIL_H, UTIL, DNS)),
        (f"{BIN}/ombre-wallet-rpc", (UTIL_H, UTIL, DNS, WALLET2)),
        (f"{BIN}/ombre-wallet-cli", (UTIL_H, UTIL, DNS, WALLET2)),
        (UNIT, (UTIL_H, UTIL, DNS, WALLET2, UTIL_TEST, DNS_TEST)),
    ):
        check(
            f"{os.path.basename(path)} is built, after the last change to these files",
            os.path.isfile(path) and os.path.getmtime(path) > max(map(os.path.getmtime, files)),
            path,
        )

    # 2. The unit tests
    if not os.path.isfile(UNIT):
        check(f"the {len(UNIT_TESTS)} unit tests pass", False, f"{UNIT} not found: build it first")
    else:
        os.makedirs(f"{TMP}/home")
        r = subprocess.run(
            [UNIT, "--gtest_filter=" + ":".join(UNIT_TESTS)],
            cwd=os.path.dirname(UNIT),
            timeout=600,
            env={**os.environ, "HOME": f"{TMP}/home"},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
        )
        passed = set(re.findall(r"\[       OK \] (\S+)", r.stdout))
        missing = [t for t in UNIT_TESTS if t not in passed]
        check(
            f"the {len(UNIT_TESTS)} unit tests pass",
            r.returncode == 0 and not missing,
            f"exit {r.returncode}" + (f", did not pass: {', '.join(missing)}" if missing else ""),
        )

    # 3. The ring database: one ring goes in, and the wallet is closed and opened twice
    known = f"{KEY_IMAGE} absolute {RING}"
    out, code = wallet_cli(
        "first",
        True,
        (r"Do you want to do it now\?", "N"),
        (r"\[wallet ", f"set_ring {known}"),
        (r"\[wallet ", f"print_ring {KEY_IMAGE}"),
        (r"absolute [\d ]{20}|not spent", "exit"),
    )
    check(
        "ombre-wallet-cli puts a ring into its database and finds it", code == 0 and known in out, f"exit code {code}"
    )
    found = []
    for name in ("second", "third"):
        out, code = wallet_cli(
            name, False, (r"\[wallet ", f"print_ring {KEY_IMAGE}"), (r"absolute [\d ]{20}|not spent", "exit")
        )
        found.append(code == 0 and known in out)
    check("it finds the ring again after it was closed, twice", found == [True, True], f"found: {found}")
except Exception as e:
    check("test run completed", False, f"{type(e).__name__}: {e}")
finally:
    for proc in reversed(procs):
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                proc.kill()
if finish():
    print(f"Logs kept in {TMP}")
    sys.exit(1)
shutil.rmtree(TMP, ignore_errors=True)
