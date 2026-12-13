# Ombre ZeroMQ (ZMQ) Interface

`ombred` provides both a **ZMQ JSON-RPC** server and a **ZMQ Pub/Sub** event
stream for low-latency integrations such as **P2Pool (`v4.18.1`)**, block
explorers, and monitoring tools.

## Default ZMQ RPC Ports (`src/cryptonote_config.h`)

| Network | Default ZMQ RPC Port | Example ZMQ Pub Port (`--zmq-pub`) |
| :--- | :---: | :---: |
| **Mainnet** | `19745` | `19746` |
| **Testnet** | `29745` | `29746` |
| **Stagenet** | `39745` | `39746` |

## Enabling ZMQ in `ombred`

Launch `ombred` with `--zmq-pub` (Pub/Sub event stream) and/or `--zmq-rpc-bind-ip`
/ `--zmq-rpc-bind-port`:

```bash
# Example local Pub/Sub binding for P2Pool or an explorer (mainnet)
ombred --zmq-pub tcp://127.0.0.1:19746
```

**Exposing `ombred`'s ZMQ RPC or ZMQ Pub endpoint to untrusted clients is unsafe.**
Bind both to a loopback address (`127.0.0.1`), or restrict network access to
trusted clients. This also applies with `--restricted-zmq-rpc`, which only
limits the RPC methods a connected client can call. `ombred` logs a warning for
every ZMQ endpoint that is not bound to a loopback address.

## ZMQ Pub/Sub Topics

Client `ZMQ_SUB` sockets must subscribe to a topic prefix before receiving
messages. `ombred` filters server-side using three components:

```text
<format>-<context>-<event>
```

* **Format:** `json`
* **Context:**
  * `full`: Sends the complete block or transaction payload (hashes can be
    computed remotely).
  * `minimal`: Sends only the minimum metadata needed to react to an event.
* **Events:**
  * `chain_main`: Changes to the primary/main Ombre blockchain (new blocks and
    reorgs).
  * `txpool_add`: New publicly visible transactions entering the mempool.
    Includes previously unseen transactions confirmed in a block, excludes
    `miner_tx`, includes `do_not_relay` transactions, and does not re-publish
    after a reorg.
  * `miner_data`: Provides live block-template inputs (height, previous ID,
    difficulty, median weight, already-generated coins, and txpool summary) for
    building custom block templates (such as P2Pool). Available **only** in the
    `full` context (`json-full-miner_data`).

### Common Subscriptions

| Subscription String | Typical Consumer |
| :--- | :--- |
| `json-full-chain_main` | Explorers, indexers, P2Pool |
| `json-minimal-chain_main` | Lightweight block height trackers |
| `json-full-txpool_add` | Mempool monitors, P2Pool |
| `json-minimal-txpool_add` | Fee/tx-count trackers |
| `json-full-miner_data` | P2Pool (`v4.18.1`) and custom stratum servers |

## Reliability & Reorg Handling

* **Dropped messages:** ZMQ Pub/Sub does not guarantee delivery across network
  blips or slow subscribers. Clients should maintain a watchdog timeout against
  `chain_main` (remember Ombre's **60-second** block target) and fall back to
  the `get_last_block_header` RPC to verify chain tip state.
* **Single `txpool_add` emission:** `ombred` publishes `txpool_add` once per
  transaction, even across reorgs or restarts. After any reorg signaled on
  `chain_main`, call `get_transaction_pool` over RPC to reconcile transactions
  returned to the mempool or invalidated by double-spends.
* **Atomic units:** All amounts returned in ZMQ/RPC payloads use Ombre's
  **9-decimal** atomic units (`1 OMB = 1,000,000,000`).
