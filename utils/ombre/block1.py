#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Builds Ombre's block 1, the claims block. Standard library only; needs Python 3.15 or newer.
#
# Block 1 pays the frozen claims manifest in its miner transaction. On a network whose BLOCK1_CLAIMS_TX_HASH
# (src/cryptonote_config.h) is set, consensus accepts block 1 only if its miner transaction has exactly that hash
# and the block holds no other transaction (prevalidate_miner_transaction in src/cryptonote_core/blockchain.cpp);
# its outputs are then its whole reward. Anyone can rebuild the transaction from the published manifest, and the
# launch secret if the network has one, with this script and compare the hash.
#
# Launch secret. The manifest is published before the launch, and block 1's header adds little to guess (a 32-bit
# nonce and a timestamp). A transaction that followed from the manifest alone would let anyone build block 1 and
# from it mine blocks 2 and later in private before the launch, dated after LAUNCH_TIMESTAMP: stored-up work that,
# published after the launch, outweighs the chain mined from the launch on and replaces it. So the transaction key
# can also take a 32-byte launch secret, which only the launcher holds until block 1 is out: BLOCK1_CLAIMS_TX_HASH
# commits to it, nobody can build block 1 without it, and nobody can mine on block 1 before it is published. The
# secret is published with block 1; from then on anyone can rebuild the transaction and compare. Mainnet's claims
# take one. Testnet's synthetic claims take none, so their hash follows from the manifest alone.
# The launch, in order:
#   1. `secret --out FILE` on an offline machine; the file stays private until step 4.
#   2. `hash --network mainnet --manifest M --secret FILE`: its BLOCK1_CLAIMS_TX_HASH goes into cryptonote_config.h,
#      published with the manifest.
#   3. Before the launch, on a daemon of that build started with --offline, holding only the genesis block:
#      `mine --network mainnet --manifest M --secret FILE --daemon HOST:PORT --out block1.hex`, without --submit.
#      Until the launch, block1.hex is as private as FILE: its block hash is all that mining on block 1 needs, so
#      `mine --out` writes it readable by its owner only.
#   4. At LAUNCH_TIMESTAMP, on a connected node: `submit --network mainnet --block block1.hex --daemon HOST:PORT`;
#      once the nodes show block 1 (height 2), publish FILE, so that anyone can run step 2's command and compare.
# `submit` and `mine --submit` refuse before the network's LAUNCH_TIMESTAMP, because whoever has block 1 can mine
# blocks 2 and later.
#
# Manifest: text, one claim per line, "<address> <amount>" and a line feed, where <address> is a standard (main)
# address of the network and <amount> is in atomic units (1 OMB = 10^9). Outputs follow the manifest order.
# Refused: any other line format, integrated addresses, subaddresses, bad checksums or keys, amounts of 0, a total
# above MONEY_SUPPLY - 20 OMB (the genesis reward), a block 1 above 520,000 bytes (the daemon's RPC refuses requests
# above 1 MiB, MAX_RPC_CONTENT_LENGTH, and submit_block carries the block as hex), and an address on more than one
# line: a wallet keeps a copy of the whole transaction for every output it owns (wallet2's transfer_details::m_tx),
# so claims to one address must be merged into one line.
#
# The transaction (a version-2 coinbase, as height 1 requires):
#   H_s(x)   = Keccak-256(x) read as a little-endian number, reduced mod l
#   r        = H_s("OmbreBlock1TxKey|" || SHA-256(manifest bytes) || secret);  R = r*G
#              where secret is the 32-byte launch secret, or nothing on a network without one
#   for claim i (counting from 0), paying address keys A (view) and B (spend):
#     D_i     = 8*r*A, encoded in 32 bytes                       (generate_key_derivation)
#     key_i   = H_s(D_i || varint(i))*G + B                      (derive_public_key)
#     tag_i   = first byte of Keccak-256("view_tag" || D_i || varint(i)), "view_tag" being 8 bytes, no NUL
#   prefix   = varint(2) varint(61)                               version 2; unlocks at height 1 + 60
#              varint(1) 0xff varint(1)                           one input: txin_gen at height 1
#              varint(n) { varint(amount_i) 0x03 key_i tag_i }   n outputs: txout_to_tagged_key
#              varint(33) 0x01 R                                  extra: the transaction public key
#   blob     = prefix 0x00                                        RCTTypeNull: a coinbase has no RingCT data
#   tx hash  = Keccak-256(Keccak-256(prefix) || Keccak-256(0x00) || 32 zero bytes)
# Block 1 = header (versions, timestamp, genesis hash, nonce) || blob || varint(0): no other transaction.
#
# Usage, from the source folder:
#   python3.15 utils/ombre/block1.py secret --out FILE
#   python3.15 utils/ombre/block1.py hash --network testnet --manifest FILE [--secret FILE]
#   python3.15 utils/ombre/block1.py mine --network testnet --manifest FILE [--secret FILE] --daemon 127.0.0.1:29744
#                                         [--timestamp UNIX_TIME] [--out FILE] [--submit]
#   python3.15 utils/ombre/block1.py submit --network testnet --block FILE --daemon 127.0.0.1:29744
#   python3.15 utils/ombre/block1.py synthetic-testnet [--out FILE]
#   (or the same with: uv run --python 3.15 utils/ombre/block1.py ...)
# "secret" writes a new launch secret: 64 hex digits and a line feed, readable by its owner only; it never
# overwrites a file. --secret reads one. "submit" sends a block 1 that "mine --out" wrote, once its transaction is
# the network's claims transaction and the launch time has come.
# "synthetic-testnet" writes the test manifest whose transaction hash is testnet's BLOCK1_CLAIMS_TX_HASH:
# 9,004 claims, 150,000,000 OMB: one claim to each of 4 test wallets whose private keys are public
# (synthetic_testnet_keys below), and 9,000 filler claims to addresses nobody can spend (synthetic_testnet_manifest).
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import argparse, hashlib, json, os, re, secrets, struct, threading, time, urllib.request

