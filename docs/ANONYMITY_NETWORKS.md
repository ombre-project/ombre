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

## Limitations & Privacy Notes

* **Peer zone isolation:** Clearnet peers do not share `.onion`/`.i2p` peer
  lists with anonymous zones, and vice versa.
* **No clearnet fallback:** When `--tx-proxy` is configured and no outbound
  anonymity-network peers are reachable, `ombred` refuses to leak local
  transactions over clearnet (pass `--pad-transactions` if you also want to pad
  transaction sizes against traffic analysis).
* **Clock accuracy:** Ombre enforces a strict **10-minute** future-timestamp
  limit. Keep NTP synchronized even when running behind Tor or I2P.



