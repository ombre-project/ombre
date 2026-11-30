#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Builds Ombre's GENESIS_TX (src/cryptonote_config.h) from the phrase in genesis-phrase.txt.
# Standard library only; needs Python 3.15 or newer.
#
# Block 0 must pay exactly the height-0 reward, 10^18 // 50,000,000 = 20,000,000,000 atomic units (20 OMB),
# because version-1 blocks require an exact coinbase. It pays that amount to an output key nobody can spend:
# the key is a curve point derived from a hash of the published phrase, so no one knows its private key.
#
# Point derivation (try-and-increment, then cofactor clearing):
#   for i = 0, 1, 2, ...: h = SHA-256(phrase_bytes || "|" || label || "|" || byte(i))
#     y = h interpreted little-endian with the top bit cleared, sign = top bit of h[31]
#     if (y, sign) decodes to a curve point P, the key is 8*P (prime-order subgroup), unless that is the identity.
#   label "output" gives the output key, label "txkey" gives the transaction public key.
#
# Usage:  python3.15 utils/ombre/genesis.py [path/to/genesis-phrase.txt]
#         (or: uv run --python 3.15 utils/ombre/genesis.py [path/to/genesis-phrase.txt])
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import hashlib, os

P = 2**255 - 19
L = 2**252 + 27742317777372353535851937790883648493
D = (-121665 * pow(121666, P - 2, P)) % P
SQRT_M1 = pow(2, (P - 1) // 4, P)
IDENTITY = (0, 1, 1, 0)

MONEY_SUPPLY = 10**18
EMISSION_DIVISOR = 50_000_000
GENESIS_REWARD = MONEY_SUPPLY // EMISSION_DIVISOR      # 20,000,000,000
UNLOCK_WINDOW = 60                                       # CRYPTONOTE_MINED_MONEY_UNLOCK_WINDOW

def recover_x(y, sign):
    if y >= P:
        return None
    x2 = (y * y - 1) * pow(D * y * y + 1, P - 2, P) % P
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (P + 3) // 8, P)
    if (x * x - x2) % P:
        x = x * SQRT_M1 % P
    if (x * x - x2) % P:
        return None
    if (x & 1) != sign:
        x = P - x
    return x

def add(a, b):
    A = (a[1] - a[0]) * (b[1] - b[0]) % P
    B = (a[1] + a[0]) * (b[1] + b[0]) % P
    C = 2 * a[3] * b[3] * D % P
    Dd = 2 * a[2] * b[2] % P
    E, F, G, H = B - A, Dd - C, Dd + C, B + A
    return (E * F % P, G * H % P, F * G % P, E * H % P)

def mul(s, pt):
    q = IDENTITY
    while s:
        if s & 1:
            q = add(q, pt)
        pt = add(pt, pt)
        s >>= 1
    return q

def encode(pt):
    zinv = pow(pt[2], P - 2, P)
    x, y = pt[0] * zinv % P, pt[1] * zinv % P
    return (y | ((x & 1) << 255)).to_bytes(32, "little")

def is_identity(pt):
    return pt[0] % P == 0 and (pt[1] - pt[2]) % P == 0

def derive_point(phrase: bytes, label: bytes) -> bytes:
    for i in range(256):
        h = hashlib.sha256(phrase + b"|" + label + b"|" + bytes([i])).digest()
        n = int.from_bytes(h, "little")
        y, sign = n & ((1 << 255) - 1), n >> 255
        x = recover_x(y, sign)
        if x is None:
            continue
        q = mul(8, (x, y, 1, x * y % P))
        if is_identity(q):
            continue
        assert is_identity(mul(L, q)), "point is not in the prime-order subgroup"
        return encode(q)
    raise RuntimeError("no point found")

def varint(n: int) -> bytes:
    out = bytearray()
    while n >= 0x80:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n)
    return bytes(out)

def read_phrase(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read().rstrip(b"\r\n")

def genesis_tx(phrase: bytes) -> tuple[str, bytes, bytes]:
    out_key = derive_point(phrase, b"output")
    tx_key = derive_point(phrase, b"txkey")
    tx = (varint(1)                       # transaction version 1
          + varint(UNLOCK_WINDOW)         # unlock time = height 0 + 60
          + varint(1) + b"\xff" + varint(0)                            # one input: txin_gen, height 0
          + varint(1) + varint(GENESIS_REWARD) + b"\x02" + out_key     # one output: txout_to_key
          + varint(33) + b"\x01" + tx_key)                             # extra: tx public key
    return tx.hex(), out_key, tx_key

if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                               "genesis-phrase.txt")
    phrase = read_phrase(path)
    hex_tx, out_key, tx_key = genesis_tx(phrase)
    print("phrase        :", phrase.decode())
    print("reward        :", GENESIS_REWARD, f"atomic units = {GENESIS_REWARD // 10**9}.{GENESIS_REWARD % 10**9:09d} OMB")
    print("output key    :", out_key.hex())
    print("tx public key :", tx_key.hex())
    print("GENESIS_TX    :", hex_tx)
