// Ombre: tests of the rings that wallet2 makes when it spends an output for the second time. Distributed under the
// license in the LICENSE file.
//
// The wallet keeps the ring of every output it has spent in its ring database. When it has to spend the output again,
// because the first transaction failed or a reorganization undid it, it takes the same ring, so that the two rings do
// not tell more than one. The ring is a list of places among all outputs of the chain, and a deep reorganization can
// move an output to another place. Then the known ring does not include the output any more. Upstream's wallet used the
// ring all the same, did not ask the node for the output itself, and gave up ("Daemon response did not include the
// requested real output"), at every new try. Now it makes a new ring.

#include <algorithm>
#include <map>
#include <memory>
#include <numeric>
#include <string>
#include <tuple>
#include <unordered_set>
#include <vector>

#include <boost/filesystem.hpp>

#include "gtest/gtest.h"
#include "cryptonote_basic/cryptonote_format_utils.h"
#include "ringct/rctOps.h"
#include "wallet/wallet2.h"

namespace
{
typedef std::vector<uint64_t> places;
constexpr size_t RING_SIZE = 16;
constexpr size_t REQUESTED = 75;     // how many outputs the wallet asks for, for each ring

// A node's chain with one RingCT output in each block, and what the wallet asked for.
struct node_outputs
{
  uint64_t count;
  std::map<uint64_t, rct::ctkey> outputs;
  places asked;
  uint64_t rules_start = 0;          // the first block of every version of the rules

  const rct::ctkey &at(uint64_t place)
  {
    const auto known = outputs.find(place);
    return known != outputs.end() ? known->second : outputs.emplace(place, rct::ctkey{rct::pkGen(), rct::pkGen()}).first->second;
  }
};

class outputs_client : public net::http::client
{
  node_outputs &node;
  epee::net_utils::http::http_response_info response;

public:
  explicit outputs_client(node_outputs &node) : node(node) {}

  bool invoke(const boost::string_ref uri, const boost::string_ref, const boost::string_ref body,
      std::chrono::milliseconds, const epee::net_utils::http::http_response_info **result,
      const epee::net_utils::http::fields_list &) override
  {
    response.m_response_code = 200;
    if (uri == "/json_rpc") // get_info, or hard_fork_info
      response.m_body = "{\"jsonrpc\": \"2.0\", \"id\": \"0\", \"result\": {\"status\": \"OK\", \"height\": " + std::to_string(node.count)
          + ", \"earliest_height\": " + std::to_string(node.rules_start) + "}}";
    else if (uri == "/get_outs.bin")
    {
      cryptonote::COMMAND_RPC_GET_OUTPUTS_BIN::request request = AUTO_VAL_INIT(request);
      EXPECT_TRUE(epee::serialization::load_t_from_binary(request, std::string(body.data(), body.size())));
      cryptonote::COMMAND_RPC_GET_OUTPUTS_BIN::response outputs = AUTO_VAL_INIT(outputs);
      for (const auto &output : request.outputs)
      {
        node.asked.push_back(output.index);
        const rct::ctkey &keys = node.at(output.index);
        outputs.outs.push_back({rct::rct2pk(keys.dest), keys.mask, true, output.index, crypto::null_hash});
      }
      outputs.status = CORE_RPC_STATUS_OK;
      const auto blob = epee::serialization::store_t_to_binary(outputs);
      response.m_body.assign(reinterpret_cast<const char *>(blob.data()), blob.size());
    }
    else
    {
      ADD_FAILURE() << "the wallet asked for " << std::string(uri.data(), uri.size());
      return false;
    }
    *result = &response;
    return true;
  }
};

class outputs_client_factory : public epee::net_utils::http::http_client_factory
{
  node_outputs &node;

public:
  explicit outputs_client_factory(node_outputs &node) : node(node) {}

  std::unique_ptr<epee::net_utils::http::abstract_http_client> create() override
  {
    return std::unique_ptr<epee::net_utils::http::abstract_http_client>(new outputs_client(node));
  }
};
}

