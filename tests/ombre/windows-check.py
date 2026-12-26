#!/usr/bin/env python3
# Starts Ombre's Windows programs on Windows. The release workflow does this with every build, before anybody else does;
# on any PC with Windows 10 1903 or newer it is
#   python windows-check.py FOLDER          (FOLDER holds the .exe files, as they come out of the .zip file)
# Standard library only. Unlike the other checks it takes any Python from 3.9 on, because GitHub's Windows machines come
# with an older one than 3.15. On Linux it can start the programs with Wine, from the source folder:
#   python3.15 tests/ombre/windows-check.py --wine wine FOLDER
# Wine 9.0 cannot map a file that grows, though: ombred.exe fails there, unless its LMDB was changed for that.
#   1. every program prints its version;
#   2. ombred.exe and ombre-wallet-rpc.exe work in a folder whose name has letters that no code page of Windows but
#      UTF-8 has together (before commit 3.20 they crashed there, or could not save a wallet), and end with exit code 0;
#   3. ombre-wallet-cli.exe opens the wallet that ombre-wallet-rpc.exe has made there.
import argparse, json, pathlib, re, shutil, subprocess, sys, tempfile, time, urllib.request

p = argparse.ArgumentParser()
p.add_argument("folder", help="the folder with the .exe files")
p.add_argument("--wine", metavar="PROGRAM", help="start them with this program, on Linux")
args = p.parse_args()
sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # on Windows a pipe has the code page of the system
FOLDER = pathlib.Path(args.folder).resolve()
PROGRAMS = sorted(FOLDER.glob("ombre*.exe"))
NAMES = ("ombred.exe", "ombre-wallet-cli.exe", "ombre-wallet-rpc.exe")
missing = [name for name in NAMES if not (FOLDER / name).is_file()]
if missing:
    sys.exit(f"{', '.join(missing)} not found in {FOLDER}")
RPC, WALLET = 47994, 47995
TMP = pathlib.Path(tempfile.mkdtemp(prefix="ombre-José-Жук-"))
NAME, PASSWORD = "Zoë-Ж", "é-Ж"  # of the wallet
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
results, running = [], []


def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))


def native(path):
    """A path as the programs take it."""
    return "Z:" + str(path).replace("/", "\\") if args.wine else str(path)


def command(name, options):
    return ([args.wine] if args.wine else []) + [str(FOLDER / name), *options]


def text(raw):
    return re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", raw.decode("utf-8", "replace"))


def run(name, options):
    """What a program prints, and its exit code."""
    r = subprocess.run(command(name, options), stdin=subprocess.DEVNULL, capture_output=True, timeout=300)
    return text(r.stdout + r.stderr).strip(), r.returncode


def start(name, options):
    with open(TMP / f"{name}.txt", "wb") as log:
        proc = subprocess.Popen(command(name, options), stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
    running.append(proc)
    return proc


def rpc(port, path, method=None, **params):
    body = {"jsonrpc": "2.0", "id": "0", "method": method, "params": params} if method else params
    order = urllib.request.Request(
        f"http://127.0.0.1:{port}/{path}", json.dumps(body).encode(), {"Content-Type": "application/json"}
    )
    with OPENER.open(order, timeout=300) as answer:
        said = json.loads(answer.read().decode("utf-8"))
    if "error" in said:
        raise RuntimeError(f"{method}: {said['error'].get('message')}")
    return said["result"] if method else said


def wait(proc, name, port, method):
    end = time.time() + 180
    while time.time() < end:
        if proc.poll() is not None:
            break
        try:
            return rpc(port, "json_rpc", method)
        except OSError:
            time.sleep(1)
    said = text((TMP / f"{name}.txt").read_bytes()).strip()[-600:]
    raise RuntimeError(f"{name} does not answer; exit code {proc.poll()}; it printed: {said!r}")


try:
    # 1. Versions. The blockchain tools have no --version, but print it above their --help
    for path in PROGRAMS:
        option = "--version" if path.name in NAMES else "--help"
        said, code = run(path.name, [option])
        check(f"{path.name} {option}", said.startswith("Ombre 'Phoenix' (v"), (said or f"code {code}").splitlines()[0])

    # 2. A private chain and a wallet in the folder
    (TMP / "wallets").mkdir()
    daemon = start(
        "ombred.exe",
        ["--regtest", "--offline", "--fixed-difficulty", "1", "--no-zmq", "--non-interactive"]
        + ["--data-dir", native(TMP / "daemon"), "--rpc-bind-port", str(RPC)],
    )
    height = wait(daemon, "ombred.exe", RPC, "get_info")["height"]
    kept = [f.name for f in (TMP / "daemon").rglob("data.mdb")]
    check(f"ombred.exe keeps its database in {TMP.name}", height == 1 and kept == ["data.mdb"], f"{height}, {kept}")
    wallet = start(
        "ombre-wallet-rpc.exe",
        ["--daemon-address", f"127.0.0.1:{RPC}", "--trusted-daemon", "--rpc-bind-port", str(WALLET)]
        + ["--disable-rpc-login", "--wallet-dir", native(TMP / "wallets"), "--log-file", native(TMP / "wallet.log")]
        + ["--shared-ringdb-dir", native(TMP / "ringdb")],
    )
    wait(wallet, "ombre-wallet-rpc.exe", WALLET, "get_version")
    rpc(WALLET, "json_rpc", "create_wallet", filename=NAME, password=PASSWORD, language="English")
    address = rpc(WALLET, "json_rpc", "get_address")["address"]
    rpc(RPC, "json_rpc", "generateblocks", amount_of_blocks=1, wallet_address=address)
    rpc(WALLET, "json_rpc", "refresh")
    balance = rpc(WALLET, "json_rpc", "get_balance")["balance"]
    rpc(WALLET, "json_rpc", "close_wallet")
    files = sorted(f.name for f in (TMP / "wallets").iterdir() if not f.name.endswith(".address.txt"))
    check(
        f"ombre-wallet-rpc.exe makes the wallet {NAME}, and gets a block's reward",
        files == [NAME, f"{NAME}.keys"] and balance > 0,
        f"{files}, {balance}",
    )
    rpc(WALLET, "json_rpc", "open_wallet", filename=NAME, password=PASSWORD)
    check("it opens that wallet again", rpc(WALLET, "json_rpc", "get_balance")["balance"] == balance)
    rpc(WALLET, "json_rpc", "stop_wallet")
    check("it ends with exit code 0", wallet.wait(120) == 0, wallet.returncode)
    rpc(RPC, "stop_daemon")
    check("ombred.exe ends with exit code 0", daemon.wait(120) == 0, daemon.returncode)

    # 3. The same wallet, named on a command line
    said, code = run(
        "ombre-wallet-cli.exe",
        ["--wallet-file", native(TMP / "wallets" / NAME), "--password", PASSWORD, "--offline"]
        + ["--log-file", native(TMP / "cli.log"), "--shared-ringdb-dir", native(TMP / "ringdb")]
        + ["--command", "address"],
    )
    ok = code == 0 and address in said
    check("ombre-wallet-cli.exe opens it, too", ok, f"code {code}" + ("" if ok else f": {said[-300:]}"))
except Exception as e:
    check("test run completed", False, f"{type(e).__name__}: {e}")
finally:
    for proc in running:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    shutil.rmtree(TMP, ignore_errors=True)

failed = results.count(False)
print(f"\n{failed} of {len(results)} checks FAILED" if failed else f"\nALL {len(results)} CHECKS PASSED")
sys.exit(1 if failed else 0)
