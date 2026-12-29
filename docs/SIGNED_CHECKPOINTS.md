# Ombre signed checkpoints: specification

Version 2, 29 December 2026

Every five blocks, five signers agree on one and sign it. With three signatures, no `ombred` undoes it or anything below it: payments are final 6 to 10 minutes after mining. An Algorand contract counts the votes ([315 ALGO a year](https://dev.algorand.co/concepts/transactions/fees/)); Ombre's network carries signatures. Later blocks can be undone; a majority miner can delay checkpoints.

Commits 3.22 to 3.24 brought version 1. Version 2 adds two things: what holds [without checkpoints](#without-checkpoints) and [after a long pause](#after-a-long-pause), both in commit 3.25, and [bonds for outside signers](#bonds-planned). The bonds are planned for commit 3.26, and nothing of them is in the programs yet.

## Voting and signing

- **Round:** it settles H, the highest multiple of 5 with at least five blocks on top of it.
- **Contract:** holds `latest` (height, hash, decision before) and one vote per signer. It starts at height 0 with genesis, a later one at a final checkpoint. No owner, no updates.
- **Vote:** `vote(prev_hash, height, hash)` needs a signer, the hash of `latest` and a greater height. It replaces the signer's earlier vote, so a 2–2 tie ends at H + 5. The next contracts are to refuse a vote that the signer has cast already, so that an API that hides it cannot make him pay twice.
- **Decision:** three equal votes become `latest`, for good, and all votes are cleared.
- **Turns:** signer i (0–4) votes 10 s × ((i + H/5) mod 5) after its `ombred` got block H + 5, unless `latest` has reached H, and only if that `ombred` has `latest` on its main chain.
- **Signer:** one key for both chains, never rekeyed; believes two of three API operators.
- **Node:** runs `--keep-alt-blocks` and stays connected to the other signers' nodes.
- **Follow:** the signer hands each decision to its own `ombred` by `submit_checkpoint`, an RPC that needs `--checkpoint-signer` and an unrestricted port. There it is final or pending (below) at once, but no complete checkpoint: its signatures are still collected.
- **Check:** it signs a decision once that `ombred` has its block and `prev_hash` on the main chain, and never two blocks for one height. The same RPC takes the signature.
- **Body**, 90 bytes, little-endian: `"OMBRNOT1"`, `list` u8, `network` u8 (0 main, 1 test, 2 stage), `height` u64, `hash`, `prev_height` u64, `prev_hash` (the decision before).
- **Record:** the body, a count u8, then signer number u8 and Ed25519 signature for each, ascending. With three valid signatures it is a complete checkpoint.

## Between the nodes

`NOTIFY_CHECKPOINT` (2011, up to 1 kB) carries one record. A node checks it in this order:

1. Wrong format, or the peer's 61st record within a minute: close the connection.
2. `list` not in force at this height, or not above the last complete checkpoint: ignore it.
3. One or two signatures: ignore each that is above the node's tip, below its signer's last height, stored or alarmed before, or its signer's seventh new one within a minute.
4. Invalid signature: block the peer for a day.
5. Above its signer's last height: keep it, and pass on all signatures for this body.
6. At its signer's last height: ignore it, but raise one alarm if the body is another one.

Handshake and 60-second sync state the height of the last complete checkpoint. Whoever has a newer one sends it at once, so new nodes get it right away. A complete one is:

- **final** if its block is on the main chain. No branch without it counts, even after a restart.
- **pending** if the block is not there yet. The node keeps its chain, and switches once the 60-second sync has brought the whole branch and it is valid, even with less work.
- **refused** if its branch lacks the last final one or `prev_hash` at `prev_height` (alarm).
- **none** yet, or `--no-notary`: proof of work, with the limit below. `ombred` never contacts Algorand.

## Without checkpoints

Then the chain with the most work wins, but it does not undo a **firm** block. A block is firm on a node once it has 600 blocks on top and the node has had it on its main chain for ten hours without a break.

- **Refused:** the node keeps its chain and raises an alarm. `refused_height` in `get_info` is the height of the other chain. The node stores its blocks as alternative ones, does not punish the peers that send them, and does not take its height as a target: it stays synchronized, mines and serves wallets.
- **Stronger than the limit**, at any depth: a signed checkpoint, one compiled into `ombred`, and one in `checkpoints.json`.
- **No new consensus rule:** no block becomes invalid, and the nodes send each other nothing new. Those with and without the limit share one network.
- **Why both numbers:** with 600 blocks alone, a new node would be tied to the first chain that somebody shows it. With ten hours alone, few blocks would do whenever they come slowly.
- **Why without a break:** if two chains lead in turns, some nodes would settle on one and some on the other.
- **Firm stays firm** when a chain with fewer blocks and more work takes over. So one switch after the other cannot reach deeper.
- **New nodes** go by the work for ten hours. In an attack that goes back more than 600 blocks they can be on another chain than the others, until a checkpoint decides.

### How a node counts ten hours

- **No dates:** it adds up seconds of the machine's steady clock, at most ten at once. The timestamps of blocks and the date of the machine play no part.
- **Only in touch:** it counts while it is synchronized and has a peer of the public network with nothing left to fetch. In these hours somebody could have shown it more work, and nobody has.
- **Marks:** once a minute it marks the top block with the count. When blocks leave the main chain, their marks go, and the last block that stays keeps its time.
- **Restarts:** `chain_watch.bin`, beside the `lmdb` folder, holds the count, the firm block and the marks of the last ten hours, all with height and hash. It is written every ten minutes, at the end, and when blocks leave the main chain. The time in which the node is off does not count, and a crash costs ten minutes at most.
- **Checked:** the file has a checksum, and the old one stays until the new one is whole. A mark counts only if its block is on the main chain. Without a good file the node counts from 0, and goes by the work for ten hours.

### When your node raises the alarm

`REORGANIZATION ALARM: refused a chain with more work` means that somebody mines another chain that goes far back.

1. If the signers are at work, wait: the next checkpoint decides, and every node follows it.
2. If not, ask others which chain they have: the signers, an exchange, an explorer. `alt_chain_info` in `ombred` lists the other chain with the hash of its last block, and `print_block HEIGHT` shows yours.
3. If yours is the right one, do nothing.
4. If the other one is, stop `ombred`, and write one of its blocks above the fork into `checkpoints.json`, beside the `lmdb` folder. After the start the node changes over, with the next block at the latest:

   ```json
   {"hashlines": [{"height": 123456, "hash": "HASH_OF_THIS_BLOCK"}]}
   ```

A wallet that has seen the old chain stops when more than 100 blocks change. In `ombre-wallet-cli`, `set max-reorg-depth 2000` lets it go on.

## After a long pause

If neither the contract nor `ombred` has a decision among the last 600 blocks, the next one takes all nodes along, even those that have refused its chain. A signer whose `ombred` was off in the meantime could vote for the wrong chain. So he votes only if

- his `ombred` has followed its chain block by block for ten hours, by the same count (`followed_time` in `get_info`). This time begins again when more than 100 blocks come or go at once; or
- his operator has named one of the last 600 blocks with `--confirm-block HEIGHT:HASH`, and `ombred` has it on its main chain. The operators compare it with each other first.

## RPC and Ombre Exchange

`get_info` gets `checkpoint_height` and `checkpoint_hash` of the last final checkpoint, and `checkpoint_pending`, the height of a newer, pending one. `get_checkpoint` adds the `record` and the `app_id`. For the exchange, a lock is final when:

1. its block is at or under `checkpoint_height`; with somebody else's node, the block hashes from there to the checkpoint must link up;
2. three signatures in `record` are valid under the exchange's own copy of the signer list;
3. the contract's `latest`, or the decision before it, is this checkpoint. If not, the node is cut off. This check uses the exchange's proxy and can be switched off.

## Bonds (planned)

An outside signer shows that he holds OMB in outputs that are at least 600 blocks old. Each list names the sum, and the first one 5,000,000. Nobody can take them from him. But from the block in which he spends them, his signatures do not count any more, without a vote and without a release.

- **List:** `number:first_height:app_id:threshold:bond:signer,signer,…`, with the bond in OMB. A signer is `KEY/exempt` or `KEY/ADDRESS/PROOF`. In a list without a bond, like testnet's, all are exempt.
- **At least three exempt signers**, so at most two with a bond. Then no checkpoint is complete without an exempt key, and spent bonds cannot stop the checkpoints.
- **Proof:** a `ReserveProofV2` for up to five outputs of a primary address, with the message `ombre-signer-bond:1:NETWORK:LIST:KEY`. No output and no key image may be in a list twice, because the same coins make a good proof for two signers. `ombred` checks the form when it starts, and the signatures in the proof as soon as it has the outputs.
- **A signature counts**, for a block at height H, if the outputs are from H − 600 or below, hold the bond together, and are not spent in a block up to H. This depends only on the chain up to H, so all nodes find the same.
- **A checkpoint is complete** with three signatures that count. Nodes pass on the others, too, and punish nobody for them.

### Spent up to H, or after it

`spent_keys` says whether the main chain has spent a key image, but not where. No new table is needed:

- **Not spent:** the signature counts. This is the usual case, one lookup for each output.
- **Spent:** `ombred` reads the blocks from the top down to H + 1. If one of them spends it, at H + 2 for example, the signature counts. If none does, it was at H or below, at H − 1 for example, and the signature does not count.
- **Pruned nodes** can do the same. Pruning removes `txs_prunable`, which holds ring signatures and range proofs. The inputs with their key images, the outputs and `spent_keys` stay.
- **Nobody can keep a node busy with it.** It reads only for a checkpoint with three valid signatures above its last final one, and that takes the keys of three signers. It remembers where a key image was spent. 10,000 blocks with one transaction each take 0.04 s. If H is more than 10,000 blocks deep, which is a week, a spent key image counts as spent up to H.
- **Out for good:** when outputs are spent at or below the last final checkpoint, the node ignores this signer's signatures without any reading.

### Judged before the switch

A pending checkpoint is judged when its whole branch is there, before the node switches. So no node ever goes back from a switch because of a bond.

- **What both chains share** is in the database. A key image is spent there if `spent_keys` has it and no block of the main chain above the fork spends it.
- **The branch** is read up to H, for the outputs and for the key images. The transactions of its blocks are in the pool. If the pool has forgotten one, the node fetches these blocks again, as for every switch.
- **Too few signatures count:** the node stays where it is, and remembers this for the block, so the same record costs nothing the next time.
- **One does not block another.** Nobody can judge a checkpoint while its block is missing. So the node keeps the highest pending one of each set of signers. Rule 2 and the handshake go by the last final one.
- **Keys of an old list** are good only below the first height of the next one. The first release after that has the old list's last decision compiled in, and then these keys cannot mislead new nodes either.

### What it means for signers

- `get_checkpoint` says whose signatures count. A signer's program does not vote while his do not. The exchange goes by its own node's word, and with somebody else's node it counts exempt signers only.
- The contract knows nothing of bonds. Three keys can still stop the checkpoints with a wrong decision, whether they count or not, until a release brings a new list.
- Any payment from these outputs ends the bond. So a signer takes a new wallet for them, makes the proof, and then freezes the outputs. Everybody can see the address, the outputs and their sum. The next list needs a new proof.

## Failures and keys

- **Three signers or Algorand down:** the chain runs on, and swaps wait. After 600 blocks, the limit and the rule for a long pause hold.
- **A false branch wins** with two stolen keys and one signer cut off on it: all nodes switch to it, since refusing could end all checkpoints. About ten blocks are undone, but nobody who waited for a checkpoint loses.
- **Decided block held back:** honest signers wait, and nodes stay put until it comes.
- **3 of 5, not 4 of 5:** three stolen keys decide alone, but two dead signers stop no swap.
- **At launch** one person runs all five, at different providers, and `README.md` says so.
- **New keys:** a release adds the next list (number, first height, app ID, threshold, keys) two weeks ahead, or after a theft right behind the last good checkpoint. The old list ends there, and `ombred` drops a stored checkpoint of the old list from that height on.
- **No time lock:** it cannot take the place of a bond, because nodes refuse any `unlock_time`.
