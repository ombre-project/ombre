// Ombre: tests of wallet2's refresh, for two fixes that came without one. Distributed under the license in the LICENSE
// file.
//
// 1. The checkpoints. A wallet restored at a height skips the blocks below it: it asks the node for their hashes only.
// When a checkpoint lies below that height, the wallet starts its chain of hashes at the checkpoint, and skips the
// hashes below it as well. Upstream's wallet put the checkpoint into its chain without asking the node. A node whose
// chain lacks that block, such as one on a private test chain, then shared no block with the wallet but the genesis
// block, which the wallet no longer had; the wallet gave up skipping, and scanned every block from the checkpoint on.
// Now the wallet asks first: it puts the checkpoint before its own history in the request, and starts at it only if the
// node answers from it. Ombre has no checkpoints yet (src/checkpoints/checkpoints.cpp), so the tests add one to the
// wallet.
//
// 2. A sent transaction that fails. When it has not been in the node's pool for 500 seconds, the wallet judges it as
// failed and may spend its inputs again. Another transaction can have spent them by then, sent from a second wallet
// with the same seed, and been mined. The wallet forgot that, and counted the spent outputs as money it still had.
//
// Two more since commit 3.30:
//
// 3. Hashes that start behind the end of the wallet's own chain. The wallet put them at its end all the same, so at
// wrong heights (Monero's fix 0a424db17).
//
// 4. scan_tx. After it, the wallet skips all blocks below the scanned transactions. When a reorganization replaces
// some of these blocks, it has to look at the new ones, or it does not see what they pay (Monero's fix 55e25d29b).

#include <algorithm>
#include <list>
#include <memory>
#include <string>
#include <unordered_map>
#include <vector>

#include "gtest/gtest.h"
#include "string_tools.h"
#include "wallet/wallet2.h"

class wallet_refresh_test
{
public:
  static const tools::hashchain &hashes(const tools::wallet2 &wallet) { return wallet.m_blockchain; }

  static bool add_checkpoint(tools::wallet2 &wallet, uint64_t height, const crypto::hash &hash)
  {
    return wallet.m_checkpoints.add_checkpoint(height, epee::string_tools::pod_to_hex(hash));
  }

  // what wallet2::refresh does first, for a wallet restored at stop_height
  static void skip_to(tools::wallet2 &wallet, uint64_t stop_height)
  {
    std::list<crypto::hash> history;
    wallet.get_short_chain_history(history);
    uint64_t start_height = 0;
    wallet.m_run = true;
    wallet.fast_refresh(stop_height, start_height, history);
  }

  static void append_blocks(tools::wallet2 &wallet, uint64_t up_to)
  {
    while (wallet.m_blockchain.size() < up_to)
      wallet.m_blockchain.push_back(crypto::rand<crypto::hash>());
  }

  static void skip_blocks_below(tools::wallet2 &wallet, uint64_t height) { wallet.m_skip_to_height = height; }

  static void reorganize(tools::wallet2 &wallet, uint64_t height) { wallet.handle_reorg(height, nullptr); }

  static bool skips(const tools::wallet2 &wallet, uint64_t height)
  {
    cryptonote::block block;
    block.timestamp = std::time(nullptr);
    return wallet.should_skip_block(block, height);
  }

  // An output of the wallet's, received in the block at that height. Returns the input that spends it.
  static cryptonote::txin_to_key add_output(tools::wallet2 &wallet, uint64_t amount, uint64_t height)
  {
    cryptonote::txin_to_key input = AUTO_VAL_INIT(input);
    input.k_image = crypto::rand<crypto::key_image>();
    wallet.m_transfers.emplace_back();
    tools::wallet2::transfer_details &output = wallet.m_transfers.back();
    output.m_amount = amount;
    output.m_block_height = height;
    output.m_key_image = input.k_image;
    output.m_key_image_known = true;
    output.m_subaddr_index = {0, 0};
    wallet.m_key_images[input.k_image] = wallet.m_transfers.size() - 1;
    return input;
  }

