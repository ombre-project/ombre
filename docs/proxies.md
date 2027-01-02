# Proxy & Network Isolation Behavior in Ombre

This document describes how `ombred`, `ombre-wallet-cli`, and `ombre-wallet-rpc`
route network connections when using SOCKS proxies, Tor, and I2P, and where DNS
or clearnet leaks can occur if misconfigured.

## Summary of Proxy Flags

| Binary | Flag | Scope |
| :--- | :--- | :--- |
| `ombred` | `--proxy <ip:port>` | Routes outbound clearnet P2P connections through a SOCKS4/SOCKS5 proxy. |
| `ombred` | `--tx-proxy <net>,<ip:port>[,max][,disable_noise]` | Routes outbound transaction broadcasts over Tor (`tor`) or I2P (`i2p`). |
| `ombred` | `--anonymous-inbound <addr:port>,<bind_ip:port>[,max]` | Accepts inbound P2P connections forwarded from a Tor or I2P hidden service. |
| `ombre-wallet-cli` / `ombre-wallet-rpc` | `--proxy <ip:port>` | Routes daemon RPC connections (including `.onion` / `.b32.i2p` RPC endpoints) through a SOCKS proxy. |

## Outbound Connections in `ombred`

1. **Clearnet P2P (`19743` mainnet / `29743` testnet / `39743` stagenet):**
   * Without `--proxy`, `ombred` connects directly to IPv4/IPv6 peers.
   * With `--proxy 127.0.0.1:9050`, outbound clearnet peer connections use the
     configured SOCKS proxy. Pass `--no-igd` and `--p2p-bind-ip 127.0.0.1` to
     prevent UPnP port-mapping requests or clearnet listener exposure.
2. **Anonymity-Network Transaction Relay (`--tx-proxy`):**
   * Local transactions created by connected wallets are sent over the
     anonymity zone (Tor/I2P) rather than clearnet peers.
   * Requires reachable anonymity-network peers via `--add-peer` or
     `--add-exclusive-node`.
   * Without a connection there, such a transaction stays in this node's own pool,
     and the node tries again every two minutes. It never goes over the clearnet
     instead, and the `relay_tx` RPC call says that it was not relayed.
3. **Removed Upstream Services:**
   * Ombre `v2.0.0` removes Monero DNS Pulse, Monero seed lists, and upstream
     auto-update checks, eliminating unsolicited background connections to
     Monero infrastructure.

## Outbound Connections in `ombre-wallet-cli` and `ombre-wallet-rpc`

* **Daemon RPC:** Controlled by `--daemon-address` and `--proxy`. When using a
  remote `.onion` or `.b32.i2p` node, pass `--proxy 127.0.0.1:9050` (Tor) or
  your I2P SOCKS address so hostname resolution happens inside the proxy rather
  than on the local OS resolver.
* **Local Daemon:** Connecting to `127.0.0.1:19744` does not leave the host;
  do not pass `--proxy` for localhost RPC unless intentionally tunneling.

## DNS Resolution & Avoiding DNS Leaks

* **OpenAlias & DNS lookups:** If a user enters a domain name rather than an IP
  address or raw Ombre Base58 address (`2...` / `3...`), the OS resolver or
  `libunbound` performs a DNS lookup unless routed through a proxy or avoided.
* **Custom TCP DNSSEC resolver:** If your local network strips DNSSEC records,
  launch with `DNS_PUBLIC=tcp://9.9.9.9`. If running strictly over Tor, route
  all traffic through Tor's `DNSPort` or use `torsocks` / system-level Tor
  isolation (such as Whonix or Tails).
* **`musl` static binaries:** Static `musl` builds read `/etc/resolv.conf`
  directly and do not load glibc NSS modules.

## Recommended Privacy Configurations

### Local Clearnet Sync + Tor Transaction Broadcast

```bash
ombred \
  --tx-proxy tor,127.0.0.1:9050,16 \
  --add-peer <ombre-peer>.onion:19743 \
  --no-igd
```

### Full Daemon Sync Over Tor SOCKS

```bash
ombred \
  --proxy 127.0.0.1:9050 \
  --tx-proxy tor,127.0.0.1:9050,16 \
  --p2p-bind-ip 127.0.0.1 \
  --no-igd \
  --hide-my-port
```

### Wallet Connecting to a Remote Onion Node

```bash
ombre-wallet-cli \
  --proxy 127.0.0.1:9050 \
  --daemon-address <ombre-rpc-node>.onion:19749
```

See `docs/ANONYMITY_NETWORKS.md` for hidden-service `torrc` examples.


