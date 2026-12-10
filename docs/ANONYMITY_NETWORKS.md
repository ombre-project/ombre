# Anonymity Networks with Ombre

Ombre (`ombred`, `ombre-wallet-cli`, and `ombre-wallet-rpc`) supports routing
traffic over **Tor** and **I2P** to protect network-level metadata.

The default design maximizes transaction-origin privacy by broadcasting local
transactions over an anonymity network (Dandelion++ stem phase) while relying
on IPv4 clearnet peers for blockchain sync, making sybil and eclipse attacks
harder to execute.

## Behavior

* **`--proxy`**: Routes all outbound clearnet traffic from `ombred` through a
  SOCKS4/SOCKS5 proxy (blockchain sync and clearnet peer connections). It treats
  the proxy as the clearnet zone and does **not** connect to `.onion` or `.i2p`
  hidden services. *(Note: Ombre removes upstream Monero auto-update checks and
  Monero DNS Pulse lookups.)*
* **`--tx-proxy`**: Enables anonymity-network mode for outbound transaction
  broadcasting over Tor or I2P.
* **`--anonymous-inbound`**: Exposes a local listening port so your Tor or I2P
  router can forward incoming anonymous P2P connections to `ombred`.
* **Wallets (`ombre-wallet-cli`, `ombre-wallet-rpc`)**: Can connect to a remote
  daemon over Tor or I2P using `--proxy` and an `.onion` or `.b32.i2p` RPC
  hidden service address. The RPC hidden service must be separate from the P2P
  hidden service.

## Usage

### Syncing the Blockchain Over a Proxy

`ombred` does not synchronize the blockchain over `.onion` or `.i2p` hidden
services directly, but it can sync from IPv4 peers through a local Tor SOCKS
proxy:

```bash
ombred --proxy 127.0.0.1:9050 --p2p-bind-ip 127.0.0.1 --no-igd
```

You can combine `--proxy` with `--tx-proxy` (below).

### Broadcasting Transactions Over Tor or I2P (Outbound Only)

Configure `--tx-proxy <network>,<socks-ip:port>[,max_connections][,disable_noise]`:

```bash
# Tor (default SOCKS5 port 9050)
ombred --tx-proxy tor,127.0.0.1:9050,16

# I2P (example SOCKS proxy port 4447)
ombred --tx-proxy i2p,127.0.0.1:4447,16
```

To ensure transactions are relayed over the anonymity zone, supply at least one
reachable Ombre hidden-service peer using `--add-peer` (or `--add-exclusive-node`
to restrict that zone strictly to listed peers):

```bash
ombred \
  --tx-proxy tor,127.0.0.1:9050,16 \
  --add-peer <ombre-peer-address>.onion:19743
```

### Accepting Inbound Anonymous P2P Connections

1. Create a Tor v3 hidden service in `/etc/tor/torrc` forwarding an onion port
   to a local `ombred` inbound port (separate from the clearnet P2P port
   `19743`):

   ```text
   HiddenServiceDir /var/lib/tor/ombre-p2p/
   HiddenServicePort 19743 127.0.0.1:19747
   ```

2. Read your generated hostname from `/var/lib/tor/ombre-p2p/hostname` and
   launch `ombred`:

   ```bash
   ombred \
     --tx-proxy tor,127.0.0.1:9050,16 \
     --anonymous-inbound <your-v3-address>.onion:19743,127.0.0.1:19747,24
   ```

### Exposing Restricted Wallet RPC Over Tor

Never expose unrestricted RPC (`19744`) publicly. Bind a separate restricted RPC
listener on localhost and forward it through a dedicated Tor hidden service:

```text
HiddenServiceDir /var/lib/tor/ombre-rpc/
HiddenServicePort 19749 127.0.0.1:19749
```

```bash
ombred \
  --rpc-restricted-bind-ip 127.0.0.1 \
  --rpc-restricted-bind-port 19749
```

Connect from `ombre-wallet-cli` through Tor:

```bash
ombre-wallet-cli \
  --proxy 127.0.0.1:9050 \
  --daemon-address <your-rpc-address>.onion:19749
```