  static const tools::wallet2::transfer_details &output(const tools::wallet2 &wallet, size_t index)
  {
    return wallet.m_transfers.at(index);
  }

  // what wallet2::commit_tx records once the node has accepted a transaction; this one was sent long ago
  static void sent(tools::wallet2 &wallet, const cryptonote::transaction &tx, uint64_t amount)
  {
    const crypto::hash txid = cryptonote::get_transaction_hash(tx);
    wallet.add_unconfirmed_tx(txid, tx, amount, {}, crypto::null_hash, 0, 0, {0});
    wallet.m_unconfirmed_txs.at(txid).m_sent_time = 0;
    for (const auto &in : tx.vin)
      wallet.set_spent(wallet.m_key_images.at(boost::get<cryptonote::txin_to_key>(in).k_image), 0);
  }

  static bool has_failed(const tools::wallet2 &wallet, const cryptonote::transaction &tx)
  {
    return wallet.m_unconfirmed_txs.at(cryptonote::get_transaction_hash(tx)).m_state
        == tools::wallet2::unconfirmed_transfer_details::failed;
  }

  // the wallet finds a transaction in the block at that height
  static void mined(tools::wallet2 &wallet, const cryptonote::transaction &tx, uint64_t height)
  {
    wallet.process_new_transaction(cryptonote::get_transaction_hash(tx), tx, std::vector<uint64_t>(tx.vout.size()),
        height, 1, 1, false, false, false, {});
  }

  // the end of a refresh in which the node's pool was empty
  static void refreshed_with_empty_pool(tools::wallet2 &wallet)
  {
    std::vector<std::tuple<cryptonote::transaction, crypto::hash, bool>> to_process;
    wallet.update_pool_state_from_pool_data(false, {}, {}, {}, to_process, true);
    EXPECT_TRUE(to_process.empty());
  }
};

namespace
{
constexpr uint64_t CHECKPOINT = 1000, RESTORE_HEIGHT = 1200, CHAIN_HEIGHT = 1300;
constexpr size_t BATCH = 150;        // hashes in one answer: a few answers for 200 blocks, more for 1200

// A node's chain, and what the wallet asked it for.
struct node_chain
{
  std::vector<crypto::hash> hashes;
  std::vector<crypto::hash> first_ids;     // the first hash of each request
  std::vector<uint64_t> starts;            // the height each answer started from
  uint64_t shift = 0;                      // how far from there it says that it started
};

// Answers /gethashes.bin as Blockchain::find_blockchain_supplement does: from the first hash of the request that is in
// the node's chain. The request must end with the genesis block.
class hashes_client : public net::http::client
{
  node_chain &node;
  epee::net_utils::http::http_response_info response;

public:
  explicit hashes_client(node_chain &node) : node(node) {}