CONFIG_H = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src", "cryptonote_config.h")
NETWORKS = ("mainnet", "testnet", "stagenet")
MONEY_SUPPLY = 10**18
GENESIS_REWARD = MONEY_SUPPLY // 50_000_000               # 20 OMB, paid by block 0
COIN = 10**9
CLAIMS_HEIGHT = 1
UNLOCK_WINDOW = 60                                        # CRYPTONOTE_MINED_MONEY_UNLOCK_WINDOW
MAX_BLOCK_BYTES = 520_000                                 # fits submit_block under the RPC's 1 MiB limit
TX_KEY_DOMAIN = b"OmbreBlock1TxKey|"
SECRET_BYTES = 32                                         # the launch secret

# ---------------------------------------------------------------- Keccak-256 (CryptoNote's cn_fast_hash)
# The original Keccak padding (0x01); hashlib's sha3_256 pads differently (0x06).
_RC = (0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
       0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
       0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
       0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
       0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
       0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008)
_ROT = ((0, 36, 3, 41, 18), (1, 44, 10, 45, 2), (62, 6, 43, 15, 61), (28, 55, 25, 21, 56), (27, 20, 39, 8, 14))
_MASK = (1 << 64) - 1

def keccak256(data: bytes) -> bytes:
    rate = 136
    padded = bytearray(data) + b"\x01"
    padded += b"\x00" * (-len(padded) % rate)
    padded[-1] |= 0x80
    s = [0] * 25
    for off in range(0, len(padded), rate):
        for i, word in enumerate(struct.unpack_from("<17Q", padded, off)):
            s[i] ^= word
        for rc in _RC:
            c = [s[x] ^ s[x + 5] ^ s[x + 10] ^ s[x + 15] ^ s[x + 20] for x in range(5)]
            d = [c[(x - 1) % 5] ^ (((c[(x + 1) % 5] << 1) | (c[(x + 1) % 5] >> 63)) & _MASK) for x in range(5)]
            s = [s[i] ^ d[i % 5] for i in range(25)]
            b = [0] * 25
            for x in range(5):
                for y in range(5):
                    r, v = _ROT[x][y], s[x + 5 * y]
                    b[y + 5 * ((2 * x + 3 * y) % 5)] = ((v << r) | (v >> (64 - r))) & _MASK if r else v
            s = [b[i] ^ (~b[(i % 5 + 1) % 5 + 5 * (i // 5)] & b[(i % 5 + 2) % 5 + 5 * (i // 5)]) for i in range(25)]
            s[0] ^= rc
    return struct.pack("<4Q", *s[:4])

def varint(n: int) -> bytes:
    out = bytearray()
    while n >= 0x80:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n)
    return bytes(out)

def read_varint(data: bytes, i: int) -> tuple[int, int]:
    n = shift = 0
    while True:
        b = data[i]
        n |= (b & 0x7F) << shift
        i += 1
        if not b & 0x80:
            return n, i
        shift += 7

# ---------------------------------------------------------------- Ed25519 (extended coordinates, a = -1)
P = 2**255 - 19
L = 2**252 + 27742317777372353535851937790883648493
D = (-121665 * pow(121666, P - 2, P)) % P
D2 = 2 * D % P
SQRT_M1 = pow(2, (P - 1) // 4, P)
IDENTITY = (0, 1, 1, 0)

def pt_add(a, b):
    A = (a[1] - a[0]) * (b[1] - b[0]) % P
    B = (a[1] + a[0]) * (b[1] + b[0]) % P
    C = a[3] * D2 * b[3] % P
    Dd = 2 * a[2] * b[2] % P
    E, F, G, H = B - A, Dd - C, Dd + C, B + A
    return (E * F % P, G * H % P, F * G % P, E * H % P)

def pt_double(a):
    A, B = a[0] * a[0] % P, a[1] * a[1] % P
    C = 2 * a[2] * a[2] % P
    H = A + B
    E = H - (a[0] + a[1]) ** 2
    G = A - B
    F = C + G
    return (E * F % P, G * H % P, F * G % P, E * H % P)

def pt_mul(s: int, pt):
    q = IDENTITY
    for bit in bin(s)[2:]:
        q = pt_double(q)
        if bit == "1":
            q = pt_add(q, pt)
    return q

def pt_encode(pt) -> bytes:
    zinv = pow(pt[2], P - 2, P)
    x, y = pt[0] * zinv % P, pt[1] * zinv % P
    return (y | ((x & 1) << 255)).to_bytes(32, "little")

def pt_decode(b: bytes):
    """The point a 32-byte key encodes, or None if it encodes none (like Monero's check_key)."""
    n = int.from_bytes(b, "little")
    y, sign = n & ((1 << 255) - 1), n >> 255
    if y >= P:
        return None
    x2 = (y * y - 1) * pow(D * y * y + 1, P - 2, P) % P
    if x2 == 0:
        return None if sign else (0, y, 1, 0)
    x = pow(x2, (P + 3) // 8, P)
    if (x * x - x2) % P:
        x = x * SQRT_M1 % P
    if (x * x - x2) % P:
        return None
    if (x & 1) != sign:
        x = P - x
    return (x, y, 1, x * y % P)

G = pt_decode(bytes.fromhex("5866666666666666666666666666666666666666666666666666666666666666"))
_G_TABLE = []

def mul_g(s: int):
    """s*G with a 4-bit window table: 64 rows of j*16^i*G, built once (a few milliseconds)."""
    if not _G_TABLE:
        base = G
        for _ in range(64):
            row, cur = [IDENTITY], IDENTITY
            for _ in range(15):
                cur = pt_add(cur, base)
                row.append(cur)
            _G_TABLE.append(row)
            base = pt_add(cur, base)
    q = IDENTITY
    for i in range(64):
        nib = (s >> (4 * i)) & 0xF
        if nib:
            q = pt_add(q, _G_TABLE[i][nib])
    return q

def hash_to_scalar(data: bytes) -> int:
    return int.from_bytes(keccak256(data), "little") % L

def public_key(secret: int) -> bytes:
    return pt_encode(mul_g(secret))

# ---------------------------------------------------------------- Monero base58 addresses
B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
B58_SIZES = (0, 2, 3, 5, 6, 7, 9, 10, 11)                 # encoded length of a 0..8-byte block

def address(prefix: int, spend_pub: bytes, view_pub: bytes) -> str:
    data = varint(prefix) + spend_pub + view_pub
    data += keccak256(data)[:4]
    out = []
    for i in range(0, len(data), 8):
        block = data[i:i + 8]
        n, chars = int.from_bytes(block, "big"), []
        for _ in range(B58_SIZES[len(block)]):
            n, r = divmod(n, 58)
            chars.append(B58[r])
        out.append("".join(reversed(chars)))
    return "".join(out)

def b58decode(text: str) -> bytes:
    out = bytearray()
    for i in range(0, len(text), 11):
        chunk = text[i:i + 11]
        if len(chunk) not in B58_SIZES[1:]:
            raise ValueError("bad base58 length")
        size = B58_SIZES.index(len(chunk))
        n = 0
        for ch in chunk:
            idx = B58.find(ch)
            if idx < 0:
                raise ValueError(f"bad base58 character {ch!r}")
            n = n * 58 + idx
        if n >> (8 * size):
            raise ValueError("bad base58 block")
        out += n.to_bytes(size, "big")
    return bytes(out)

def network_config(network: str) -> dict:
    """Address prefixes and launch values of a network, read from src/cryptonote_config.h."""
    text = open(CONFIG_H).read()
    start = text.index("namespace config\n")
    blocks = {"mainnet": text[start:text.index("namespace testnet", start)],
              "testnet": text[text.index("namespace testnet", start):text.index("namespace stagenet", start)],
              "stagenet": text[text.index("namespace stagenet", start):text.index("namespace cryptonote", start)]}
    block = blocks[network]
    def value(name):
        return re.search(rf"\b{name} = ([^;]+);", block)[1].strip().strip('"')
    return {"standard": int(value("CRYPTONOTE_PUBLIC_ADDRESS_BASE58_PREFIX")),
            "integrated": int(value("CRYPTONOTE_PUBLIC_INTEGRATED_ADDRESS_BASE58_PREFIX")),
            "subaddress": int(value("CRYPTONOTE_PUBLIC_SUBADDRESS_BASE58_PREFIX")),
            "rpc_port": int(value("RPC_DEFAULT_PORT")),
            "launch": int(value("LAUNCH_TIMESTAMP")),
            "claims_tx_hash": value("BLOCK1_CLAIMS_TX_HASH") if "BLOCK1_CLAIMS_TX_HASH" in block else ""}

def decode_address(text: str, cfg: dict) -> tuple[bytes, bytes]:
    """(spend key, view key) of a standard address of the network; ValueError otherwise."""
    data = b58decode(text)
    prefix, i = read_varint(data, 0)
    if prefix == cfg["integrated"]:
        raise ValueError("integrated address (only standard addresses can receive claims)")
    if prefix == cfg["subaddress"]:
        raise ValueError("subaddress (only standard addresses can receive claims)")
    if prefix != cfg["standard"]:
        raise ValueError(f"address prefix {prefix} is not this network's ({cfg['standard']})")
    if len(data) != i + 68:
        raise ValueError("bad address length")
    if keccak256(data[:-4])[:4] != data[-4:]:
        raise ValueError("bad address checksum")
    spend, view = data[i:i + 32], data[i + 32:i + 64]
    if pt_decode(spend) is None or pt_decode(view) is None:
        raise ValueError("address key is not a curve point")
    return spend, view

# ---------------------------------------------------------------- manifest and transaction
LINE = re.compile(rb"([1-9A-HJ-NP-Za-km-z]+) ([1-9][0-9]*)")

def block_size(amounts: list[int]) -> int:
    """Bytes of a block 1 paying these amounts: header (versions, timestamp, genesis hash, nonce; any timestamp
    from 1978 to 3058 is a 5-byte varint), prefix, RingCT type, transaction count."""
    prefix = 5 + len(varint(len(amounts))) + sum(len(varint(a)) + 34 for a in amounts) + 1 + 33
    return 43 + prefix + 1 + 1

def parse_manifest(manifest: bytes, cfg: dict) -> list[tuple[bytes, bytes, int]]:
    """The claims as (spend key, view key, amount) in manifest order; ValueError naming the first broken rule."""
    if not manifest.endswith(b"\n"):
        raise ValueError("the manifest must end with a line feed")
    lines, total = [], 0
    for n, line in enumerate(manifest[:-1].split(b"\n"), 1):
        m = LINE.fullmatch(line)
        if not m:
            raise ValueError(f"line {n}: not '<address> <amount>' (amount in atomic units, more than 0)")
        total += int(m[2])
        if total > MONEY_SUPPLY - GENESIS_REWARD:
            raise ValueError(f"line {n}: the total exceeds MONEY_SUPPLY - 20 OMB")
        lines.append((m[1].decode(), int(m[2])))
    size = block_size([amount for _, amount in lines])
    if size > MAX_BLOCK_BYTES:
        raise ValueError(f"block 1 would be {size:,} bytes, above the {MAX_BLOCK_BYTES:,}-byte limit")
    claims, seen = [], {}
    for n, (text, amount) in enumerate(lines, 1):
        try:
            spend, view = decode_address(text, cfg)
        except ValueError as e:
            raise ValueError(f"line {n}: {e}") from None
        if (spend, view) in seen:
            raise ValueError(f"line {n}: the same address as line {seen[spend, view]}"
                             " (merge the claims to one address into one line)")
        seen[spend, view] = n
        claims.append((spend, view, amount))
    return claims

def read_secret(path: str) -> bytes:
    """The launch secret in a file that `secret` wrote: 64 hex digits, then any white space."""
    text = open(path).read().strip()
    if not re.fullmatch(r"[0-9a-fA-F]{64}", text):
        raise ValueError(f"{path} holds no launch secret: it must hold 64 hex digits (32 bytes), as `secret` writes")
    return bytes.fromhex(text)

def claims_transaction(manifest: bytes, network: str, secret: bytes = b"") -> dict:
    """The block-1 miner transaction for a manifest and a launch secret (32 bytes, or none): blob, prefix, hash,
    total and more."""
    if len(secret) not in (0, SECRET_BYTES):
        raise ValueError(f"a launch secret is {SECRET_BYTES} bytes, not {len(secret)}")
    claims = parse_manifest(manifest, network_config(network))
    r = hash_to_scalar(TX_KEY_DOMAIN + hashlib.sha256(manifest).digest() + secret)
    tx_pub = public_key(r)
    derivations = {}                                     # 8*r*A, once per view key
    outs = bytearray()
    for i, (spend, view, amount) in enumerate(claims):
        if view not in derivations:
            derivations[view] = pt_encode(pt_mul(r, pt_mul(8, pt_decode(view))))
        der = derivations[view]
        key = pt_encode(pt_add(mul_g(hash_to_scalar(der + varint(i))), pt_decode(spend)))
        tag = keccak256(b"view_tag" + der + varint(i))[:1]
        outs += varint(amount) + b"\x03" + key + tag
    extra = b"\x01" + tx_pub
    prefix = (varint(2) + varint(CLAIMS_HEIGHT + UNLOCK_WINDOW) + varint(1) + b"\xff" + varint(CLAIMS_HEIGHT)
              + varint(len(claims)) + bytes(outs) + varint(len(extra)) + extra)
    blob = prefix + b"\x00"
    size = block_size([a for _, _, a in claims])
    assert size == 43 + len(blob) + 1
    return {"blob": blob, "prefix": prefix, "hash": tx_hash_of(prefix), "total": sum(a for _, _, a in claims),
            "claims": len(claims), "tx_pub": tx_pub, "manifest_sha256": hashlib.sha256(manifest).hexdigest(),
            "block_size": size, "network": network, "secret": bool(secret)}

def tx_hash_of(prefix: bytes) -> bytes:
    """Hash of a version-2 transaction without RingCT data (RCTTypeNull), from its prefix."""
    return keccak256(keccak256(prefix) + keccak256(b"\x00") + bytes(32))

# ---------------------------------------------------------------- block 1
def block_header(major: int, minor: int, timestamp: int, prev_id: bytes, nonce: int) -> bytes:
    return varint(major) + varint(minor) + varint(timestamp) + prev_id + nonce.to_bytes(4, "little")

def block_blob(header: bytes, tx_blob: bytes) -> bytes:
    return header + tx_blob + varint(0)                  # no other transaction

def block1_tx_hash(blob: bytes) -> bytes:
    """Hash of the miner transaction of a block 1 that block_blob made: header, prefix, 0x00, varint(0)."""
    i = 0
    try:
        for _ in range(3):                               # major and minor version, timestamp
            _, i = read_varint(blob, i)
    except IndexError:
        raise ValueError("not a block 1 that `mine` wrote (it ends inside the block header)") from None
    i += 32 + 4                                          # previous block's hash, nonce
    if len(blob) < i + 2 or blob[-2:] != b"\x00\x00":
        raise ValueError("not a block 1 that `mine` wrote (no RingCT data, no other transaction)")
    return tx_hash_of(blob[i:-2])

def launch_refusal(network: str, now: int) -> str:
    """Why block 1 may not go out yet, before the network's LAUNCH_TIMESTAMP; "" from then on."""
    launch = network_config(network)["launch"]
    wait = launch - now
    if wait <= 0:
        return ""
    when = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(launch))
    return (f"not submitting: {network} launches at {when}, in {wait // 86400:,} d {wait % 86400 // 3600} h"
            f" {wait % 3600 // 60} min {wait % 60} s. Whoever has block 1 can mine blocks 2 and later, so it goes out"
            " at the launch")

def hashing_blob(header: bytes, tx_hash: bytes) -> bytes:
    return header + tx_hash + varint(1)                  # Merkle root of one transaction is its hash

def block_id(header: bytes, tx_hash: bytes) -> bytes:
    hb = hashing_blob(header, tx_hash)
    return keccak256(varint(len(hb)) + hb)

def rpc(daemon: str, method: str, params=None):
    body = json.dumps({"jsonrpc": "2.0", "id": "0", "method": method, "params": params or {}}).encode()
    req = urllib.request.Request(f"http://{daemon}/json_rpc", body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        out = json.load(r)
    if "error" in out:
        raise RuntimeError(f"{method}: {out['error']}")
    return out["result"]

def mine(daemon: str, tx: dict, template_address: str, timestamp: int, workers: int = 2) -> tuple[bytes, bytes]:
    """Block 1 carrying the claims transaction `tx` (from claims_transaction), on the daemon's genesis block, with a
    nonce found through the daemon's calc_pow. `template_address`, any address of the network, only lets the daemon
    make the block template whose header fields block 1 takes. Returns (block blob, block id)."""
    info = rpc(daemon, "get_info")
    if info.get("nettype") != tx["network"]:
        raise RuntimeError(f"the daemon runs {info.get('nettype')}, not {tx['network']}")
    if info["height"] != 1:
        raise RuntimeError("the daemon's chain must hold only the genesis block")
    t = rpc(daemon, "get_block_template", {"wallet_address": template_address, "reserve_size": 0})
    if t["height"] != CLAIMS_HEIGHT:
        raise RuntimeError(f"the template is for height {t['height']}, not 1")
    tb = bytes.fromhex(t["blocktemplate_blob"])
    major, i = read_varint(tb, 0)
    minor, i = read_varint(tb, i)
    _, i = read_varint(tb, i)
    prev_id = tb[i:i + 32]
    difficulty = int(t["wide_difficulty"], 16)
    found, errors, done = [], [], threading.Event()

    def worker(nonce):
        try:
            while not done.is_set():
                hb = hashing_blob(block_header(major, minor, timestamp, prev_id, nonce), tx["hash"])
                h = rpc(daemon, "calc_pow", {"major_version": major, "height": CLAIMS_HEIGHT,
                                              "block_blob": hb.hex(), "seed_hash": t["seed_hash"]})
                if int.from_bytes(bytes.fromhex(h), "little") * difficulty < 2**256:
                    found.append(nonce)
                    done.set()
                nonce += workers
        except Exception as e:
            errors.append(e)
            done.set()

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(workers)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    if not found:
        raise RuntimeError(f"nonce search failed: {errors[0] if errors else 'no nonce found'}")
    header = block_header(major, minor, timestamp, prev_id, found[0])
    return block_blob(header, tx["blob"]), block_id(header, tx["hash"])

# ---------------------------------------------------------------- testnet's synthetic manifest
# 9,004 claims, 150,000,000 OMB in all, a block 1 of about 369 KB:
#   - test wallet k (1-4) has one claim, of 6,000 * k OMB, on line 1 + 3,001 * (k - 1): lines 1, 3,002, 6,003, 9,004;
#   - every other line is a filler claim of 16,660 OMB. Filler j (1-9,000, in line order) pays spend key F + j*G and
#     view key F, where F = 8 * (the first curve point decoded from SHA-256("Ombre testnet claims filler|" || byte(i))
#     for i = 0, 1, ...). F has no known private key, so no one can spend or even see the filler outputs.
# The count stays below 10,000 on purpose: from 10,000 RingCT outputs on, wallets and daemons run tx_sanity_check,
# whose "median ring member must be among the newest 40% of outputs" rule fails for about half the spends while one
# huge block 1 dominates the chain (measured with 10,000 claims). Testnet should not depend on that before it is
# decided how the check treats block 1.
SYNTHETIC_CLAIMS = 9_004
SYNTHETIC_TEST_OMB = (6_000, 12_000, 18_000, 24_000)
SYNTHETIC_TEST_LINES = (1, 3_002, 6_003, 9_004)
SYNTHETIC_FILLER_OMB = 16_660

def synthetic_testnet_keys() -> list[dict]:
    """The 4 test wallets. Their private keys are public: testnet coins only."""
    prefix = network_config("testnet")["standard"]
    wallets = []
    for k in range(1, len(SYNTHETIC_TEST_OMB) + 1):
        spend = hash_to_scalar(f"Ombre testnet claims test wallet {k}".encode())
        view = hash_to_scalar(spend.to_bytes(32, "little"))      # the view key a deterministic wallet derives
        wallets.append({"spend_secret": spend.to_bytes(32, "little").hex(),
                        "view_secret": view.to_bytes(32, "little").hex(),
                        "address": address(prefix, public_key(spend), public_key(view)),
                        "total": SYNTHETIC_TEST_OMB[k - 1] * COIN, "line": SYNTHETIC_TEST_LINES[k - 1]})
    return wallets

def synthetic_filler_point():
    for i in range(256):
        pt = pt_decode(hashlib.sha256(b"Ombre testnet claims filler|" + bytes([i])).digest())
        if pt is not None and pt_encode(pt_mul(8, pt)) != pt_encode(IDENTITY):
            return pt_mul(8, pt)
    raise RuntimeError("no point found")

def synthetic_testnet_manifest() -> bytes:
    prefix = network_config("testnet")["standard"]
    tests = {w["line"]: w for w in synthetic_testnet_keys()}
    f = synthetic_filler_point()
    view, spend, lines = pt_encode(f), f, []
    for n in range(1, SYNTHETIC_CLAIMS + 1):
        if n in tests:
            lines.append(f"{tests[n]['address']} {tests[n]['total']}\n")
        else:
            spend = pt_add(spend, G)
            lines.append(f"{address(prefix, pt_encode(spend), view)} {SYNTHETIC_FILLER_OMB * COIN}\n")
    return "".join(lines).encode()

# ---------------------------------------------------------------- command line
def omb(atomic: int) -> str:
    return f"{atomic // COIN:,}.{atomic % COIN:09d} OMB"

def submit(daemon: str, blob: bytes) -> None:
    try:
        r = rpc(daemon, "submit_block", [blob.hex()])
    except (OSError, RuntimeError) as e:
        sys.exit(f"submit_block refused the block: {e}")
    print(f"submit_block          : {r.get('status')}")

def main():
    ap = argparse.ArgumentParser(description="Build Ombre's block 1, the claims block.")
    sub = ap.add_subparsers(dest="command", required=True)
    for name in ("hash", "mine"):
        p = sub.add_parser(name)
        p.add_argument("--network", choices=NETWORKS, required=True)
        p.add_argument("--manifest", required=True)
        p.add_argument("--secret", help="file with the network's launch secret, if it has one")
        if name == "mine":
            p.add_argument("--daemon", required=True, help="HOST:PORT of the daemon's RPC")
            p.add_argument("--timestamp", type=int, default=None, help="block timestamp (default: now)")
            p.add_argument("--out", default="block1.hex", help="file for the block blob in hex")
            p.add_argument("--submit", action="store_true", help="send the block to the daemon (submit_block)")
    p = sub.add_parser("secret")
    p.add_argument("--out", required=True, help="file for the new launch secret; it must not exist")
    p = sub.add_parser("submit")
    p.add_argument("--network", choices=NETWORKS, required=True)
    p.add_argument("--block", required=True, help="file with block 1 in hex, as `mine --out` writes it")
    p.add_argument("--daemon", required=True, help="HOST:PORT of the daemon's RPC")
    p = sub.add_parser("synthetic-testnet")
    p.add_argument("--out", default="testnet-claims.txt")
    args = ap.parse_args()

    if args.command == "synthetic-testnet":
        data = synthetic_testnet_manifest()
        with open(args.out, "wb") as f:
            f.write(data)
        print(f"wrote {args.out}: {data.count(b'\n'):,} claims, SHA-256 {hashlib.sha256(data).hexdigest()}")
        return
    if args.command == "secret":
        try:
            fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            sys.exit(f"not writing: {args.out} exists, and a launch secret is never overwritten")
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_bytes(SECRET_BYTES).hex() + "\n")
        print(f"wrote {args.out}: a new launch secret, readable by you only. Keep it offline and private until block 1"
              " is out, then publish it")
        return
    if args.command == "submit" or getattr(args, "submit", False):
        if why := launch_refusal(args.network, int(time.time())):
            sys.exit(why)
    configured = network_config(args.network)["claims_tx_hash"]
    if args.command == "submit":
        try:
            blob = bytes.fromhex(open(args.block).read().strip())
            tx_hash = block1_tx_hash(blob).hex()
        except (OSError, ValueError) as e:
            sys.exit(f"not submitting: {args.block}: {e}")
        if tx_hash != configured:
            sys.exit(f"not submitting: the block's miner transaction, {tx_hash}, is not {args.network}'s"
                     f" BLOCK1_CLAIMS_TX_HASH in cryptonote_config.h ({configured or 'empty'})")
        print(f"block 1 transaction   : {tx_hash}  (matches)")
        submit(args.daemon, blob)
        return
    manifest = open(args.manifest, "rb").read()
    try:
        secret = read_secret(args.secret) if args.secret else b""
    except (OSError, ValueError) as e:
        sys.exit(f"secret refused: {e}")
    try:
        tx = claims_transaction(manifest, args.network, secret)
    except ValueError as e:
        sys.exit(f"manifest refused: {e}")
    print(f"manifest SHA-256      : {tx['manifest_sha256']}")
    if secret:
        print(f"launch secret         : from {args.secret} (not shown)")
    print(f"claims                : {tx['claims']:,}")
    print(f"total P               : {omb(tx['total'])}")
    print(f"transaction           : {len(tx['blob']):,} bytes; block 1 at most {tx['block_size']:,} bytes"
          f" (limit {MAX_BLOCK_BYTES:,})")
    print(f"tx public key R       : {tx['tx_pub'].hex()}")
    print(f"BLOCK1_CLAIMS_TX_HASH : {tx['hash'].hex()}")
    match = ("" if not configured else "  (matches)" if configured == tx["hash"].hex()
             else "  (differs)" if secret else "  (differs; computed without a launch secret)")
    print(f"in cryptonote_config.h: {configured or '(empty: no claims block on this network)'}{match}")
    if args.command == "mine":
        if configured != tx["hash"].hex():
            sys.exit("not mining: this network's BLOCK1_CLAIMS_TX_HASH in cryptonote_config.h is not this transaction's"
                     " hash, so a daemon built from it would reject this block 1")
        timestamp = args.timestamp if args.timestamp is not None else int(time.time())
        try:
            blob, bid = mine(args.daemon, tx, manifest.split(b" ", 1)[0].decode(), timestamp)
        except (OSError, RuntimeError) as e:
            sys.exit(f"mining failed: {e}")
        fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.fchmod(fd, 0o600)                             # a file that was there keeps its old mode otherwise
        with os.fdopen(fd, "w") as f:
            f.write(blob.hex())
        print(f"block 1               : {bid.hex()} ({len(blob):,} bytes, written to {args.out})")
        if args.submit:
            submit(args.daemon, blob)

if __name__ == "__main__":
    main()
