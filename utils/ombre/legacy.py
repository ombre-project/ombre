#!/usr/bin/env python3.15
# /// script
# requires-python = ">=3.15"
# dependencies = []
# ///
# Legacy Ombre (1.x) seeds and addresses, for the claims of block 1. Standard library only; needs Python 3.15 or
# newer. It uses block1.py, next to it, for Keccak, the curve and Ombre's address prefixes.
#
# Block 1 pays each claim to legacy Ombre's own keys, so a legacy wallet owns its claim in Ombre:
#   - a 25-word seed restores as it is in Ombre's wallet: --restore-deterministic-wallet. For the 24 and 26 words
#     legacy Ombre's wallet also took, this script prints the 25 to type;
#   - a 14-word seed (legacy Ombre's own kind, for a kurz or a long address), or its first 12 words, has no
#     counterpart in Ombre's wallet: this script gives its two private keys, for --generate-from-keys.
# A kurz address holds one key, which is both its spend key and its view key; Ombre's address for it repeats that
# key in both places. A long address keeps its two keys.
# Legacy Ombre's wallet files do not open in Ombre's wallet, which refuses them and leaves them unchanged: restore
# the wallet from its seed. If only the wallet file is left, legacy Ombre's wallet shows its seed: open the file in
# it and type "seed".
#
# Usage, from the source folder:
#   python3.15 utils/ombre/legacy.py seed [--kind kurz|long] [--network NETWORK] [--json]
#   python3.15 utils/ombre/legacy.py address [--network NETWORK] [--json] LEGACY_ADDRESS...
#   (or the same with: uv run --python 3.15 utils/ombre/legacy.py ...)
# "seed" reads the words from standard input (typed, without echo, when it is a terminal), and prints the legacy
# address they belong to, to compare with legacy Ombre's wallet, the Ombre address that receives the claim, and how
# to restore the wallet in Ombre. Run it offline, on your own computer, and keep its output private: for a 14-word
# seed it prints the private keys. --kind is needed only for 12 words, which do not say which kind of address the
# wallet had. "address" prints the Ombre address that receives the claim of each legacy address, for the claims
# manifest; it refuses integrated addresses and subaddresses (the claim goes to the main address). NETWORK is
# mainnet (the default), testnet or stagenet, for both the legacy and the Ombre address.
#
# Legacy Ombre's rules, from its source (github.com/ombre-project/ombre-legacy, version 1.5.0), as this script
# follows them:
#   - words: the same 12 word lists as Ombre's src/mnemonics, read from there. A word matches on its first
#     "unique prefix length" letters; the language is the one with the most whole words in the seed.
#   - 25 words: 24 words give 32 bytes, 3 words per 4 bytes (little-endian): with n = 1626 words and word indices
#     w1, w2, w3: value = w1 + n*((n - w1 + w2) % n) + n*n*((n - w2 + w3) % n). The 25th word repeats word
#     number crc32(the 24 words' prefixes, joined) % 24. 24 words: the same without the 25th word. 26 words (from
#     Sumokoin's time): the 26th word is ignored. Keys: spend = s mod l, where s is the 32 bytes read as a
#     little-endian number; view = H_s(spend, 32 bytes). Ombre's wallet derives the view key from s itself, which is
#     the same whenever s < l, as in every seed a wallet made.
#   - 14 words: 12 words give 16 bytes the same way; words 13 and 14 give 20 bits, value = w1 + n*((n - w1 + w2) % n)
#     masked to 20 bits: the low 8 bits are the address kind (1 kurz, 2 long), the high 12 bits a CRC-12 (poly
#     0x987, initial value 0, not reflected) of the 16 bytes and the kind byte. 12 words: the same without words 13
#     and 14; legacy Ombre's wallet asked for the kind. Keys: H_s(variant || 16 bytes), variant a 4-byte
#     little-endian number: kurz, both keys H_s(0 || ...); long, view H_s(1 || ...) and spend H_s(2 || ...).
#   - addresses: varint(prefix) || spend key [|| view key] || first 4 bytes of Keccak-256 of the rest, in Monero's
#     base58; a kurz address leaves out the view key.
#   H_s(x) = Keccak-256(x) read as a little-endian number, reduced mod l.
import sys
if sys.version_info < (3, 15):
    sys.exit(f"This script needs Python 3.15 or newer; this is Python {sys.version.split()[0]}.")
import argparse, getpass, json, os, re, unicodedata, zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import block1                                           # noqa: E402  (block1.py, next to this script)

MNEMONICS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src", "mnemonics")
LANGUAGES = ("german", "english", "spanish", "french", "italian", "dutch", "portuguese", "russian", "japanese",
             "chinese_simplified", "esperanto", "lojban")  # legacy Ombre's 12, in its order