  bool invoke(const boost::string_ref uri, const boost::string_ref, const boost::string_ref body,
      std::chrono::milliseconds, const epee::net_utils::http::http_response_info **result,
      const epee::net_utils::http::fields_list &) override
  {
    EXPECT_EQ("/gethashes.bin", std::string(uri.data(), uri.size()));
    cryptonote::COMMAND_RPC_GET_HASHES_FAST::request request = AUTO_VAL_INIT(request);
    EXPECT_TRUE(epee::serialization::load_t_from_binary(request, std::string(body.data(), body.size())));
    if (request.block_ids.empty() || request.block_ids.back() != node.hashes.front())
    {
      ADD_FAILURE() << "the request does not end with the genesis block";
      return false;
    }
    std::unordered_map<crypto::hash, uint64_t> heights;
    for (uint64_t height = 0; height < node.hashes.size(); ++height)
      heights.emplace(node.hashes[height], height);
    const auto known = std::find_if(request.block_ids.begin(), request.block_ids.end(),
        [&heights](const crypto::hash &id) { return heights.count(id) > 0; });

    cryptonote::COMMAND_RPC_GET_HASHES_FAST::response hashes = AUTO_VAL_INIT(hashes);
    hashes.status = CORE_RPC_STATUS_OK;
    hashes.start_height = heights.at(*known);
    hashes.current_height = node.hashes.size();
    const uint64_t end = std::min<uint64_t>(hashes.start_height + BATCH, node.hashes.size());
    hashes.m_block_ids.assign(node.hashes.begin() + hashes.start_height, node.hashes.begin() + end);
    node.first_ids.push_back(request.block_ids.front());
    node.starts.push_back(hashes.start_height);
    hashes.start_height += node.shift;

    const auto blob = epee::serialization::store_t_to_binary(hashes);
    response.m_response_code = 200;
    response.m_body.assign(reinterpret_cast<const char *>(blob.data()), blob.size());
    *result = &response;
    return true;
  }
};

class hashes_client_factory : public epee::net_utils::http::http_client_factory
{
  node_chain &node;

public:
  explicit hashes_client_factory(node_chain &node) : node(node) {}

  std::unique_ptr<epee::net_utils::http::abstract_http_client> create() override
  {
    return std::unique_ptr<epee::net_utils::http::abstract_http_client>(new hashes_client(node));
  }
};

std::unique_ptr<tools::wallet2> make_wallet(node_chain &node)
{
  std::unique_ptr<tools::wallet2> wallet(new tools::wallet2(cryptonote::MAINNET, 1, true,
      std::unique_ptr<epee::net_utils::http::http_client_factory>(new hashes_client_factory(node))));
  wallet->set_offline(true);
  wallet->generate("", "");
  wallet->set_offline(false);
  node.hashes.push_back(wallet_refresh_test::hashes(*wallet).genesis());
  while (node.hashes.size() < CHAIN_HEIGHT)
    node.hashes.push_back(crypto::rand<crypto::hash>());
  return wallet;
}

// The wallet's chain is the node's, from first_height up to the restore height.
void expect_hashes(const tools::wallet2 &wallet, const node_chain &node, uint64_t first_height)
{
  const tools::hashchain &hashes = wallet_refresh_test::hashes(wallet);
  EXPECT_EQ(node.hashes[0], hashes.genesis());
  ASSERT_EQ(first_height, hashes.offset());
  ASSERT_EQ(RESTORE_HEIGHT, hashes.size());
  for (uint64_t height = first_height; height < RESTORE_HEIGHT; ++height)
    ASSERT_EQ(node.hashes[height], hashes[height]) << "at height " << height;
}

// A transaction that spends one output of the wallet's, and pays somebody else.
cryptonote::transaction spend(const cryptonote::txin_to_key &input)
{
  cryptonote::transaction tx;
  tx.version = 2;
  tx.vin.push_back(input);
  tx.extra.resize(32);
  crypto::rand(tx.extra.size(), tx.extra.data());      // for a hash of its own
  return tx;
}
}

TEST(wallet_refresh, node_has_the_checkpoint)
{
  node_chain node;
  const auto wallet = make_wallet(node);
  ASSERT_TRUE(wallet_refresh_test::add_checkpoint(*wallet, CHECKPOINT, node.hashes[CHECKPOINT]));
  wallet_refresh_test::skip_to(*wallet, RESTORE_HEIGHT);
  expect_hashes(*wallet, node, CHECKPOINT);
  // no hash below the checkpoint was asked for
  ASSERT_FALSE(node.starts.empty());
  EXPECT_EQ(node.hashes[CHECKPOINT], node.first_ids.front());
  EXPECT_EQ(CHECKPOINT, *std::min_element(node.starts.begin(), node.starts.end()));
}

