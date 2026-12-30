# Running a Checkpoint Signer

Five signers agree on a block every five blocks and sign it, and then no node
undoes it any more. [SIGNED_CHECKPOINTS.md](SIGNED_CHECKPOINTS.md) specifies
this. This page is for those five. Nobody else needs `ombre-checkpoint-signer`:
every `ombred` checks the signatures by itself, and never contacts Algorand.

Testnet has had its first list of signers since `v2.0.0-p3`, and one person runs
all five: [TESTNET.md](TESTNET.md). **There is no list for mainnet yet.** A
release will bring it.

## What a signer needs

* A Linux server that is always on, with its own full node. The five signers
  should be at five different providers.
* `ombred` and `ombre-checkpoint-signer` from the same release. Both are in the
  Linux archives. The example configuration and the service files are in `utils`
  of the source code.
* The package `ca-certificates`, because the program checks the certificates of
  the Algorand APIs.
* The APIs of three Algorand nodes, run by **three different operators**. The
  program believes only what two of them say. It asks each one about a thousand
  times a day, so compare that with the limits of a free plan.
* About 65 ALGO a year. A vote costs 0.001 ALGO, and three votes settle a
  height, so the signers take turns. In a list with signers from outside, it
  sometimes takes a fourth vote, and some of the five need up to 85 ALGO.

Everybody can see on Algorand where a signer's ALGO come from. The three
operators see his server's IP address, too.

Some operators and their APIs, as they describe them in December 2026. Try yours
with `status` before you rely on them:

