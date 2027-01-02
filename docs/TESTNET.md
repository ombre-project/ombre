# Ombre's Testnet

The public testnet starts on **3 January 2027 at 10:00 UTC**. It is there to try
things out: its coins are worth nothing, and it may have to start again from the
beginning one day.

| | |
| :--- | :--- |
| Programs | `v2.0.0-p3` or newer, with the option `--testnet` |
| Start | 2027-01-03 10:00:00 UTC, which is Unix time `1798970400` |
| Ports | `29743` for other nodes, `29744` for wallets and miners, `29745` for ZMQ |
| Seed nodes | `23.238.3.237:29743`, `135.126.222.221:29743`, `154.12.117.198:29743` and `185.209.222.27:29743`; `ombred` knows them |
| Genesis block | `d482cf7fd283590e41da304e6b5c539be31449a59e1c8dcdbf44287eb87f0a1b` |
| Addresses | begin with `F`, subaddresses with `G` |
| Checkpoint signers | five, and contract `782320480` on Algorand's TestNet |

## Taking part

```bash
ombred --testnet
```

It finds the other nodes by itself, and `status` shows how many there are. Until
the start its height is 1, because there is only the genesis block. The clock of
your machine must be right: a node takes no block that is dated more than ten
minutes ahead.

A wallet, and mining to it:

```bash
ombre-wallet-cli --testnet --generate-new-wallet testnet-wallet
ombred --testnet --start-mining <YOUR_TESTNET_ADDRESS> --mining-threads 2
```

You can start mining before the launch. The miner waits for block 1, which holds
the claims and comes at the start, and then begins with block 2. So does
ombre-p2pool v4.19. The older v4.18.1 says `Block not accepted` until then, and
goes on by itself, too. Nobody gets ahead by mining earlier, because all nodes
refuse blocks that are dated before the start. Mined coins can be spent after 60
blocks, about an hour.

Block 1 pays claims, as mainnet's will, but these are invented. Four of them
belong to test wallets whose keys are public (`synthetic_testnet_keys` in
`utils/ombre/block1.py`): 60,000 OMB for whoever comes first.

## Checkpoints

Every five blocks, five signers agree on a block and sign it, and then no node
undoes it any more. [SIGNED_CHECKPOINTS.md](SIGNED_CHECKPOINTS.md) explains it.
**On testnet one person runs all five signers.** `status` in `ombred` names the
last checkpoint. With `--no-notary` a node does without them.

Everybody can read the contract with the votes from any node of Algorand's
TestNet, for example at
<https://testnet-api.4160.nodely.dev/v2/applications/782320480>. Its source is
`src/checkpoint_signer/contract-1.teal`. Later lists get
[another contract](SIGNED_CHECKPOINTS.md#two-contracts), but this one stays.

## Running the seed nodes and the signers

This is for the operator of testnet. A seed node is an `ombred` that everybody
can reach at port 29743, which the firewall has to let through. Port 29744 stays
closed. The signers may share the servers of the seed nodes, and several may
share one `ombred`. On mainnet each one needs a server of his own, see
[CHECKPOINT_SIGNER.md](CHECKPOINT_SIGNER.md), which explains keys and accounts,
too.

1. `/etc/ombred.conf`, for `utils/systemd/ombred.service`:

   ```text
   testnet=1
   data-dir=/var/lib/ombre
   log-file=/var/log/ombre/ombre.log
   log-level=0
   checkpoint-signer=1
   keep-alt-blocks=1
   add-priority-node=<ADDRESS_OF_ANOTHER_SEED_SERVER>:29743
   ```

2. For each signer on this server a file `/etc/ombre-checkpoint-signer-N.conf`
   that only the signers' user can read, with the signer's number in place of `N`:

   ```text
   testnet=1
   key-file=/var/lib/ombre-signer/signer-N.key
   algorand-api=https://testnet-api.4160.nodely.dev
   algorand-api=<THE_SECOND_OPERATOR>
   algorand-api=<THE_THIRD_OPERATOR>
   ```

   If an operator expects an API key header, place it after a space with no
   quotes in the config file, e.g. `algorand-api=https://host/path X-API-Key: KEY`.
   Five signers ask each operator about 5,000 times a day.

3. `utils/systemd/ombre-checkpoint-signer@.service` runs them. For example, on
   the server holding signers 0 and 1, after `ombre-checkpoint-signer status`
   finds nothing wrong with any of them:

   ```bash
   sudo systemctl enable --now ombre-checkpoint-signer@0 ombre-checkpoint-signer@1
   ```

   It takes three signers to settle a block. Across four servers (two signers on
   one server and one on each of the other three), losing any single server
   still leaves at least three signers online. If fewer than three are up,
   checkpoints stop and the chain goes on without them. After more than ten hours
   of this the signers do not start again at once:
   [After a long pause](CHECKPOINT_SIGNER.md#after-a-long-pause).

### The launch

Block 1 has to come from somebody. Anybody can build it, because testnet's claims
have no launch secret, but a node takes only the one with the right claims. This
needs the source code, Python 3.15 and an `ombred --testnet` that is connected.
Before the start:

```bash
python3.15 utils/ombre/block1.py synthetic-testnet --out testnet-claims.txt
python3.15 utils/ombre/block1.py mine --network testnet --manifest testnet-claims.txt \
  --daemon 127.0.0.1:29744 --out block1.hex
```

At the start, and then the mining can begin:

```bash
python3.15 utils/ombre/block1.py submit --network testnet --block block1.hex --daemon 127.0.0.1:29744
```