class wallet_accessor_test
{
public:
  // gives the wallet the output at that place of the node's chain
  static void add_output(tools::wallet2 &wallet, node_outputs &node, uint64_t place)
  {
    wallet.m_transfers.emplace_back();
    tools::wallet2::transfer_details &output = wallet.m_transfers.back();
    output.m_amount = 1000 + place;
    output.m_rct = true;
    output.m_mask = rct::skGen();
    output.m_global_output_index = place;
    output.m_key_image = crypto::rand<crypto::key_image>();
    output.m_key_image_known = true;
    rct::ctkey &keys = node.outputs[place];
    keys = {rct::pkGen(), rct::commit(output.m_amount, output.m_mask)};
    output.m_tx.vout.emplace_back();
    cryptonote::set_tx_out(0, rct::rct2pk(keys.dest), false, {}, output.m_tx.vout.back());
  }

  static std::pair<uint64_t, uint64_t> ring_sizes(tools::wallet2 &wallet)
  {
    return {wallet.get_min_ring_size(), wallet.get_max_ring_size()};
  }

  static crypto::key_image key_image(const tools::wallet2 &wallet, size_t output)
  {
    return wallet.m_transfers.at(output).m_key_image;
  }

  // the rings that the wallet makes to spend its first outputs, as places
  static std::vector<places> make_rings(tools::wallet2 &wallet, node_outputs &node, size_t count)
  {
    std::vector<size_t> spent;
    while (spent.size() < count)
      spent.push_back(spent.size());
    std::vector<std::vector<tools::wallet2::get_outs_entry>> outs;
    std::vector<uint64_t> offsets(node.count); // how many outputs there are up to each block
    std::iota(offsets.begin(), offsets.end(), 1);
    std::unordered_set<crypto::public_key> valid_keys;
    node.asked.clear();
    wallet.get_outs(outs, spent, RING_SIZE - 1, offsets, valid_keys);
    EXPECT_EQ(count * REQUESTED, node.asked.size());
    std::vector<places> rings;
    for (const auto &members : outs)
    {
      rings.emplace_back();
      for (const auto &member : members)
      {
        const rct::ctkey &keys = node.at(std::get<0>(member));
        EXPECT_EQ(rct::rct2pk(keys.dest), std::get<1>(member));
        EXPECT_EQ(keys.mask, std::get<2>(member));
        rings.back().push_back(std::get<0>(member));
      }
    }
    return rings;
  }
};

namespace
{
class wallet_rings : public testing::Test
{
protected:
  const boost::filesystem::path folder = boost::filesystem::temp_directory_path() / boost::filesystem::unique_path("ombre-rings-%%%%%%%%");
  node_outputs node{};
  std::unique_ptr<tools::wallet2> wallet;

  // a wallet with the outputs at these places of a chain that has so many blocks
  void open(uint64_t blocks, const places &own)
  {
    node.count = blocks;
    wallet.reset(new tools::wallet2(cryptonote::MAINNET, 1, true,
        std::unique_ptr<epee::net_utils::http::http_client_factory>(new outputs_client_factory(node))));
    wallet->set_offline(true);
    wallet->generate("", "");
    wallet->set_offline(false);
    ASSERT_TRUE(wallet->set_ring_database(folder.string()));
    for (const uint64_t place : own)
      wallet_accessor_test::add_output(*wallet, node, place);
  }

  void know(size_t output, const places &ring)
  {
    ASSERT_EQ(RING_SIZE, ring.size());
    ASSERT_TRUE(wallet->set_ring(wallet_accessor_test::key_image(*wallet, output), ring, false));
  }

  void TearDown() override
  {
    wallet.reset();
    boost::filesystem::remove_all(folder);
  }
};

size_t common(const places &one, const places &other)
{
  places both;
  std::set_intersection(one.begin(), one.end(), other.begin(), other.end(), std::back_inserter(both));
  return both.size();
}
}