# legacy Ombre's address prefixes (its src/cryptonote_config.h): network -> kind -> prefix
LEGACY_PREFIX = {
    "mainnet": {"long": 0xe1f54, "long (Sumokoin's time)": 0xd7bd299, "kurz": 0x6bb9299,
                "integrated": 0xe9f54, "integrated (Sumokoin's time)": 0xb285bd299,
                "subaddress": 0x1b19a, "kurz subaddress": 0x3c9299},
    "testnet": {"long": 0x211f, "long (Sumokoin's time)": 0x37751a, "kurz": 0x7420,
                "integrated": 0x629f, "integrated (Sumokoin's time)": 0x34f51a,
                "subaddress": 0x59a0, "kurz subaddress": 0x3fa0},
    "stagenet": {"long": 0xd1c2192, "long (Sumokoin's time)": 0x37751a, "kurz": 0x1fc2192,
                 "integrated": 0x1fbbe192, "integrated (Sumokoin's time)": 0x34f51a,
                 "subaddress": 0xe3c2192, "kurz subaddress": 0xdc2192},
}
KIND_BYTE = {1: "kurz", 2: "long"}
KINDS = ("kurz", "long")
CRC12_POLY = 0x987

# ---------------------------------------------------------------- words
def word_lists() -> dict[str, tuple[list[str], int]]:
    """Language -> (its 1626 words, its unique prefix length), read from src/mnemonics."""
    out = {}
    for name in LANGUAGES:
        text = open(os.path.join(MNEMONICS, name + ".h"), encoding="utf-8").read()
        prefix = int(re.search(r"Base\(\"[^\"]*\", \"[^\"]*\", \{\}, (\d+)\)", text)[1])
        body = text[text.index("words[NWORDS] ="):]
        words = re.findall(r"\"([^\"]*)\"", body[:body.index("};")])
        if len(words) != 1626:
            raise RuntimeError(f"{name}.h: {len(words)} words, not 1626")
        out[name] = (words, prefix)
    return out

def find_language(seed: list[str], lists: dict) -> list[str]:
    """The languages with the most whole words of the seed, best first (legacy Ombre's find_seed_language)."""
    scores = {name: sum(word in set(words) for word in seed) for name, (words, _) in lists.items()}
    best = max(scores.values())
    return [name for name in LANGUAGES if scores[name] == best] if best else []

def indices(seed: list[str], words: list[str], prefix: int) -> list[int] | None:
    """Each word's index, matched on its first `prefix` letters (legacy Ombre's match_words)."""
    trimmed = {w[:prefix]: i for i, w in enumerate(words)}
    out = []
    for word in seed:
        if word[:prefix] not in trimmed:
            return None
        out.append(trimmed[word[:prefix]])
    return out

def triples(idx: list[int], n: int) -> bytes | None:
    """3 word indices -> 4 little-endian bytes, as long as the words are a valid triple."""
    out = bytearray()
    for i in range(0, len(idx), 3):
        w1, w2, w3 = idx[i:i + 3]
        value = w1 + n * ((n - w1 + w2) % n) + n * n * ((n - w2 + w3) % n)
        if value % n != w1 or value >= 1 << 32:
            return None
        out += value.to_bytes(4, "little")
    return bytes(out)

def crc12(data: bytes) -> int:
    crc = 0
    for byte in data:
        idx = ((crc >> 4) ^ byte) & 0xff
        t = idx << 4                                     # the table entry for idx: CRC-12 of one byte, MSB first
        for _ in range(8):
            t = ((t << 1) ^ CRC12_POLY) if t & 0x800 else (t << 1)
            t &= 0xfff
        crc = (t ^ (crc << 8)) & 0xfff
    return crc

def checksum_index(idx24: list[int], words: list[str], prefix: int) -> int:
    """Which of the 24 words the 25th repeats. The prefixes come from the word list: for any word that matched,
    they are the prefixes of the words as typed, which legacy Ombre joined."""
    joined = "".join(words[i][:prefix] for i in idx24)
    return zlib.crc32(joined.encode("utf-8")) % 24