| Operator | `algorand-api=` |
| :--- | :--- |
| [Nodely](https://nodely.io/docs/free/endpoints/), without a key | `https://mainnet-api.4160.nodely.dev` |
| [Tatum](https://tatum.io/chain/algorand) | `https://algorand-mainnet-algod.gateway.tatum.io x-api-key: KEY` |
| [Blockdaemon](https://docs.blockdaemon.com/docs/access-algorand-rpc-via-algod-api.md) | `https://svc.blockdaemon.com/algorand/mainnet/native X-API-Key: KEY` |
| your own `algod` on the same machine | `http://127.0.0.1:8080 X-Algo-API-Token: TOKEN` |

Ombre's testnet and stagenet use Algorand's TestNet. Nodely and Tatum have the
same names there, with `testnet` in place of `mainnet`. AlgoNode is Nodely, so
the two together are one operator.

## Setting it up

1. Put both programs where the service files expect them, and give the signer its
   own user, so that not even `ombred` can read the key:

   ```bash
   sudo install ombred ombre-checkpoint-signer /usr/bin/
   sudo useradd --system --home-dir /var/lib/ombre-signer --create-home --shell /usr/sbin/nologin ombre-signer
   sudo chmod 700 /var/lib/ombre-signer
   ```

2. Make the key. This prints the public key and the Algorand address that
   belong to it:

   ```bash
   sudo -u ombre-signer ombre-checkpoint-signer new-key --key-file /var/lib/ombre-signer/signer.key
   ```

   Whoever has this file can vote and sign as you, so make no copy on another
   machine that is online. Do not import the key into an Algorand wallet, and
   never rekey the account.

3. Send ALGO to the address. 0.1 ALGO must always stay there, and 0.4 ALGO more
   if you create the contract. For Ombre's testnet it takes ALGO of Algorand's
   TestNet, and [their faucet](https://dev.algorand.co/concepts/accounts/funding)
   gives them away.

4. Copy `utils/conf/ombre-checkpoint-signer.conf` to `/etc`, and put your three
   APIs into it. It may hold keys, so only the signer should read it:

   ```bash
   sudo install -o root -g ombre-signer -m 640 utils/conf/ombre-checkpoint-signer.conf /etc/
   ```

5. Start `ombred` with these options besides your own. The last one stands there
   four times, once for the node of each other signer:

   ```text
   checkpoint-signer=1
   keep-alt-blocks=1
   add-priority-node=ADDRESS:19743
   ```

   The signer needs the unrestricted RPC port, which listens on 127.0.0.1 only.
   Never open it to the internet. For everybody else there is
   `--rpc-restricted-bind-port`.

6. Look at everything once. The exit code is 0 if nothing is wrong:

   ```bash
   sudo -u ombre-signer ombre-checkpoint-signer status --config-file /etc/ombre-checkpoint-signer.conf
   ```

7. Install `utils/systemd/ombre-checkpoint-signer.service`, and start it.

Before all this you can try whether the APIs work. `status` names Algorand's
network then, and shows an account with 0.000 ALGO, because the key is new:

```bash
ombre-checkpoint-signer new-key --key-file /tmp/try.key
ombre-checkpoint-signer status --testnet --key-file /tmp/try.key \
  --algorand-api https://testnet-api.4160.nodely.dev \
  --algorand-api https://testnet-api.algonode.xyz \
  --algorand-api https://testnet-api.algonode.network
```

These three belong to one operator, so they are good for a try only.

## The contract

One of the signers creates it, once for each list, when all five public keys are
known. The order of the keys makes the numbers of the signers, 0 to 4:

```bash
sudo -u ombre-signer ombre-checkpoint-signer create-contract --config-file /etc/ombre-checkpoint-signer.conf \
  --signers KEY,KEY,KEY,KEY,KEY
```

If some signers are from [outside](#a-signer-from-outside), it also takes the sum
that each of them holds, in OMB, and their proofs. The others are `exempt`:

```text
--signers KEY/exempt,KEY/exempt,KEY/exempt,KEY/ADDRESS/PROOF,KEY/ADDRESS/PROOF --bond 5000000
```

The contract starts with the first block, or with the last final checkpoint if
there is one. After a theft, `--start-height` names the last good checkpoint
instead. The command prints the line for the signer list, which a release then
brings to all nodes. After that nobody owns the contract, and nobody can change
or delete it.

`src/checkpoint_signer/contract.teal` is its source, and `contract.h` beside it
holds the same program as Algorand runs it. The signers compare it with the
contract on Algorand every time they read it. Anybody else can compare it with
`approval-program` in the answer of any API to `/v2/applications/APP_ID`.

Testnet's contract, `782320480`, is older and stays as it is. Its source is
`contract-1.teal`, and the program knows it by its ID. It has nothing about
signers from outside, and takes the same vote again and again. `status` shows the
version of a contract: [Two contracts](SIGNED_CHECKPOINTS.md#two-contracts).

## A signer from outside

A later list may hold signers who do not belong to the project. Such a signer
shows that he holds a sum in OMB, and his signature counts as long as he does:
[Bonds](SIGNED_CHECKPOINTS.md#bonds). The list names the sum. The coins stay in
his own wallet, and nobody can lock them or take them away. **Everybody can see**
the address of this wallet, the outputs and what they hold, because the proof
stands in the programs.

1. Make a new wallet, and use it for nothing else. Send the sum to its primary
   address in **at most five payments**, better in one. After 600 blocks, about
   ten hours, the outputs are old enough.
2. Make your key with `new-key`, as above. Whoever makes the release needs the
   public key, and tells you the number of the list and the sum.
3. Make the proof in this wallet, here for 5,000,000 OMB and list 2, with your
   public key in place of `KEY`:

   ```text
   get_reserve_proof 5000000 ombre-signer-bond:1:mainnet:2:KEY
   ```

   The message is always `ombre-signer-bond:1:NETWORK:LIST:KEY`, and the network
   is `mainnet`, `stagenet` or `testnet`. The wallet writes the proof into the
   file `ombre_reserve_proof`. Give this file and the address of the wallet to
   whoever makes the release.
4. Then freeze the outputs, so that no payment takes them by mistake.
   `incoming_transfers available verbose` shows their key images:

   ```text
   freeze KEY_IMAGE
   ```

   It has to be in this order, because a proof leaves frozen outputs out.
5. When the list is in force, `status` says
   `Bond of 5000000.000000000 OMB: it counts`.

You can stop at any time: `thaw` the outputs and spend them. From that block on
your signatures do not count, and `status` says
`it does not count, an output is spent`. The others go on without you. There is
no way back into the same list, and the next one needs a new proof.

## What the program says

It logs one line when it votes and one when it signs. A problem is logged when it
begins, every ten minutes while it lasts, and when it is over.

| Message | What it means |
| :--- | :--- |
| `Algorand API …: no answer` | This operator is down, or his certificate is not valid. The other two are enough. |
| `Algorand API …: it belongs to another network` | An address of MainNet in a testnet's configuration, or the other way round. |
| `Fewer than two Algorand APIs show contract …`, `No two Algorand APIs show the same state …` | The signer can do nothing now. The other four can. |
| `Only two Algorand APIs answer, and one is far behind the other …` | One of the two has stopped, or lies. This signer votes again when the third one is back. |
| `Algorand API …: contract … has another program` | The operator lies, or the signer list names a wrong contract. |
| `Algorand API …: for contract …, signer … is exempt from a bond, but not in signer list …` | The same, or the contract was made for another list. With `has a bond`, it is the other way round. |
| `ombred is not synchronized` | It follows decisions, but does not vote. |
| `… which ombred does not have on its main chain yet` | The others have decided on a block that your node does not know. If this lasts, your node is cut off, or the block is held back. |
| `ombred refuses the signers' decision` | Your node is on a wrong chain, or somebody has the keys of three signers. Talk to the others. |
| `This signer's bond does not count, so he does not vote: …` | Only for a signer from outside. An output is spent, or it is not 600 blocks old yet. |
| `… but ombred still has too few signatures that count for it` | Only under a list with bonds: see below. |
| `ombred refuses a chain with more work …` | Somebody mines a chain that goes far back, or your node is on the wrong one. Compare your chain with the others. The signer votes for yours, and three votes decide between the two. |
| `After the long pause since height …` | See below. |
| `This signer does not sign …` | It has signed another block for this height. Talk to the others. |
| `The signers have not decided on any block since height …` | For ten blocks or more, fewer than three have voted for the same block. In a list with bonds it says `and two of these without a bond`: two exempt signers must be among them. Look into the other signers' logs. |
| `Another key signs for the Algorand account …` | Somebody else has your key. |
| `The Algorand account … has …` | Less than 5 ALGO are left, which is about a month. |

If somebody signs with your key, the log of your `ombred` says so:
`CHECKPOINT ALARM: this node's signer has signed block …, but signer … has signed
block … before`, or `signer … has signed two different checkpoints`. The first one
also comes when you run two signers with the same key. Stop the program, and see
[Keys](#keys).

## After a long pause

Nothing has been decided for more than 600 blocks, about ten hours: Algorand was
down, or three signers were. The next decision takes all nodes along, even those
that have refused its chain. So a signer whose `ombred` was off meanwhile must
not vote for whatever chain it has found since.

* If your `ombred` has been running all the time, there is nothing to do.
  `status` says for how long it has followed its chain. After ten hours, the
  signer votes.
* If it has not, the signer waits until the ten hours are over, or for you.
  `status` prints a block of your chain:

  ```text
  If the other signers have the same block there: --confirm-block=123455:HASH
  ```

  Ask them on another way than Ombre's network. If it is the same block, put
  `confirm-block=123455:HASH` into the configuration and start the program again.
  It counts for the next 600 blocks only, so the line may stay there.
* If the others have another block, confirm nothing. Somebody has a false chain.
  Find out who, and let his node change over with `checkpoints.json`:
  [When your node raises the alarm](SIGNED_CHECKPOINTS.md#when-your-node-raises-the-alarm).

## A decision without enough signatures

This is for lists with bonds only. There, `ombred` does not follow the contract,
but three signatures that count. A signer signs a block that his `ombred` has on
its main chain, or one that he has voted for since his program started. So if the
decision is about a fork, and most of the nodes have left the decided block since,
two signatures may be all there are. Then nothing is final any more, and a message
about the decision stays in the logs.

Compare your chains. If the decided block is a good one, the signers whose
`ombred` does not have it write it into `checkpoints.json`:
[When your node raises the alarm](SIGNED_CHECKPOINTS.md#when-your-node-raises-the-alarm).
Their nodes change over, and they sign. If it is a false one, sign nothing: it
takes a new list.

## Keys

* **Stolen, or perhaps stolen:** stop the program and tell the others. With one or
  two stolen keys nothing can be decided against the other signers. It takes a
  new list with new keys all the same. Whoever has the key also has the account on
  Algorand, so send no more ALGO there.
* **Lost:** the other four go on without you. The next list brings a new key.
* **Another server:** stop the program first. Then move `signer.key` and
  `signer.key.signed` together. The second file keeps you from signing two blocks
  for one height.