TEST(wallet_refresh, node_lacks_the_checkpoint)
{
  node_chain node;
  const auto wallet = make_wallet(node);
  const crypto::hash checkpoint = crypto::rand<crypto::hash>();
  ASSERT_TRUE(wallet_refresh_test::add_checkpoint(*wallet, CHECKPOINT, checkpoint));
  wallet_refresh_test::skip_to(*wallet, RESTORE_HEIGHT);
  expect_hashes(*wallet, node, 0);
  // it was asked about the checkpoint once
  EXPECT_EQ(1, std::count(node.first_ids.begin(), node.first_ids.end(), checkpoint));
}

TEST(wallet_refresh, no_checkpoint)
{
  node_chain node;
  const auto wallet = make_wallet(node);
  wallet_refresh_test::skip_to(*wallet, RESTORE_HEIGHT);
  expect_hashes(*wallet, node, 0);
}

TEST(wallet_refresh, hashes_behind_the_end_are_refused)
{
  node_chain node;
  const auto wallet = make_wallet(node);
  node.shift = 10;
  wallet_refresh_test::skip_to(*wallet, RESTORE_HEIGHT);
  EXPECT_EQ(1, wallet_refresh_test::hashes(*wallet).size());
  EXPECT_EQ(1, node.starts.size());
}

TEST(wallet_refresh, a_reorg_below_the_scanned_height)
{
  tools::wallet2 wallet(cryptonote::MAINNET, 1, true);
  wallet.set_offline(true);
  wallet.generate("", "");
  wallet.set_refresh_from_block_height(0);
  wallet_refresh_test::append_blocks(wallet, 200);
  wallet_refresh_test::skip_blocks_below(wallet, 180);
  EXPECT_TRUE(wallet_refresh_test::skips(wallet, 179));
  EXPECT_FALSE(wallet_refresh_test::skips(wallet, 180));

  // one above the height changes nothing
  wallet_refresh_test::reorganize(wallet, 190);
  EXPECT_TRUE(wallet_refresh_test::skips(wallet, 179));
  wallet_refresh_test::reorganize(wallet, 150);
  EXPECT_TRUE(wallet_refresh_test::skips(wallet, 149));
  EXPECT_FALSE(wallet_refresh_test::skips(wallet, 150));
}

TEST(wallet_refresh, failed_tx_releases_its_inputs)
{
  tools::wallet2 wallet(cryptonote::MAINNET, 1, true);
  const cryptonote::txin_to_key input = wallet_refresh_test::add_output(wallet, 20, 5);
  const cryptonote::transaction lost = spend(input);
  wallet_refresh_test::sent(wallet, lost, 20);
  EXPECT_EQ(0, wallet.balance(0, false));

  wallet_refresh_test::refreshed_with_empty_pool(wallet);
  EXPECT_TRUE(wallet_refresh_test::has_failed(wallet, lost));
  EXPECT_FALSE(wallet_refresh_test::output(wallet, 0).m_spent);
  EXPECT_EQ(20, wallet.balance(0, false));
}

TEST(wallet_refresh, failed_tx_keeps_inputs_that_a_mined_tx_spent)
{
  tools::wallet2 wallet(cryptonote::MAINNET, 1, true);
  const cryptonote::txin_to_key input = wallet_refresh_test::add_output(wallet, 20, 5);
  const cryptonote::transaction lost = spend(input), other = spend(input);
  ASSERT_NE(cryptonote::get_transaction_hash(lost), cryptonote::get_transaction_hash(other));
  wallet_refresh_test::sent(wallet, lost, 20);
  wallet_refresh_test::mined(wallet, other, 100);
  EXPECT_EQ(100, wallet_refresh_test::output(wallet, 0).m_spent_height);

  wallet_refresh_test::refreshed_with_empty_pool(wallet);
  EXPECT_TRUE(wallet_refresh_test::has_failed(wallet, lost));
  EXPECT_TRUE(wallet_refresh_test::output(wallet, 0).m_spent);
  EXPECT_EQ(100, wallet_refresh_test::output(wallet, 0).m_spent_height);
  EXPECT_EQ(0, wallet.balance(0, false));
}