def decode_seed(text: str, kind: str | None = None) -> dict:
    """Legacy Ombre's seed -> its bytes, its kind and its words as in the word list; ValueError with the reason
    otherwise. `kind` (kurz or long) is needed for 12 words, and must agree with the seed for the others."""
    given = unicodedata.normalize("NFC", text).split()   # the word lists are in NFC; some systems copy text in NFD
    seed = given[:25] if len(given) == 26 else given     # the 26th word: legacy Ombre ignored it
    if len(seed) not in (12, 14, 24, 25):
        raise ValueError(f"{len(given)} words: a legacy Ombre seed has 14 or 25 words (its wallet also took 12, "
                         "24 or 26)")
    if len(seed) == 12 and kind is None:
        raise ValueError("12 words do not say which kind of address the wallet had: add --kind kurz if legacy "
                         "Ombre's address starts with Shad3, or --kind long if it starts with cash or Shade")
    if len(seed) >= 24 and kind == "kurz":
        raise ValueError(f"--kind kurz, but a {len(given)}-word seed is always of a long address")
    lists = word_lists()
    languages = find_language(seed, lists)
    if not languages:
        raise ValueError("no word is a whole word of any of the 12 word lists")
    reasons = []
    for language in languages:
        words, prefix = lists[language]
        n = len(words)
        idx = indices(seed, words, prefix)
        if idx is None:
            reasons.append(f"{language}: a word is not in its list")
            continue
        out = {"words": len(given), "language": language}
        if len(seed) >= 24:
            check = checksum_index(idx[:24], words, prefix)
            if len(seed) == 25 and idx[24] != idx[check]:
                reasons.append(f"{language}: the checksum word (the 25th) is wrong")
                continue
            data = triples(idx[:24], n)
            if data is None:
                reasons.append(f"{language}: words that no seed has")
                continue
            return out | {"secret": data, "kind": "long",
                          "seed25": " ".join(words[i] for i in idx[:24] + [idx[check]])}
        data = triples(idx[:12], n)
        if data is None:
            reasons.append(f"{language}: words that no seed has")
            continue
        if len(seed) == 12:
            return out | {"secret": data, "kind": kind}
        w1, w2 = idx[12], idx[13]
        value = (w1 + n * ((n - w1 + w2) % n)) & 0xfffff
        kind_byte, crc = value & 0xff, value >> 8
        if crc12(data + bytes([kind_byte])) != crc:
            reasons.append(f"{language}: the checksum words (the 13th and 14th) are wrong")
            continue
        if kind_byte not in KIND_BYTE:
            reasons.append(f"{language}: address kind {kind_byte} is neither kurz (1) nor long (2)")
            continue
        if kind is not None and kind != KIND_BYTE[kind_byte]:
            raise ValueError(f"--kind {kind}, but these 14 words are of a {KIND_BYTE[kind_byte]} address")
        return out | {"secret": data, "kind": KIND_BYTE[kind_byte]}
    raise ValueError("; ".join(reasons))

# ---------------------------------------------------------------- keys and addresses
def b58encode(data: bytes) -> str:
    out = []
    for i in range(0, len(data), 8):
        block = data[i:i + 8]
        n, chars = int.from_bytes(block, "big"), []
        for _ in range(block1.B58_SIZES[len(block)]):
            n, r = divmod(n, 58)
            chars.append(block1.B58[r])
        out.append("".join(reversed(chars)))
    return "".join(out)

def legacy_address(prefix: int, spend: bytes, view: bytes | None) -> str:
    data = block1.varint(prefix) + spend + (view or b"")
    return b58encode(data + block1.keccak256(data)[:4])

def keys_of(seed: dict) -> tuple[int, int]:
    """(spend, view) private keys of a decoded seed, as legacy Ombre derives them."""
    secret = seed["secret"]
    if len(secret) == 32:
        spend = int.from_bytes(secret, "little") % block1.L
        return spend, block1.hash_to_scalar(spend.to_bytes(32, "little"))
    if seed["kind"] == "kurz":
        key = block1.hash_to_scalar((0).to_bytes(4, "little") + secret)
        return key, key
    return (block1.hash_to_scalar((2).to_bytes(4, "little") + secret),
            block1.hash_to_scalar((1).to_bytes(4, "little") + secret))