## Ombre Default Ports Reference

| Network | Clearnet P2P | Unrestricted RPC | ZMQ RPC |
| :--- | :---: | :---: | :---: |
| **Mainnet** | `19743` | `19744` | `19745` |
| **Testnet** | `29743` | `29744` | `29745` |
| **Stagenet** | `39743` | `39744` | `39745` |

## Privacy Limitations

There are currently some techniques that could be used to _possibly_ identify
the machine that broadcast a transaction over an anonymity network.

### Timestamps

The peer timed sync command sends the current time in the message. This value
can be used to link an onion address to an IPv4/IPv6 address. If a peer first
sees a transaction over Tor, it could _assume_ (possibly incorrectly) that the
transaction originated from the peer. If both the Tor connection and an
IPv4/IPv6 connection have timestamps that are approximately close in value they
could be used to link the two connections. This is less likely to happen if the
system clock is fairly accurate - many peers on the Ombre network should have
similar timestamps.

#### Mitigation

Keep the system clock accurate so that fingerprinting is more difficult. In
the future a random offset might be applied to anonymity networks so that if
the system clock is noticeably off (and therefore more fingerprintable),
linking the public IPv4/IPv6 connections with the anonymity networks will be
more difficult.

### Intermittent Ombre Syncing

If a user only runs `ombred` to send a transaction then quit, this can also
be used by an ISP to link a user to a transaction.

#### Mitigation

Run `ombred` as often as possible to conceal when transactions are being sent.
Future versions will also have peers that first receive a transaction over an
anonymity network delay the broadcast to public peers by a randomized amount.
This will not completely mitigate a user who syncs up sends then quits, in
part because this rule is not enforceable, so this mitigation strategy is
simply a best effort attempt.

### Active Bandwidth Shaping

An attacker could attempt to bandwidth shape traffic in an attempt to determine
the source of a Tor/I2P connection. There isn't great mitigation against
this, but I2P should provide better protection against this attack since
the connections are not circuit based.

#### Mitigation

The best mitigation is to use I2P instead of Tor. However, I2P
has a smaller set of users (less cover traffic) and academic reviews, so there
is a trade off in potential issues. Also, anyone attempting this strategy really
wants to uncover a user, it seems unlikely that this would be performed against
every Tor/I2P user.

### I2P/Tor Stream Used Twice

If a single I2P/Tor stream is used 2+ times for transmitting a transaction, the
operator of the hidden service can conclude that both transactions came from the
same source. If the subsequent transactions spend a change output from the
earlier transactions, this will also reveal the "real" spend in the ring
signature. This issue was (primarily) raised by @secparam on Twitter.

#### Mitigation

`ombred` currently selects two outgoing connections every 5 minutes for
transmitting transactions over I2P/Tor. Using outgoing connections prevents an
adversary from making many incoming connections to obtain information (this
technique was taken from Dandelion). Outgoing connections also do not have a
persistent public key identity - the creation of a new circuit will generate
a new public key identity. The lock time on a change address is ~10 minutes, so
`ombred` will have rotated its selected outgoing connections about twice in
most cases. However, the number of outgoing connections is typically a small
fixed number, so there is a decent probability of re-use with the same public
key identity.

@secparam (twitter) recommended changing circuits (Tor) as an additional
precaution. This is likely not a good idea - forcibly requesting Tor to change
circuits is observable by the ISP. Instead, `ombred` should likely disconnect
from peers occasionally. Tor will rotate circuits every ~10 minutes, so
establishing new connections will use a new public key identity and make it
more difficult for the hidden service to link information. This process will
have to be done carefully because closing/reconnecting connections can also
leak information to hidden services if done improperly.

At the current time, if users need to frequently make transactions, I2P/Tor
will improve privacy from ISPs and other common adversaries, but still have
some metadata leakages to unknown hidden service operators.

### Clock Accuracy (Ombre-Specific)

Ombre enforces a strict **10-minute** future-timestamp limit. Keep NTP synchronized even when running `ombred` behind Tor or I2P.