// Nothing has moved: the second transaction has the ring of the first one.
TEST_F(wallet_rings, known_ring_is_used_again)
{
  open(3000, {1500});
  const places ring{100, 200, 300, 400, 500, 600, 700, 800, 900, 1000, 1100, 1200, 1300, 1500, 1501, 1502};
  know(0, ring);
  EXPECT_EQ(std::vector<places>{ring}, wallet_accessor_test::make_rings(*wallet, node, 1));
}

// The output was at 1498 when the wallet spent it first, and a reorganization has moved it to 1500.
TEST_F(wallet_rings, known_ring_without_the_output_is_ignored)
{
  open(3000, {1500});
  const places ring{100, 200, 300, 400, 500, 600, 700, 800, 900, 1000, 1100, 1200, 1300, 1498, 1501, 1502};
  know(0, ring);
  const std::vector<places> rings = wallet_accessor_test::make_rings(*wallet, node, 1);
  ASSERT_EQ(1u, rings.size());
  ASSERT_EQ(RING_SIZE, rings[0].size());
  EXPECT_EQ(1, std::count(rings[0].begin(), rings[0].end(), 1500));
  EXPECT_EQ(1, std::count(node.asked.begin(), node.asked.end(), 1500));
  EXPECT_LT(common(ring, rings[0]), RING_SIZE / 2);
}

// One of two outputs was never spent before. The other one still gets its known ring (Monero's fix d3080d789).
TEST_F(wallet_rings, known_ring_beside_an_output_without_one)
{
  open(3000, {1200, 1500});
  const places ring{100, 200, 300, 400, 500, 600, 700, 800, 900, 1000, 1100, 1300, 1400, 1500, 1501, 1502};
  know(1, ring);
  const std::vector<places> rings = wallet_accessor_test::make_rings(*wallet, node, 2);
  ASSERT_EQ(2u, rings.size());
  EXPECT_EQ(RING_SIZE, rings[0].size());
  EXPECT_EQ(1, std::count(rings[0].begin(), rings[0].end(), 1200));
  EXPECT_EQ(ring, rings[1]);
}

// A chain with fewer outputs than the wallet asks for: it asks for all of them. The members of a known ring were asked
// for twice, and from the second output on, the wallet then looked for its own output at the wrong place of the answer.
TEST_F(wallet_rings, known_rings_on_a_young_chain)
{
  open(60, {47, 48, 49});
  std::vector<places> known;
  for (const uint64_t place : {47, 48, 49})
  {
    known.push_back({0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, place});
    know(known.size() - 1, known.back());
  }
  EXPECT_EQ(known, wallet_accessor_test::make_rings(*wallet, node, 3));
  EXPECT_EQ(3, std::count(node.asked.begin(), node.asked.end(), 0));
}

// Ombre's networks have rings of 16 from block 1 on. The wallet used to ask the node since when: a node that answered
// "not yet" got a transaction with fewer decoys, or with none, and so learned which output was spent. The network
// refuses such a transaction, but by then the node has seen it (Monero's fix 42b4437fc). Here, the node says of every
// version that it is far away.
TEST_F(wallet_rings, no_node_can_ask_for_smaller_rings)
{
  node.rules_start = 1000000000;
  for (const auto network : {cryptonote::MAINNET, cryptonote::TESTNET, cryptonote::STAGENET})
  {
    wallet.reset(new tools::wallet2(network, 1, true,
        std::unique_ptr<epee::net_utils::http::http_client_factory>(new outputs_client_factory(node))));
    wallet->set_offline(true);
    wallet->generate("", "");
    wallet->set_offline(false);
    const std::pair<uint64_t, uint64_t> expected{RING_SIZE, RING_SIZE};
    EXPECT_EQ(expected, wallet_accessor_test::ring_sizes(*wallet));
  }
}
