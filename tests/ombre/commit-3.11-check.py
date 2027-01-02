#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = ["requests", "psutil", "monotonic", "pyzmq", "deepdiff"]
# ///
# Commit 3.11 check, version 4 (version 2 keeps what the functional tests printed on both of their streams when it
# stops them, where version 1 kept only standard output; versions 3 and 4 know the files that commits 3.18 and 3.30
# changed). Needs Python 3.15 or newer, and for the tests it runs, the packages above in the same environment (the
# functional tests import them).
# Commit 3.11 fits upstream's functional tests (tests/functional_tests: Python scripts that drive daemons and
# wallets over RPC, started by functional_tests_rpc.py) to Ombre. The 18 changed files are upstream's with:
#   - the launcher starting ombred and ombre-wallet-rpc;
#   - every address made of upstream's keys (and payment id) under Ombre's prefix of the same kind; three
#     deliberately broken addresses (upstream changed the last character of a valid one) broken the same way;
#   - the URI scheme ombre:;
#   - Monero's values replaced by Ombre's, computed here from both cryptonote_config.h files: the regtest genesis
#     block id and reward, the reward floor (Monero's tail emission; Ombre has none), the fee estimate and its
#     quantization mask;
#   - amounts sent kept in coins at Ombre's 9 decimals (Monero's atomic unit is 1000 times smaller);
#   - OpenAlias: no domain publishes an Ombre address (oa1:omb) yet, so the address book takes the address
#     itself, and validate_address checks that Monero's record (oa1:xmr) gives no address.
# The check rebuilds the 18 files from upstream's (read from git by their blob ids) with these rules and compares
# them with the files here. Two of them have later changes of upstream's as well, since commit 3.18. That version of
# upstream's is not in this repository, so the check knows these two by their own blob ids. Then it runs four of the
# tests with functional_tests_rpc.py, against build/release/bin, in a temporary folder: blockchain, uri,
# validate_address and address_book.
# Run from the source folder:
#   python3.15 tests/ombre/commit-3.11-check.py build/release/bin
# --build FOLDER is the test build folder that holds make_test_signature and cpu_power_test (build/tests).
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import argparse, hashlib, importlib.util, os, re, shutil, socket, subprocess, tempfile, time

p = argparse.ArgumentParser()
p.add_argument("bin", nargs="?", default="build/release/bin", help="release programs")
p.add_argument("--build", default="build/tests", help="test build folder (default build/tests)")
args = p.parse_args()
D = "tests/functional_tests/"
CONFIG = "src/cryptonote_config.h"
for path in (CONFIG, D + "functional_tests_rpc.py"):
    if not os.path.isfile(path):
        sys.exit(f"{path} not found: run this from the Ombre source folder")
# upstream's files, as git stores them: their blob ids (Monero v0.18.5.4)
UPSTREAM_BLOB = {
    "address_book.py": "a315a1cdcdf55c7f0288db1c2a2dc7a54396d45d",
    "blockchain.py": "328c225ffca378394bd90790319cd836161b526c",
    "cold_signing.py": "84315e6bf2fe050df0dff473496ce88b91e204d2",
    "functional_tests_rpc.py": "ec761e0e66e2240e25c3c5315ecd7f5a728f14ee",
    "get_output_distribution.py": "43c7b4a74de8905943a51047e8b53ec6bf50caaa",
    "integrated_address.py": "d4b7cd2ffaef7a9e7f96326ddb009124d56cb542",
    "mining.py": "f1e0978fb8ea90097e27b9bcbe20c75338ab99a3",
    "multisig.py": "7786b266c546c717db618dc4a28ca88019c4c758",
    "p2p.py": "91e32d6ec21351d11726b93bfba78b9949e22ef5",
    "proofs.py": "fe734d6973af9d610d08adc86fa8397d2ec3829f",
    "rpc_payment.py": "ab478436c31be2dcacd3270d99febc8db82064f5",
    "sign_message.py": "ea342aa7c48d82a94f18df27a98de6ef8ef52c81",
    "speed.py": "5b942bb06424b00a3db206855b0b2777b7a53235",
    "transfer.py": "5b0d4c2b61be10e272b731a03fe7d812f03e7a20",
    "txpool.py": "b7f55d04c7810080ac95a42a6608cec130cfba96",
    "uri.py": "1fefbb87dcd83e9f0aaa1ac6fddaf72e7c3514ad",
    "validate_address.py": "eb6ebbe91eaeb976831f9a3d22c1f1fee049d126",
    "wallet.py": "1cbe4ee68fb485702fbbe2eae92f7d8081a44885",
}
CONFIG_BLOB = "82891b9de052b8984a829e7dbd0baeb1ab117392"
# Ombre's files with upstream's later changes, by the same rules: its pull requests #11655 and #11675 (commit 3.18),
# and #11710 (commit 3.30)
LATER = {
    "proofs.py": "e8c59265b8f4ee03d021fd6582593a1b8b95b5d4",
    "sign_message.py": "05949d78849dbf310cc79758733b7ed92d207151",
    "transfer.py": "bdefde7c26b6e6aae209b936554f3ce083697674",
}
PACKAGES = {"requests": "requests", "psutil": "psutil", "monotonic": "monotonic", "zmq": "pyzmq",
            "deepdiff": "deepdiff"}                                    # module: the package that has it
