# As much of Algorand as the checks of commit 3.23 and later need, in plain Python: keys, addresses and transactions; the virtual
# machine that runs the contract of the checkpoint signers, with an assembler for its source; and a private chain with
# the API that ombre-checkpoint-signer talks to. It takes the contract's own bytes, so what the check tries is the
# contract that is meant for the real chain. Before commits 3.23 and 3.27 this machine was compared with that of algod 5.1:
# the same programs, calls and results. Standard library only; needs Python 3.15 or newer.
import base64, copy, hashlib, http.server, json, re, threading, time

# --- Ed25519 (RFC 8032). Slow and not safe against observers, so it is for keys that everybody may know.
Q, ORDER = 2**255 - 19, 2**252 + 27742317777372353535851937790883648493
D, ROOT = -121665 * pow(121666, -1, Q) % Q, pow(2, (Q - 1) // 4, Q)


def add(a, b):
    x, y = (a[1] - a[0]) * (b[1] - b[0]) % Q, (a[1] + a[0]) * (b[1] + b[0]) % Q
    t, z = 2 * a[3] * b[3] * D % Q, 2 * a[2] * b[2] % Q
    e, f, g, h = y - x, z - t, z + t, y + x
    return e * f % Q, g * h % Q, f * g % Q, e * h % Q


def times(n, point):
    total = (0, 1, 1, 0)
    while n:
        if n & 1:
            total = add(total, point)
        point, n = add(point, point), n >> 1
    return total


def encode(point):
    x, y = (c * pow(point[2], -1, Q) % Q for c in point[:2])
    return (y | (x & 1) << 255).to_bytes(32, "little")


def decode(data):
    y = int.from_bytes(data, "little")
    sign, y = y >> 255, y & (1 << 255) - 1
    square = (y * y - 1) * pow(D * y * y + 1, -1, Q) % Q
    x = pow(square, (Q + 3) // 8, Q)
    if x * x % Q != square:
        x = x * ROOT % Q
    if y >= Q or x * x % Q != square or (x == 0 and sign):
        raise ValueError("not a point of the curve")
    x = Q - x if x & 1 != sign else x
    return x, y, 1, x * y % Q


def number(*data):
    return int.from_bytes(hashlib.sha512(b"".join(data)).digest(), "little")


BASE = decode((4 * pow(5, -1, Q) % Q).to_bytes(32, "little"))


class Key:
    def __init__(self, seed):
        digest = hashlib.sha512(seed).digest()
        self.seed, self.prefix = seed, digest[32:]
        self.secret = int.from_bytes(digest[:32], "little") & (1 << 254) - 8 | 1 << 254
        self.public = encode(times(self.secret, BASE))

    def sign(self, message):
        r = number(self.prefix, message) % ORDER
        point = encode(times(r, BASE))
        return point + ((r + number(point, self.public, message) * self.secret) % ORDER).to_bytes(32, "little")


def verify(public, message, signature):
    s = int.from_bytes(signature[32:], "little")
    try:
        point = add(times(s, BASE), times(ORDER - number(signature[:32], public, message) % ORDER, decode(public)))
    except ValueError:
        return False
    return len(signature) == 64 and s < ORDER and encode(point) == signature[:32]


# --- What Algorand writes: MessagePack with sorted keys and without zeros, SHA-512/256, base32
def sha(data):
    return hashlib.new("sha512_256", data).digest()


def address(public):
    return base64.b32encode(public + sha(public)[-4:]).decode().rstrip("=")


def b64(data):
    return base64.b64encode(data).decode()


def pack(value):
    match value:
        case dict():
            assert len(value) < 16
            return bytes([0x80 | len(value)]) + b"".join(pack(k) + pack(v) for k, v in sorted(value.items()))
        case list():
            assert len(value) < 16
            return bytes([0x90 | len(value)]) + b"".join(map(pack, value))
        case str():
            data = value.encode()
            return (bytes([0xA0 | len(data)]) if len(data) < 32 else bytes([0xD9, len(data)])) + data
        case bytes():
            return (bytes([0xC4, len(value)]) if len(value) < 256 else b"\xc5" + len(value).to_bytes(2)) + value
        case int():
            if value < 128:
                return bytes([value])
            for kind, size in ((0xCC, 1), (0xCD, 2), (0xCE, 4), (0xCF, 8)):
                if value < 1 << 8 * size:
                    return bytes([kind]) + value.to_bytes(size)
    raise ValueError(f"cannot pack {value!r}")


def unpack(data):
    at = 0

    def take(n):
        nonlocal at
        at += n
        if at > len(data):
            raise ValueError("too short")
        return data[at - n : at]

    def value():
        kind = take(1)[0]
        if kind < 0x80:
            return kind
        if kind < 0x90:
            return {value(): value() for _ in range(kind & 15)}
        if kind < 0xA0:
            return [value() for _ in range(kind & 15)]
        if kind < 0xC0:
            return take(kind & 31).decode()
        match kind:
            case 0xC4 | 0xC5:
                return take(int.from_bytes(take(kind - 0xC3)))
            case 0xCC | 0xCD | 0xCE | 0xCF:
                return int.from_bytes(take(1 << kind - 0xCC))
            case 0xD9:
                return take(take(1)[0]).decode()
        raise ValueError(f"kind {kind:#x}")

    result = value()
    if at != len(data):
        raise ValueError("too long")
    return result


def signed(key, **fields):
    """A transaction with its signature, ready to be sent."""
    txn = {k: v for k, v in {"snd": key.public, **fields}.items() if v}
    return pack({"sig": key.sign(b"TX" + pack(txn)), "txn": txn})


# --- The virtual machine, with the opcodes that the contract uses
FIELDS = {"Sender": 0, "ApplicationID": 24, "OnCompletion": 25, "ApplicationArgs": 26, "NumAppArgs": 27}
OPCODES = {
    "+": 0x08, "-": 0x09, "*": 0x0B, "<": 0x0C, ">": 0x0D, "==": 0x12, "!=": 0x13, "!": 0x14, "len": 0x15, "itob": 0x16, "btoi": 0x17,
    "txn": 0x31, "load": 0x34, "store": 0x35, "txna": 0x36, "bnz": 0x40, "bz": 0x41, "return": 0x43, "assert": 0x44,
    "pop": 0x48, "dup": 0x49, "dup2": 0x4A, "concat": 0x50, "getbit": 0x53, "extract": 0x57, "extract3": 0x58, "extract_uint64": 0x5B,
    "app_global_get": 0x64, "app_global_put": 0x67, "pushbytes": 0x80, "pushint": 0x81, "bzero": 0xAF,
}  # fmt: skip
NAMES = {code: name for name, code in OPCODES.items()}
BUDGET, WORD = 700, 1 << 64


def varuint(n):
    return bytes([n]) if n < 128 else bytes([n & 127 | 128]) + varuint(n >> 7)


def assemble(source):
    """The bytes of a program, and for each method that a comment names, the four bytes before it."""
    code, labels, jumps, methods = b"", {}, [], {}
    for line in source.splitlines():
        words, _, comment = line.partition("//")
        match words.split():
            case []:
                continue
            case ["#pragma", "version", version]:
                code += varuint(int(version))
            case [label] if label.endswith(":"):
                labels[label[:-1]] = len(code)
            case [("bz" | "bnz") as name, label]:
                jumps.append((len(code) + 1, label))
                code += bytes([OPCODES[name], 0, 0])
            case ["pushint", n]:
                code += bytes([0x81]) + varuint(int(n))
            case ["pushbytes", text]:
                data = bytes.fromhex(text[2:]) if text.startswith("0x") else text.strip('"').encode()
                code += bytes([0x80]) + varuint(len(data)) + data
                if text.startswith("0x"):
                    methods[comment.strip()] = data
            case [name, *immediate]:
                code += bytes([OPCODES[name], *(FIELDS[i] if i in FIELDS else int(i) for i in immediate)])
    for at, label in jumps:
        code = code[:at] + (labels[label] - at - 2).to_bytes(2, signed=True) + code[at + 2 :]
    return code, methods


def programs(header):
    """What contract.h holds: the bytes of each program, by its name there."""
    found = re.findall(r"constexpr char (\w+)\[\] =([^;]+);", header)
    return {name: bytes.fromhex("".join(re.findall('"([0-9a-f]+)"', lines))) for name, lines in found}


class Refused(Exception):
    pass


CLEAR = bytes.fromhex("0a810143")  # version 10; pushint 1; return: for whoever leaves a contract


def run(program, txn, app_id, state):
    """Runs an application call on a state, which it changes. Returns the cost, or raises Refused."""
    stack, slots, at, cost = [], [0] * 256, 0, 0
    args = txn.get("apaa", [])
    fields = {0: txn["snd"], 24: txn.get("apid", 0), 25: txn.get("apan", 0), 27: len(args)}

    def byte(size=1):
        nonlocal at
        at += size
        if at > len(program):
            raise Refused("the program ends too early")
        return int.from_bytes(program[at - size : at])

    def constant():
        n = shift = 0
        while True:
            b = byte()
            n |= (b & 127) << shift
            if b < 128:
                return n
            shift += 7

    def pop(kind):
        if not stack or not isinstance(stack[-1], kind):
            raise Refused(f"{NAMES.get(code)}: no {kind.__name__} on the stack, pc={start}")
        return stack.pop()

    def part(data, begin, size):
        if begin + size > len(data):
            raise Refused(f"extraction range beyond length of string, pc={start}")
        return data[begin : begin + size]

    constant()  # the version
    while at < len(program):
        start, code, cost = at, byte(), cost + 1
        if cost > BUDGET:
            raise Refused(f"dynamic cost budget exceeded, pc={start}")
        match NAMES.get(code):
            case "+" | "-" | "*" | "<" | ">" as name:
                b, a = pop(int), pop(int)
                n = {"+": a + b, "-": a - b, "*": a * b, "<": int(a < b), ">": int(a > b)}[name]
                if not 0 <= n < WORD:
                    raise Refused(f"{name} overflowed, pc={start}")
                stack.append(n)
            case "==" | "!=" as name:
                b = pop(object)
                stack.append(int((pop(type(b)) == b) == (name == "==")))
            case "!":
                stack.append(int(pop(int) == 0))
            case "len":
                stack.append(len(pop(bytes)))
            case "itob":
                stack.append(pop(int).to_bytes(8))
            case "btoi":
                if len(data := pop(bytes)) > 8:
                    raise Refused(f"btoi arg too long, pc={start}")
                stack.append(int.from_bytes(data))
            case "txn":
                stack.append(fields[byte()])
            case "txna":
                if byte() != 26 or (i := byte()) >= len(args):
                    raise Refused(f"invalid ApplicationArgs index, pc={start}")
                stack.append(args[i])
            case "load":
                stack.append(slots[byte()])
            case "store":
                slots[byte()] = pop(object)
            case "bz" | "bnz" as name:
                jump = (byte(2) + 0x8000) % 0x10000 - 0x8000
                if (pop(int) == 0) == (name == "bz"):
                    at += jump
            case "return":
                stack[:] = [pop(int)]
                break
            case "assert":
                if not pop(int):
                    raise Refused(f"assert failed pc={start}")
            case "pop":
                pop(object)
            case "dup":
                stack += [a := pop(object), a]
            case "dup2":
                b, a = pop(object), pop(object)
                stack += [a, b, a, b]
            case "concat":
                b, a = pop(bytes), pop(bytes)
                stack.append(a + b)
            case "getbit":  # of a byte string only
                n, data = pop(int), pop(bytes)
                if n >= 8 * len(data):
                    raise Refused(f"getbit index beyond byteslice, pc={start}")
                stack.append(data[n // 8] >> 7 - n % 8 & 1)
            case "extract":
                begin, size, data = byte(), byte(), pop(bytes)
                stack.append(part(data, begin, size or max(len(data) - begin, 0)))
            case "extract3":
                size, begin, data = pop(int), pop(int), pop(bytes)
                stack.append(part(data, begin, size))
            case "extract_uint64":
                begin, data = pop(int), pop(bytes)
                stack.append(int.from_bytes(part(data, begin, 8)))
            case "app_global_get":
                stack.append(state.get(pop(bytes), 0))
            case "app_global_put":
                value, key = pop(object), pop(bytes)
                if len(key) > 64 or len(key) + (len(value) if isinstance(value, bytes) else 8) > 128:
                    raise Refused(f"key or value too long, pc={start}")
                state[key] = value
            case "pushbytes":
                size = constant()
                stack.append(part(program, at, size))
                at += size
            case "pushint":
                stack.append(constant())
            case "bzero":
                stack.append(bytes(pop(int)))
            case _:
                raise Refused(f"illegal opcode {code:#x}, pc={start}")
    if len(stack) != 1 or not isinstance(stack[0], int):
        raise Refused(f"stack finished with {len(stack)} values")
    if not stack[0]:
        raise Refused("transaction rejected by ApprovalProgram")
    return cost


# --- A private chain
NOW = threading.RLock()  # the chain, and what the operators say of it, changes for one thread at a time


class Chain:
    """Accounts and contracts. What somebody sends counts from the next block on, which comes every `seconds`."""

    MIN_FEE, FEE_PER_BYTE = 1000, 0

    def __init__(self, seconds=1.0):
        self.id, self.hash, self.round = "ombre-private-v1", sha(b"a private Algorand"), 1000
        self.state = {"accounts": {}, "rekeyed": {}, "apps": {}, "done": {}}
        self.next, self.sent, self.costs, self.history = copy.deepcopy(self.state), {}, [], []
        self.seconds, self.stopped = seconds, threading.Event()
        threading.Thread(target=self.go_on, daemon=True).start()

    def go_on(self):
        while not self.stopped.wait(self.seconds):
            self.block()

    def block(self):
        with NOW:
            self.round += 1
            self.history = [*self.history[-20:], self.state]
            self.state = copy.deepcopy(self.next)

    def fund(self, public, amount):
        with NOW:
            for state in (self.state, self.next):
                state["accounts"][public] = state["accounts"].get(public, 0) + amount

    @staticmethod
    def min_balance(state, public):
        apps = [a for a in state["apps"].values() if a["creator"] == public]
        return 100000 + sum(100000 + 50000 * a["schema"].get("nbs", 0) + 28500 * a["schema"].get("nui", 0) for a in apps)

    def send(self, blob):
        """Takes a transaction in. Returns its ID, or raises Refused with what algod would say."""
        try:
            outer = unpack(blob)
            txn, signature = outer["txn"], outer["sig"]
            public = txn["snd"]
        except (ValueError, KeyError, TypeError, AssertionError) as e:
            raise Refused(f"msgpack decode error: {e}") from None
        name = base64.b32encode(sha(b"TX" + pack(txn))).decode().rstrip("=")
        if pack(outer) != blob:
            raise Refused("not the one way to write this transaction")
        with NOW:
            state, coming = copy.deepcopy(self.next), self.round + 1
            authority = state["rekeyed"].get(public, public)
            first, last, fee = txn.get("fv", 0), txn.get("lv", 0), txn.get("fee", 0)
            if not verify(authority, b"TX" + pack(txn), signature):
                raise Refused("at least one signature didn't pass verification")
            if txn.get("gh") != self.hash or txn.get("gen", self.id) != self.id:
                raise Refused("genesis hash or genesis ID does not match")
            if not first <= coming <= last or last - first > 1000:
                raise Refused(f"txn dead: round {coming} outside of {first}--{last}")
            if name in state["done"]:
                raise Refused(f"transaction already in ledger: {name}")
            if fee < self.MIN_FEE or fee < self.FEE_PER_BYTE * len(blob):
                raise Refused(f"txgroup had {fee} in fees, which is less than the minimum")
            balance = state["accounts"].get(public, 0)
            if balance < fee + txn.get("amt", 0):
                raise Refused(f"overspend (account {address(public)}, data {{MicroAlgos:{balance}}}, tried to spend {fee})")
            state["accounts"][public] = balance - fee
            result = {"txn": outer, "round": coming, "app": None}
            match txn.get("type"):
                case "pay":
                    state["accounts"][public] -= txn.get("amt", 0)
                    state["accounts"][txn["rcv"]] = state["accounts"].get(txn["rcv"], 0) + txn.get("amt", 0)
                    if "rekey" in txn:
                        state["rekeyed"][public] = txn["rekey"]
                case "appl":
                    result["app"] = self.call(state, txn)
                case kind:
                    raise Refused(f"this chain has no transactions of the kind {kind}")
            if state["accounts"][public] < (least := self.min_balance(state, public)):
                raise Refused(f"account {address(public)} balance {state['accounts'][public]} below min {least}")
            state["done"][name] = result
            self.next = state
        return name

    def call(self, state, txn):
        app_id = txn.get("apid", 0)
        if app_id:
            if app_id not in state["apps"]:
                raise Refused("only ClearState is supported for an application that does not exist")
            app = state["apps"][app_id]
        else:
            app_id = 1001 + len(state["apps"])
            app = {"creator": txn["snd"], "approval": txn["apap"], "clear": txn["apsu"], "schema": txn.get("apgs", {}), "state": {}}
            state["apps"][app_id] = app
        try:
            self.costs.append(run(app["approval"], txn, app_id, app["state"]))
        except Refused as e:
            raise Refused(f"transaction : logic eval error: {e}. Details: app={app_id}") from None
        kinds = [type(v) for v in app["state"].values()]
        if kinds.count(bytes) > app["schema"].get("nbs", 0) or kinds.count(int) > app["schema"].get("nui", 0):
            raise Refused("store bytes or integer count exceeds schema")
        return app_id

    def app(self, app_id):
        with NOW:
            return self.state["apps"][app_id]["state"]


class Operator:
    """The API of one node, at http://127.0.0.1:port, with the ways in which an operator can fail his users."""

    def __init__(self, chain, port, prefix="", header=None):
        self.chain, self.port, self.prefix, self.header = chain, port, prefix, header
        self.asked, self.change, self.behind = [], None, 0
        self.down = self.slow = self.chunked = False
        self.raw = None  # an answer to everything, as it is
        operator = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                operator.answer(self)

            do_POST = do_GET

            def log_message(self, *_):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.server.daemon_threads = True
        self.server.handle_error = lambda *_: None  # a client that hangs up is nothing special
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}{self.prefix}" + (f" {self.header[0]}: {self.header[1]}" if self.header else "")

    def answer(self, h):
        body = h.rfile.read(int(h.headers.get("Content-Length") or 0))
        self.asked.append(f"{h.command} {h.path}")
        if self.down:
            h.close_connection = True
            return
        try:
            if self.header and h.headers.get(self.header[0]) != self.header[1]:
                code, said = 403, {"message": "Invalid API Token"}
            elif not h.path.startswith(self.prefix + "/v2/"):
                code, said = 404, {"message": "Not Found"}
            else:
                code, said = self.say(h.command, h.path.removeprefix(self.prefix), body)
        except Refused as e:
            code, said = 400, {"message": str(e)}
        if self.change:
            code, said = self.change(h.path, code, said)
        data = said if isinstance(said, bytes) else json.dumps(said, separators=(",", ":")).encode() + b"\n"
        if self.raw is not None:
            code, data = 200, self.raw
        try:
            h.send_response(code)
            h.send_header("Content-Type", "application/json; charset=UTF-8")
            if self.chunked:
                h.send_header("Transfer-Encoding", "chunked")
                data = b"".join(b"%x\r\n%s\r\n" % (len(c), c) for i in range(0, len(data), 100) if (c := data[i : i + 100])) + b"0\r\n\r\n"
            else:
                h.send_header("Content-Length", str(len(data)))
            h.end_headers()
            for i in range(0, len(data), size := 1 if self.slow else 1 << 16):
                h.wfile.write(data[i : i + size])
                h.wfile.flush()
                if self.slow:
                    time.sleep(1)
        except OSError:
            h.close_connection = True

    def say(self, method, path, body):
        chain = self.chain
        with NOW:
            state = ([chain.state] + chain.history[::-1])[min(self.behind, len(chain.history))]
            path, _, _ = path.partition("?")
            match method, path.removeprefix("/v2/").split("/"):
                case "GET", ["transactions", "params"]:
                    return 200, {
                        "consensus-version": "a private one",
                        "fee": chain.FEE_PER_BYTE,
                        "genesis-hash": b64(chain.hash),
                        "genesis-id": chain.id,
                        "last-round": chain.round - self.behind,
                        "min-fee": chain.MIN_FEE,
                    }
                case "GET", ["applications", n]:
                    if not n.isdigit() or int(n) not in state["apps"]:
                        return 404, {"message": "application does not exist"}
                    app = state["apps"][int(n)]
                    values = [
                        {"key": b64(k), "value": {"bytes": b64(v) if isinstance(v, bytes) else "", "type": 1 if isinstance(v, bytes) else 2,
                         "uint": v if isinstance(v, int) else 0}}
                        for k, v in sorted(app["state"].items())
                    ]  # fmt: skip
                    params = {
                        "approval-program": b64(app["approval"]),
                        "clear-state-program": b64(app["clear"]),
                        "creator": address(app["creator"]),
                        "global-state": values,
                        "global-state-schema": {"num-byte-slice": app["schema"].get("nbs", 0), "num-uint": app["schema"].get("nui", 0)},
                        "local-state-schema": {"num-byte-slice": 0, "num-uint": 0},
                    }
                    return 200, {"id": int(n), "params": params}
                case "GET", ["accounts", name]:
                    found = [p for p in state["accounts"] if address(p) == name]
                    if not re.fullmatch("[A-Z2-7]{58}", name):
                        return 400, {"message": "failed to parse the address"}
                    public = found[0] if found else b""
                    said = {
                        "address": name,
                        "amount": state["accounts"].get(public, 0),
                        "min-balance": chain.min_balance(state, public),
                        "round": chain.round - self.behind,
                        "status": "Offline",
                    }
                    if public in state["rekeyed"]:
                        said["auth-addr"] = address(state["rekeyed"][public])
                    return 200, said
                case "GET", ["transactions", "pending", name]:
                    if name in state["done"]:
                        done = state["done"][name]
                        said = {"confirmed-round": done["round"], "pool-error": "", "txn": {}}
                        return 200, {**({"application-index": done["app"]} if done["app"] else {}), **said}
                    if name in chain.next["done"]:
                        return 200, {"pool-error": "", "txn": {}}
                    return 404, {"message": "could not find the transaction in the transaction pool or in the last 1000 confirmed rounds"}
        if (method, path) == ("POST", "/v2/transactions"):
            return 200, {"txId": chain.send(body)}
        return 404, {"message": "Not Found"}

    def close(self):
        self.server.shutdown()
        self.server.server_close()