def describe_seed(text: str, network: str, kind: str | None = None) -> dict:
    seed = decode_seed(text, kind)
    spend, view = keys_of(seed)
    spend_pub, view_pub = block1.public_key(spend), block1.public_key(view)
    prefixes = LEGACY_PREFIX[network]
    if seed["kind"] == "kurz":
        legacy = {"kurz": legacy_address(prefixes["kurz"], spend_pub, None)}
    else:
        legacy = {"long": legacy_address(prefixes["long"], spend_pub, view_pub),
                  "long (Sumokoin's time)": legacy_address(prefixes["long (Sumokoin's time)"], spend_pub, view_pub)}
    notes = {12: "12 words: the address kind comes from --kind",
             24: "24 words: no checksum word; the 25th is added in seed25",
             26: "26 words: the 26th, a second checksum from Sumokoin's time, is ignored, as legacy Ombre did"}
    out = {"words": seed["words"], "language": seed["language"], "kind": seed["kind"],
           "legacy_address": legacy,
           "ombre_address": block1.address(block1.network_config(network)["standard"], spend_pub, view_pub),
           "spend_key": spend.to_bytes(32, "little").hex(), "view_key": view.to_bytes(32, "little").hex()}
    if seed["words"] in notes:
        out["note"] = notes[seed["words"]]
    # Ombre's wallet reads a 25-word seed s as spend = s mod l and view = H_s(s): the same keys when s < l
    if "seed25" in seed and int.from_bytes(seed["secret"], "little") < block1.L:
        out["restore"] = "seed"
        out["seed25"] = seed["seed25"]
    else:
        out["restore"] = "keys"
    return out

def convert_address(text: str, network: str) -> dict:
    """A legacy main address -> the Ombre address of the same keys; ValueError with the reason otherwise."""
    data = block1.b58decode(text)
    try:
        prefix, i = block1.read_varint(data, 0)
    except IndexError:                                   # nothing, or a prefix cut short
        raise ValueError("too short for an address") from None
    kinds = {p: kind for kind, p in LEGACY_PREFIX[network].items()}
    kind = kinds.get(prefix)
    if kind is None:
        raise ValueError(f"prefix {prefix:#x} is not one of legacy Ombre's {network} prefixes")
    if "integrated" in kind or "subaddress" in kind:
        noun = kind.replace("integrated", "integrated address")      # "subaddress" names itself
        raise ValueError(f"a legacy {noun}: the claim goes to the wallet's main address")
    size = 32 if kind == "kurz" else 64
    if len(data) != i + size + 4:
        raise ValueError("bad address length")
    if block1.keccak256(data[:-4])[:4] != data[-4:]:
        raise ValueError("bad address checksum")
    spend = data[i:i + 32]
    view = spend if kind == "kurz" else data[i + 32:i + 64]
    if block1.pt_decode(spend) is None or block1.pt_decode(view) is None:
        raise ValueError("address key is not a curve point")
    return {"legacy_address": text, "kind": kind,
            "ombre_address": block1.address(block1.network_config(network)["standard"], spend, view)}

def main():
    p = argparse.ArgumentParser(description="Legacy Ombre seeds and addresses, for the claims of block 1")
    sub = p.add_subparsers(dest="command", required=True)
    for name in ("seed", "address"):
        s = sub.add_parser(name)
        s.add_argument("--network", choices=block1.NETWORKS, default="mainnet")
        s.add_argument("--json", action="store_true", help="print JSON")
    sub.choices["seed"].add_argument("--kind", choices=KINDS, help="the address kind, for a 12-word seed")
    sub.choices["address"].add_argument("addresses", nargs="+", metavar="LEGACY_ADDRESS")
    args = p.parse_args()

    if args.command == "address":
        results, failed = [], False
        for text in args.addresses:
            try:
                results.append(convert_address(text, args.network))
            except ValueError as e:
                results.append({"legacy_address": text, "error": str(e)})
                failed = True
        if args.json:
            print(json.dumps(results, indent=2))
        else:
            for r in results:
                print(f"{r['legacy_address']}\n  -> " + (f"{r['ombre_address']}   ({r['kind']})" if "error" not in r
                                                         else f"refused: {r['error']}"))
        sys.exit(1 if failed else 0)

    text = getpass.getpass("Legacy seed words (not shown): ") if sys.stdin.isatty() else sys.stdin.read()
    try:
        out = describe_seed(text, args.network, args.kind)
    except ValueError as e:
        sys.exit(f"Not a legacy Ombre seed: {e}")
    if args.json:
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return
    print(f"Seed: {out['words']} words, {out['language']}, {out['kind']} address")
    if "note" in out:
        print(f"Note: {out['note']}")
    for kind, addr in out["legacy_address"].items():
        print(f"Legacy address ({kind}): {addr}")
    print(f"Ombre address, which receives this wallet's claim: {out['ombre_address']}")
    if out["restore"] == "seed":
        print("Restore it in Ombre's wallet from these 25 words: ombre-wallet-cli --restore-deterministic-wallet\n"
              f"  {out['seed25']}")
    else:
        print("Restore it in Ombre's wallet from its keys: ombre-wallet-cli --generate-from-keys WALLET_NAME\n"
              f"  Address:   {out['ombre_address']}\n  Spend key: {out['spend_key']}\n  View key:  {out['view_key']}\n"
              "Keep these keys private: anyone who has them can spend the claim.")

if __name__ == "__main__":
    main()