HELPERS = ("make_test_signature", "cpu_power_test")
# functional_tests_rpc.py's fixed ports: wallets, then the 4 daemons' RPC, P2P, ZMQ RPC and ZMQ pub
PORTS = [*range(18090, 18096), *range(18180, 18184), *range(18280, 18284), *range(18380, 18384),
         *range(18480, 18484)]
RUN_TESTS = ("blockchain", "uri", "validate_address", "address_book")
TMP = tempfile.mkdtemp(prefix="ombre-3.11-")
results = []


def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail != "" else ""), flush=True)
    results.append(bool(ok))


def blob(blob_id, what):
    r = subprocess.run(["git", "cat-file", "blob", blob_id], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"upstream's {what} (blob {blob_id}) is not in this repository")
    return r.stdout


# --- CryptoNote encodings: Keccak-256 with the original padding, varints, Monero's block base58 ----------------
def keccak256(data):
    rc = [0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000, 0x000000000000808B,
          0x0000000080000001, 0x8000000080008081, 0x8000000000008009, 0x000000000000008A, 0x0000000000000088,
          0x0000000080008009, 0x000000008000000A, 0x000000008000808B, 0x800000000000008B, 0x8000000000008089,
          0x8000000000008003, 0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
          0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008]
    rot = [[0, 36, 3, 41, 18], [1, 44, 10, 45, 2], [62, 6, 43, 15, 61], [28, 55, 25, 21, 56], [27, 20, 39, 8, 14]]
    mask, rate = (1 << 64) - 1, 136
    pad = rate - len(data) % rate
    msg = bytes(data) + (b"\x81" if pad == 1 else b"\x01" + b"\x00" * (pad - 2) + b"\x80")
    s = [[0] * 5 for _ in range(5)]
    for off in range(0, len(msg), rate):
        for i in range(rate // 8):
            s[i % 5][i // 5] ^= int.from_bytes(msg[off + 8 * i:off + 8 * i + 8], "little")
        for r in range(24):
            c = [s[x][0] ^ s[x][1] ^ s[x][2] ^ s[x][3] ^ s[x][4] for x in range(5)]
            d = [c[(x - 1) % 5] ^ (((c[(x + 1) % 5] << 1) | (c[(x + 1) % 5] >> 63)) & mask) for x in range(5)]
            s = [[s[x][y] ^ d[x] for y in range(5)] for x in range(5)]
            b = [[0] * 5 for _ in range(5)]
            for x in range(5):
                for y in range(5):
                    v, n = s[x][y], rot[x][y]
                    b[y][(2 * x + 3 * y) % 5] = ((v << n) | (v >> (64 - n))) & mask if n else v
            s = [[b[x][y] ^ ((~b[(x + 1) % 5][y]) & b[(x + 2) % 5][y]) for y in range(5)] for x in range(5)]
            s[0][0] ^= rc[r]
    return b"".join(s[i % 5][i // 5].to_bytes(8, "little") for i in range(4))


def varint(n):
    out = bytearray()
    while n >= 0x80:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    return bytes(out + bytes([n]))


def read_varint(data, i):
    n = shift = 0
    while True:
        b = data[i]
        n |= (b & 0x7F) << shift
        i += 1
        shift += 7
        if b < 0x80:
            return n, i


B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
SIZES = [0, 2, 3, 5, 6, 7, 9, 10, 11]                 # encoded length of a block of 0..8 bytes


def b58encode(data):
    out = ""
    for off in range(0, len(data), 8):
        block = data[off:off + 8]
        n, chars = int.from_bytes(block, "big"), ""
        for _ in range(SIZES[len(block)]):
            n, rem = divmod(n, 58)
            chars = B58[rem] + chars
        out += chars
    return out


def b58decode(text):
    out = b""
    for off in range(0, len(text), 11):
        chunk = text[off:off + 11]
        n = 0
        for ch in chunk:
            n = n * 58 + B58.index(ch)
        size = SIZES.index(len(chunk))
        if n >= 1 << (8 * size):
            raise ValueError("block overflow")
        out += n.to_bytes(size, "big")
    return out


def address_split(text):
    """(prefix, keys and payment id) of an address with a correct checksum; ValueError otherwise."""
    raw = b58decode(text)
    body, check_bytes = raw[:-4], raw[-4:]
    if keccak256(body)[:4] != check_bytes:
        raise ValueError("bad checksum")
    prefix, i = read_varint(body, 0)
    return prefix, body[i:]


def address_join(prefix, keys):
    data = varint(prefix) + keys
    return b58encode(data + keccak256(data)[:4])


# --- the two cryptonote_config.h files -----------------------------------------------------------------------
def constant(text, name):
    """An integer constant defined once with a value: '#define NAME ((uint64_t)N)', '#define NAME (N)',
    '#define NAME N', or 'NAME = N;'. Monero's MONEY_SUPPLY, ((uint64_t)(-1)), is 2^64 - 1."""
    start = rf"(?:#define\s+{name}\s+|\b{name}\s*=\s*)"
    found = re.findall(start + r"(?:\(\(uint64_t\)(\(-1\)|\d+)\)|\((\d+)\)|(\d+)\b)", text)
    if len(found) != 1:
        raise ValueError(f"{name}: {len(found)} definitions found")
    value = next(v for v in found[0] if v)
    return 2**64 - 1 if value == "(-1)" else int(value)


def prefixes(text):
    """The address prefixes of mainnet, testnet and stagenet, in that order: (standard, integrated, subaddress)."""
    kinds = ("ADDRESS", "INTEGRATED_ADDRESS", "SUBADDRESS")
    found = [re.findall(rf"CRYPTONOTE_PUBLIC_{k}_BASE58_PREFIX = (\d+);", text) for k in kinds]
    if any(len(f) != 3 for f in found):
        raise ValueError("expected the prefixes of 3 networks")
    return [tuple(int(found[k][net]) for k in range(3)) for net in range(3)]


def genesis(text):
    """(block id, reward) of the mainnet genesis block: GENESIS_TX and GENESIS_NONCE, version 1, timestamp 0."""
    tx = bytes.fromhex(re.findall(r'std::string const GENESIS_TX = "([0-9a-f]+)";', text)[0])
    nonce = int(re.findall(r"uint32_t const GENESIS_NONCE = (\d+);", text)[0])
    hashing = (varint(1) + varint(0) + varint(0) + bytes(32) + nonce.to_bytes(4, "little") + keccak256(tx)
               + varint(1))
    block_id = keccak256(varint(len(hashing)) + hashing).hex()
    i = read_varint(tx, 0)[1]                               # version
    i = read_varint(tx, i)[1]                               # unlock time
    _, i = read_varint(tx, i)                               # 1 input
    assert tx[i] == 0xFF                                    # txin_gen
    i = read_varint(tx, i + 1)[1]                           # its height
    outputs, i = read_varint(tx, i)
    reward = 0
    for _ in range(outputs):
        amount, i = read_varint(tx, i)
        reward += amount
        assert tx[i] == 0x02                                # txout_to_key
        i += 33
    return block_id, reward


def round_money_up(amount, digits):
    """cryptonote::round_money_up: up to `digits` significant digits."""
    text = str(amount)
    if len(text) <= digits or set(text[digits:]) == {"0"}:
        return amount
    return (int(text[:digits]) + 1) * 10 ** (len(text) - digits)


def first_reward(text, ombre):
    """The base reward of a block on a new regtest chain, version 16 (Monero) or any version (Ombre)."""
    supply = constant(text, "MONEY_SUPPLY")
    if ombre:
        return supply // constant(text, "OMBRE_EMISSION_DIVISOR")
    target_minutes = constant(text, "DIFFICULTY_TARGET_V2") // 60
    return supply >> (constant(text, "EMISSION_SPEED_FACTOR_PER_MINUTE") - (target_minutes - 1))


def fee_estimate(text, ombre):
    """get_fee_estimate on a new regtest chain: Fl of the 2021 scaling, base reward * 3000 / 300000^2, rounded up."""
    zone = constant(text, "CRYPTONOTE_BLOCK_GRANTED_FULL_REWARD_ZONE_V5")
    fl = first_reward(text, ombre) * constant(text, "DYNAMIC_FEE_REFERENCE_TRANSACTION_WEIGHT") // (zone * zone)
    return round_money_up(fl, constant(text, "CRYPTONOTE_SCALING_2021_FEE_ROUNDING_PLACES"))


def quantization_mask(text):
    decimals = constant(text, "CRYPTONOTE_DISPLAY_DECIMAL_POINT")
    return 10 ** (decimals - constant(text, "PER_KB_FEE_QUANTIZATION_DECIMALS"))


# --- the rules that turn upstream's files into Ombre's -------------------------------------------------------
ADDRESS = re.compile(r"(?<![1-9A-HJ-NP-Za-km-z])([1-9A-HJ-NP-Za-km-z]{95}|[1-9A-HJ-NP-Za-km-z]{106})"
                     r"(?![1-9A-HJ-NP-Za-km-z])")
NUMBER = r"(?<![0-9A-Za-z_.'\"]){}(?![0-9A-Za-z_])"
GOOD = "42ey1afDFnn4886T7196doS9GPMzexD9gXpsZJDwVjeRVdFCSoHnv7KPbBeGpzJBzHRCAs9UxqeoyFQMYbqSWYTfJJQAWDm"
GOOD2 = "46r4nYSevkfBUMhuykdK3gQ98XDqDTYW1hNLaXNvjpsJaSbNtdXh1sKMsdVgqkaihChAzEy29zEDPMR3NHQvGoZCLGwTerK"
BROKEN = {GOOD[:-1] + "n": GOOD, GOOD[:-1] + "9": GOOD, GOOD2[:-1] + "r": GOOD2}   # upstream's changed last char
DONATE = "888tNkZrPN6JsEgekjMnABU4TBzc2Dt29EPAvkRxbANsAnjyPbb3iQ1YBRk1UXcdRsiKc9dhwMVgN5S9cQUiyoogDavup3H"
COINS = {   # amounts sent: Monero's atomic amount -> the same coins at 9 decimals, and how many in each file
    "cold_signing.py": {1000000000000: 5}, "get_output_distribution.py": {1000000000000: 1},
    "multisig.py": {1000000000000: 6}, "p2p.py": {1000000000000: 1}, "proofs.py": {123456789000: 2},
    "txpool.py": {1000000000000: 1}, "uri.py": {11000000000: 2, 1000000000000: 5, 239390140000000: 5},
    "transfer.py": {1000000000000: 17, 1100000000000: 5, 1200000000000: 6, 1100000000001: 1, 454545454545: 1,
                    200000000: 4},
}


def coins(amount):
    """Monero's amount in Ombre's atomic units: the last 3 of its 12 decimals go; a final 1 unit stays."""
    return amount // 1000 + (1 if amount % 1000 == 1 else 0)


class Rules:
    def __init__(self, config, config_upstream):
        net_old, net_new = prefixes(config_upstream), prefixes(config)
        self.prefix = {old: new for a, b in zip(net_old, net_new) for old, new in zip(a, b)}
        self.kind = {new: f"{('mainnet', 'testnet', 'stagenet')[n]} {k}" for n, b in enumerate(net_new)
                     for new, k in zip(b, ("standard", "integrated", "subaddress"))}
        self.old_genesis, self.old_reward = genesis(config_upstream)
        self.genesis, self.reward = genesis(config)
        self.old_tail = (constant(config_upstream, "FINAL_SUBSIDY_PER_MINUTE")
                         * constant(config_upstream, "DIFFICULTY_TARGET_V2") // 60)
        self.tail = constant(config, "FINAL_SUBSIDY_PER_MINUTE")
        self.floor = 19 * 10 ** constant(config, "CRYPTONOTE_DISPLAY_DECIMAL_POINT")     # 19 OMB
        supply, divisor = constant(config, "MONEY_SUPPLY"), constant(config, "OMBRE_EMISSION_DIVISOR")
        generated = self.reward
        for _ in range(100_000):                    # the reward after 100,000 regtest blocks
            generated += (supply - generated) // divisor
        self.reward_100k = (supply - generated) // divisor
        self.old_fee, self.fee = fee_estimate(config_upstream, False), fee_estimate(config, True)
        self.old_mask, self.mask = quantization_mask(config_upstream), quantization_mask(config)
        self.addresses = {}                         # Ombre's address -> its kind, for the report

    def address(self, old):
        if old in BROKEN:
            new = self.address(BROKEN[old])
            for ch in old[-1] + "123456789":
                if ch != new[-1]:
                    try:
                        address_split(new[:-1] + ch)
                    except ValueError:
                        self.addresses[new[:-1] + ch] = "broken"
                        return new[:-1] + ch
            raise ValueError(f"cannot break {new}")
        prefix, keys = address_split(old)
        new = address_join(self.prefix[prefix], keys)
        self.addresses[new] = self.kind[self.prefix[prefix]]
        return new

    def apply(self, name, text):
        """Ombre's version of upstream's file `name`; ValueError when upstream's file is not as expected."""
        text = ADDRESS.sub(lambda m: self.address(m[1]), text)
        donate = self.address(DONATE)

        def edit(pairs):
            nonlocal text
            for old, new, count in pairs:
                if text.count(old) != count:
                    raise ValueError(f"{name}: {text.count(old)} copies of {old[:60]!r}, expected {count}")
                text = text.replace(old, new)

        def numbers(table):
            nonlocal text
            for old, (new, count) in table.items():
                text, n = re.subn(NUMBER.format(old), str(new), text)
                if n != count:
                    raise ValueError(f"{name}: {n} copies of the number {old}, expected {count}")

        if name == "functional_tests_rpc.py":
            edit([('builddir + "/bin/monerod"', 'builddir + "/bin/ombred"', 1),
                  ('builddir + "/bin/monero-wallet-rpc"', 'builddir + "/bin/ombre-wallet-rpc"', 1)])
        if name == "uri.py":
            edit([("self.test_monero_uri()", "self.test_ombre_uri()", 1),
                  ("def test_monero_uri(self):", "def test_ombre_uri(self):", 1),
                  ("print('Testing monero: URI')", "print('Testing ombre: URI')", 1),
                  ("'notmonero:", "'notombre:", 1), ("'MONERO:", "'OMBRE:", 2),
                  ("            'monero',\n", "            'ombre',\n", 1), ("'monero:", "'ombre:", 37),
                  ("?tx_amount=0.011000000000'", "?tx_amount=0.011000000'", 1),
                  ("?tx_amount=1.000000000000&", "?tx_amount=1.000000000&", 2)])
        if name == "address_book.py":
            edit([("        # openalias\n        res = wallet.add_address_book('donate@getmonero.org', description = "
                   "'dev fund')\n",
                   "        # openalias: no domain publishes an Ombre address (oa1:omb) yet, so the address itself; "
                   "upstream resolved\n        # donate@getmonero.org to it\n"
                   f"        res = wallet.add_address_book('{donate}', description = 'dev fund')\n", 1)])
        if name == "validate_address.py":
            edit([("        addresses = [\n            ['donate@getmonero.org', '" + donate + "']\n        ]\n"
                   "        for address in addresses:\n            res = self.wallet.validate_address(address[0])\n"
                   "            assert not res.valid\n"
                   "            res = self.wallet.validate_address(address[0], allow_openalias = True)\n"
                   "            assert res.valid\n            assert not res.integrated\n"
                   "            assert res.subaddress\n            assert res.nettype == 'mainnet'\n"
                   "            assert res.openalias_address == address[1]\n",
                   "        # Ombre's wallet reads oa1:omb records, and no domain publishes one yet: Monero's "
                   "donate@getmonero.org\n        # record (oa1:xmr) must not give an address\n"
                   "        for address in ['donate@getmonero.org']:\n"
                   "            res = self.wallet.validate_address(address)\n            assert not res.valid\n"
                   "            res = self.wallet.validate_address(address, allow_openalias = True)\n"
                   "            assert not res.valid\n", 1)])
        if name == "blockchain.py":
            edit([(f"            assert block_header.reward >= {self.old_tail} # tail emission\n",
                   f"            assert block_header.reward >= {self.floor} # no tail emission: Ombre's 20 OMB falls "
                   "slowly\n", 1),
                  (f"        assert res_getblocktemplate.expected_reward >= {self.old_tail}\n",
                   f"        assert res_getblocktemplate.expected_reward >= {self.floor}\n", 1),
                  (f"        extrapolated = {self.old_reward} + {self.old_reward} * 2 * (sum_blocks - 1)\n"
                   "        assert res.emission_amount < extrapolated and res.emission_amount > extrapolated - 1e12\n",
                   "        # every Ombre block pays about what the genesis block paid, where Monero's later blocks "
                   "paid twice that\n"
                   f"        extrapolated = {self.reward} + {self.reward} * (sum_blocks - 1)\n"
                   "        assert res.emission_amount < extrapolated and res.emission_amount > extrapolated - 1e9\n",
                   1),
                  (f"assert res.fee == {self.old_fee}", f"assert res.fee == {self.fee}", 2),
                  (f"assert res.fee <= {self.old_fee}", f"assert res.fee <= {self.fee}", 2),
                  (f"assert res.quantization_mask == {self.old_mask}", f"assert res.quantization_mask == {self.mask}",
                   2)])
            numbers({self.old_reward: (self.reward, 5)})
        if name == "mining.py":
            edit([(f"assert res_status.block_reward >= {self.old_tail}", f"assert res_status.block_reward >= "
                   f"{self.floor}", 2),
                  (f"assert balance >= prev_balance + (new_height - initial_height) * {self.old_tail}",
                   f"assert balance >= prev_balance + (new_height - initial_height) * {self.floor}", 1)])
        if name == "rpc_payment.py":
            edit([(self.old_genesis, self.genesis, 2)])
        numbers({old: (coins(old), count) for old, count in COINS.get(name, {}).items()})
        return text


def changed_lines(old, new):
    import difflib
    return sum(1 for line in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0)
               if line.startswith("+") and not line.startswith("+++"))


def port_taken(port):
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("0.0.0.0", port))
        except OSError:
            return True
    return False


try:
    config, config_upstream = open(CONFIG).read(), blob(CONFIG_BLOB, CONFIG)
    rules = Rules(config, config_upstream)
    upstream = {name: blob(b, D + name) for name, b in UPSTREAM_BLOB.items()}

    # 1. What the tests need
    missing = [pkg for mod, pkg in PACKAGES.items() if importlib.util.find_spec(mod) is None]
    helpers = [os.path.join(args.build, "tests/functional_tests", h) for h in HELPERS]
    programs = [os.path.join(args.bin, p) for p in ("ombred", "ombre-wallet-rpc")]
    absent = [p for p in helpers + programs if not os.path.isfile(p)]
    check("the functional tests' Python packages (requests, psutil, monotonic, pyzmq, deepdiff), and the programs "
          "they start (ombred, ombre-wallet-rpc, make_test_signature, cpu_power_test) are there",
          not missing and not absent, "; ".join(filter(None, [
              f"{sys.executable} lacks {', '.join(missing)}" if missing else "",
              f"not found: {', '.join(absent)}" if absent else ""])) or sys.executable)

    # 2. Monero's values in upstream's tests, and Ombre's, computed from the two cryptonote_config.h files
    old_tests = upstream["blockchain.py"] + upstream["mining.py"] + upstream["rpc_payment.py"]
    found = [str(v) in old_tests for v in (rules.old_genesis, rules.old_reward, rules.old_tail, rules.old_fee,
                                           rules.old_mask)]
    check("source: upstream's tests hold Monero's genesis block id and reward, tail emission per block, fee "
          "estimate and quantization mask, computed from its cryptonote_config.h; Ombre's, computed from Ombre's: "
          "no tail emission, and a reward that stays over 19 OMB for 100,000 blocks",
          all(found) and rules.tail == 0 and rules.reward_100k >= rules.floor,
          f"block id {rules.old_genesis[:8]}... -> {rules.genesis[:8]}...; reward {rules.old_reward:,} -> "
          f"{rules.reward:,}; tail emission {rules.old_tail:,} -> {rules.tail} (floor {rules.floor:,}; reward after "
          f"100,000 blocks {rules.reward_100k:,}); fee estimate {rules.old_fee:,} -> {rules.fee}; quantization mask "
          f"{rules.old_mask:,} -> {rules.mask}")

    # 3. and 4. The 18 files: Ombre's addresses, and nothing else changed
    differ, lines = [], 0
    for name, old in upstream.items():
        want, have = rules.apply(name, old), open(D + name).read()
        data = have.encode()
        own = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()      # as git counts it
        if own != LATER[name] if name in LATER else have != want:
            differ.append(name)
        lines += changed_lines(old, have)
    kinds = {}
    for kind in rules.addresses.values():
        kinds[kind] = kinds.get(kind, 0) + 1
    monero_left = []
    for name in upstream:
        for m in ADDRESS.finditer(open(D + name).read()):
            try:
                if address_split(m[1])[0] in rules.prefix:
                    monero_left.append(f"{name}: {m[1][:12]}...")
            except ValueError:
                pass
    check("source: every address in the functional tests is upstream's keys (and payment id) under Ombre's prefix "
          "of the same kind; three deliberately broken ones are broken the same way; none has a Monero prefix",
          not monero_left and kinds.get("broken") == 3,
          "; ".join(monero_left[:3]) if monero_left else
          ", ".join(f"{n} {k}" for k, n in sorted(kinds.items(), key=lambda kv: -kv[1])) + " (distinct addresses)")
    check(f"source: the {len(upstream)} files are upstream's with exactly these changes: Ombre's addresses and "
          "values, the programs ombred and ombre-wallet-rpc, the URI scheme ombre:, amounts in coins at 9 "
          "decimals, the two OpenAlias checks, and upstream's later changes to "
          f"{' and '.join(LATER)}; nothing else changed", not differ,
          f"differ from the rules: {', '.join(differ)}" if differ else
          f"{lines} lines changed in {len(upstream)} files")

    # 5. Four of the tests, against build/release/bin
    if not missing and not absent:
        taken = [p for p in PORTS if port_taken(p)]
        running = subprocess.run(["pgrep", "-a", "ombred|ombre-wallet"], capture_output=True, text=True).stdout
        running = [line for line in running.split("\n") if line]
        if taken or running:
            check(f"functional tests {', '.join(RUN_TESTS)} pass", False,
                  f"ports in use: {', '.join(map(str, taken))}" if taken else f"already running: {running[0]}")
        else:
            work = os.path.join(TMP, "build")
            os.makedirs(os.path.join(work, "tests/functional_tests"))
            os.makedirs(os.path.join(work, "functional-tests-directory"))
            os.symlink(os.path.abspath(args.bin), os.path.join(work, "bin"))
            for h in helpers:
                os.symlink(os.path.abspath(h), os.path.join(work, "tests/functional_tests", os.path.basename(h)))
            os.makedirs(os.path.join(TMP, "home"))
            env = dict(os.environ, HOME=os.path.join(TMP, "home"), PYTHONUNBUFFERED="1",
                       PYTHONDONTWRITEBYTECODE="1")
            start = time.monotonic()
            try:
                r = subprocess.run([sys.executable, D + "functional_tests_rpc.py", sys.executable,
                                    os.path.abspath(D), work, *RUN_TESTS], capture_output=True, text=True,
                                   errors="replace", timeout=900, env=env)
                out, rc = r.stdout + r.stderr, r.returncode
            except subprocess.TimeoutExpired as e:
                # what they printed on both of their streams; bytes here, whatever text=True asked for
                out = "".join(part.decode(errors="replace") if isinstance(part, bytes) else part
                              for part in (e.stdout, e.stderr) if part)
                rc = None
                subprocess.run(["pkill", "-f", work])       # the servers the launcher started
            with open(os.path.join(TMP, "run.log"), "w") as log:
                log.write(out)
            passed = re.findall(r"^\[TEST PASSED\] (\w+)$", out, re.M)
            failed = re.findall(r"^\[TEST FAILED\] (\w+)$", out, re.M)
            check(f"functional tests {', '.join(RUN_TESTS)} pass: the fee estimate, the emission and the genesis "
                  "output (blockchain), the ombre: scheme (uri), Ombre's addresses and OpenAlias (validate_address, "
                  "address_book)", rc == 0 and sorted(passed) == sorted(RUN_TESTS),
                  f"{len(passed)} passed in {time.monotonic() - start:.1f} s" +
                  (f"; failed: {', '.join(failed)}" if failed else "") +
                  ("; stopped after 900 s" if rc is None else ""))
except Exception as e:
    check("check completed", False, f"{type(e).__name__}: {e}")

passed = sum(results)
if passed != len(results):
    print(f"\n{len(results) - passed} of {len(results)} checks FAILED. Logs kept in {TMP}")
    sys.exit(1)
shutil.rmtree(TMP)
print(f"\nALL {passed} CHECKS PASSED")
