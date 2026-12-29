// Copyright (c) 2026, The Ombre Project
//
// All rights reserved.
//
// Redistribution and use in source and binary forms, with or without modification, are
// permitted provided that the following conditions are met:
//
// 1. Redistributions of source code must retain the above copyright notice, this list of
//    conditions and the following disclaimer.
//
// 2. Redistributions in binary form must reproduce the above copyright notice, this list
//    of conditions and the following disclaimer in the documentation and/or other
//    materials provided with the distribution.
//
// 3. Neither the name of the copyright holder nor the names of its contributors may be
//    used to endorse or promote products derived from this software without specific
//    prior written permission.
//
// THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY
// EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF
// MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL
// THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
// SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO,
// PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
// INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT,
// STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF
// THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
#include "gtest/gtest.h"

#include <functional>
#include <initializer_list>
#include <map>
#include <set>
#include <unordered_map>
#include <utility>
#include <vector>

#include "common/base58.h"
#include "cryptonote_basic/account.h"
#include "cryptonote_basic/cryptonote_basic_impl.h"
#include "cryptonote_basic/cryptonote_format_utils.h"
#include "blockchain_db/testdb.h" // needs the one before
#include "cryptonote_core/signer_bonds.h"
#include "device/device.hpp"
#include "ringct/rctOps.h"
#include "string_tools.h"
#include "../reserve_proof.h"

using namespace cryptonote;
typedef signer_bonds::state state;

namespace
{
  struct payment
  {
    crypto::hash id;
    transaction tx;
  };
  typedef std::vector<std::pair<payment, uint64_t>> outputs; // with the number in the transaction

  // the inputs are all that counts here
  payment make_spend(std::initializer_list<crypto::key_image> images)
  {
    payment one{crypto::rand<crypto::hash>(), {}};
    one.tx.version = 2;
    for (const crypto::key_image &image : images)
    {
      txin_to_key in;
      in.amount = 0;
      in.k_image = image;
      one.tx.vin.push_back(in);
    }
    return one;
  }

  // Somebody with a wallet: what he gets, and the proofs that wallet2 makes for it
  struct owner
  {
    account_base account;
    reserve_proof::address address = reserve_proof::PRIMARY; //!< that he takes for his outputs

    owner() { account.generate(); }

    std::string get_address(network_type nettype = TESTNET) const
    {
      return get_account_address_as_str(nettype, false, account.get_keys().m_account_address);
    }

    // A transaction with one output for each amount. Only the amounts of a block reward are there for everybody to see.
    payment pay(const std::vector<uint64_t> &amounts, uint64_t reward_at = 0, bool additional_keys = false) const
    {
      hw::device &device = hw::get_device("default");
      const account_public_address to = device.get_subaddress(account.get_keys(), address.index);
      payment one;
      one.tx.version = 2;
      one.tx.unlock_time = 0;
      const keypair main_key = keypair::generate(device);
      add_tx_pub_key_to_extra(one.tx, address.index.is_zero() ? main_key.pub : rct::rct2pk(rct::scalarmultKey(rct::pk2rct(to.m_spend_public_key), rct::sk2rct(main_key.sec))));
      if (reward_at)
        one.tx.vin.push_back(txin_gen{reward_at});
      else
        one.tx.rct_signatures.type = rct::RCTTypeBulletproofPlus;

      std::vector<crypto::public_key> additional;
      for (size_t i = 0; i < amounts.size(); ++i)
      {
        const keypair key = additional_keys ? keypair::generate(device) : main_key;
        additional.push_back(key.pub);
        crypto::key_derivation derivation;
        crypto::public_key output_key;
        EXPECT_TRUE(crypto::generate_key_derivation(to.m_view_public_key, key.sec, derivation));
        EXPECT_TRUE(crypto::derive_public_key(derivation, i, to.m_spend_public_key, output_key));
        crypto::view_tag tag;
        crypto::derive_view_tag(derivation, i, tag);
        tx_out out;
        set_tx_out(reward_at ? amounts[i] : 0, output_key, i % 2, tag, out); // both kinds of outputs
        one.tx.vout.push_back(out);
        if (reward_at)
          continue;
        crypto::secret_key secret;
        crypto::derivation_to_scalar(derivation, i, secret);
        rct::ecdhTuple hidden;
        hidden.amount = rct::d2h(amounts[i]);
        rct::ecdhEncode(hidden, rct::sk2rct(secret), true);
        one.tx.rct_signatures.ecdhInfo.push_back(hidden);
        one.tx.rct_signatures.outPk.push_back({rct::pk2rct(output_key), rct::commit(amounts[i], rct::genCommitmentMask(rct::sk2rct(secret)))});
      }
      if (additional_keys)
        add_additional_tx_pub_keys_to_extra(one.tx.extra, additional);
      one.id = reward_at ? get_transaction_hash(one.tx) : crypto::rand<crypto::hash>();
      return one;
    }

    crypto::key_image get_key_image(const payment &one, uint64_t output) const
    {
      return reserve_proof::get_key_image(account.get_keys(), {one.id, one.tx, output}, address);
    }

    std::string prove(const std::string &message, const outputs &all, const std::function<void(std::vector<reserve_proof::entry>&)> &change = {}) const
    {
      std::vector<reserve_proof::output> list;
      for (const auto &one : all)
        list.push_back({one.first.id, one.first.tx, one.second});
      return reserve_proof::make(account.get_keys(), message, list, change, address);
    }
  };

  block make_block(uint64_t height, const std::vector<payment> &payments, const payment *reward = NULL)
  {
    block one;
    one.major_version = one.minor_version = 1;
    one.timestamp = height;
    one.nonce = crypto::rand<uint32_t>(); // no block is there twice
    if (reward)
      one.miner_tx = reward->tx;
    else
    {
      one.miner_tx.version = 2;
      one.miner_tx.unlock_time = 0;
      one.miner_tx.vin.push_back(txin_gen{height});
    }
    for (const payment &payment : payments)
      one.tx_hashes.push_back(payment.id);
    return one;
  }

  // A main chain: what the node's database says about it
  class test_chain: public BaseTestDB
  {
  public:
    mutable size_t reads = 0; //!< of whole blocks

    void add(const std::vector<payment> &payments = {}, const payment *reward = NULL)
    {
      m_blocks.push_back(make_block(m_blocks.size(), payments, reward));
      m_hashes.push_back(get_block_hash(m_blocks.back()));
      for (const payment &one : payments)
        add_transaction(one);
      if (reward)
        add_transaction(*reward);
    }

    void add_empty(size_t count)
    {
      for (; count > 0; --count)
        add();
    }

    void pop()
    {
      const uint64_t height = m_blocks.size() - 1;
      for (auto it = m_transactions.begin(); it != m_transactions.end(); )
        it = it->second.first == height ? m_transactions.erase(it) : std::next(it);
      for (auto it = m_spent.begin(); it != m_spent.end(); )
        it = it->second == height ? m_spent.erase(it) : std::next(it);
      m_blocks.pop_back();
      m_hashes.pop_back();
    }

    uint64_t height() const override { return m_blocks.size(); }
    crypto::hash get_block_hash_from_height(const uint64_t &height) const override { return m_hashes.at(height); }
    block get_block_from_height(const uint64_t &height) const override { ++reads; return m_blocks.at(height); }
    bool tx_exists(const crypto::hash &id, uint64_t &tx_index) const override { return m_transactions.count(id) > 0; }
    uint64_t get_tx_block_height(const crypto::hash &id) const override { return m_transactions.at(id).first; }
    transaction get_pruned_tx(const crypto::hash &id) const override { return m_transactions.at(id).second; }
    bool has_key_image(const crypto::key_image &image) const override { return m_spent.count(image) > 0; }

  private:
    void add_transaction(const payment &one)
    {
      const uint64_t height = m_blocks.size() - 1;
      m_transactions[one.id] = {height, one.tx};
      for (const txin_v &in : one.tx.vin)
        if (in.type() == typeid(txin_to_key) && !m_spent.emplace(boost::get<txin_to_key>(in).k_image, height).second)
          ADD_FAILURE() << "spent twice";
    }

    std::vector<block> m_blocks;
    std::vector<crypto::hash> m_hashes;
    std::map<crypto::hash, std::pair<uint64_t, transaction>> m_transactions;
    std::unordered_map<crypto::key_image, uint64_t> m_spent;
  };

  // The blocks of another chain, from the one after the fork on
  struct test_branch
  {
    uint64_t fork;
    std::vector<block> blocks;
    std::map<crypto::hash, transaction> transactions; //!< that the node has

    explicit test_branch(uint64_t height): fork(height) {}

    void add(const std::vector<payment> &payments = {}, const payment *reward = NULL)
    {
      blocks.push_back(make_block(fork + 1 + blocks.size(), payments, reward));
      for (const payment &one : payments)
        transactions[one.id] = one.tx;
    }

    void add_empty(size_t count)
    {
      for (; count > 0; --count)
        add();
    }
  };

  // Signers 0 to 2 are exempt, and signers 3 and 4 have to hold something. Everybody knows these keys.
  signer_list make_list(uint64_t bond, uint8_t number = 1)
  {
    signer_list list{number, 0, 1000, 3, {}};
    for (const char *key : {"8a88e3dd7409f195fd52db2d3cba5d72ca6709bf1d94121bf3748801b40f6f5c", "8139770ea87d175f56a35466c34c7ecccb8d8a91b4ee37a25df60f5b8fc9b394",
        "ed4928c628d1c2c6eae90338905995612959273a5c63f93636c14614ac8737d1", "ca93ac1705187071d67b83c7ff0efe8108e8ec4530575d7726879333dbdabe7c",
        "6e7a1cdd29b0b78fd13af4c5598feff4ef2a97166e3ca6f2e4fbfccd80505bf1"})
    {
      list.keys.emplace_back();
      EXPECT_TRUE(epee::string_tools::hex_to_pod(key, list.keys.back()));
    }
    list.bond = bond;
    return list;
  }

  struct signer_bonds_test: public ::testing::Test
  {
    test_chain db;
    owner outsider;
    signer_bonds bonds;

    void SetUp() override { db.add(); }

    std::string prove(const outputs &all, const std::function<void(std::vector<reserve_proof::entry>&)> &change = {}) const
    {
      return outsider.prove(signer_bonds::get_message(TESTNET, 1, make_list(1).keys[3]), all, change);
    }

    std::string init(uint64_t least, const std::string &proof)
    {
      signer_list list = make_list(least);
      list.bonds[3] = {outsider.get_address(), proof};
      return init(list);
    }

    std::string init(const signer_list &list)
    {
      std::string error;
      const bool good = bonds.init(TESTNET, {list}, error);
      EXPECT_EQ(good, error.empty());
      return error;
    }

    state get(uint64_t height, uint8_t signer = 3)
    {
      return bonds.get_state(1, signer, {height, db.get_block_hash_from_height(height), {}, {}}, db);
    }

    // at the last block of a branch
    state get(const test_branch &branch, crypto::hash *incomplete = NULL)
    {
      signer_bonds::chain chain{branch.fork + branch.blocks.size(), get_block_hash(branch.blocks.back()), {}, [&branch](const crypto::hash &id, transaction &tx) {
        const auto found = branch.transactions.find(id);
        if (found != branch.transactions.end())
          tx = found->second;
        return found != branch.transactions.end();
      }};
      for (const block &one : branch.blocks)
        chain.branch.push_back(&one);
      return bonds.get_state(1, 3, chain, db, incomplete);
    }
  };
}

TEST_F(signer_bonds_test, counts_from_600_blocks_on_until_an_output_is_spent)
{
  // hidden amounts and visible ones
  const payment first = outsider.pay({1, 3 * COIN, 5}), reward = outsider.pay({4 * COIN}, 11);
  db.add_empty(9);
  db.add({first});
  db.add({}, &reward);
  ASSERT_EQ(init(7 * COIN, prove({{first, 1}, {reward, 0}})), "");
  db.add_empty(599);
  ASSERT_EQ(db.height() - 1, 610u);
  EXPECT_EQ(get(5), state::missing);
  EXPECT_EQ(get(610), state::missing); // the second one has 599 blocks on top
  EXPECT_EQ(get(610, 0), state::good); // an exempt signer
  db.add_empty(89);
  EXPECT_EQ(get(610), state::missing);
  EXPECT_EQ(get(611), state::good);
  EXPECT_EQ(get(699), state::good);

  db.add({make_spend({outsider.get_key_image(first, 0)})}); // not one of the bond
  EXPECT_EQ(get(700), state::good);
  db.add({make_spend({crypto::rand<crypto::key_image>()}), make_spend({crypto::rand<crypto::key_image>(), outsider.get_key_image(reward, 0)})});
  EXPECT_EQ(get(701), state::spent);
  db.add_empty(20);
  for (int round = 0; round < 2; ++round) // the second time without what is known
  {
    EXPECT_EQ(get(721), state::spent);
    EXPECT_EQ(get(702), state::spent);
    EXPECT_EQ(get(701), state::spent);
    EXPECT_EQ(get(700), state::good);
    EXPECT_EQ(get(611), state::good);
    EXPECT_EQ(get(610), state::missing);
    EXPECT_EQ(get(721, 2), state::good);
    ASSERT_EQ(init(7 * COIN, prove({{first, 1}, {reward, 0}})), "");
  }
}

TEST_F(signer_bonds_test, any_order_and_any_change_of_the_chain)
{
  bonds.set_limits(20, 1000);
  const payment one = outsider.pay({1, 2, 3});
  const std::vector<crypto::key_image> images{outsider.get_key_image(one, 0), outsider.get_key_image(one, 1), outsider.get_key_image(one, 2)};
  ASSERT_EQ(init(6, prove({{one, 0}, {one, 1}, {one, 2}})), "");

  std::vector<std::vector<size_t>> spends{{}}; // what each block spends
  size_t good = 0, spent = 0;
  for (int round = 0; round < 6000; ++round)
  {
    const uint32_t dice = crypto::rand<uint32_t>() % 40;
    if (dice == 0) // somebody undoes blocks, but not the outputs
    {
      for (uint32_t count = crypto::rand<uint32_t>() % 12; count > 0 && db.height() > 2; --count)
      {
        db.pop();
        spends.pop_back();
      }
    }
    else if (dice < 12 || db.height() < 2)
    {
      std::set<size_t> left{0, 1, 2};
      for (const auto &block : spends)
        for (const size_t output : block)
          left.erase(output);
      std::vector<payment> payments{make_spend({crypto::rand<crypto::key_image>()})};
      spends.emplace_back();
      if (db.height() == 1)
        payments = {one};
      else
        for (const size_t output : left)
          if (db.height() >= 100 && crypto::rand<uint32_t>() % 100 == 0)
          {
            payments.push_back(make_spend({images[output]}));
            spends.back().push_back(output);
          }
      db.add(payments);
    }

    const uint64_t height = crypto::rand<uint64_t>() % db.height();
    bool is_spent = false;
    for (uint64_t at = 0; at <= height; ++at)
      is_spent = is_spent || !spends[at].empty();
    const state expected = height < 21 ? state::missing : is_spent ? state::spent : state::good;
    ASSERT_EQ(get(height), expected) << "height " << height << " of " << db.height() - 1;
    good += expected == state::good;
    spent += expected == state::spent;
  }
  EXPECT_GT(good, 100u);
  EXPECT_GT(spent, 100u);
}

TEST_F(signer_bonds_test, any_branch)
{
  // The same with branches, which leave the main chain anywhere. The outputs may be on each of them, at any height, or on none.
  struct plain_block
  {
    bool pays;
    std::vector<size_t> spends;
  };
  constexpr uint64_t AGE = 10;
  bonds.set_limits(AGE, 100000);
  const payment one = outsider.pay({1, 2, 3});
  const std::vector<crypto::key_image> images{outsider.get_key_image(one, 0), outsider.get_key_image(one, 1), outsider.get_key_image(one, 2)};
  ASSERT_EQ(init(6, prove({{one, 0}, {one, 1}, {one, 2}})), "");

  // what may come next on a chain
  const auto make_next = [&](const std::vector<plain_block> &chain, std::vector<payment> &payments) {
    bool paid = false;
    std::set<size_t> left{0, 1, 2};
    for (const plain_block &block : chain)
    {
      paid = paid || block.pays;
      for (const size_t output : block.spends)
        left.erase(output);
    }
    plain_block next{!paid && crypto::rand<uint32_t>() % 4 == 0, {}};
    payments = {make_spend({crypto::rand<crypto::key_image>()})};
    if (next.pays)
      payments.push_back(one);
    for (const size_t output : left)
    {
      if (!paid || crypto::rand<uint32_t>() % 100 != 0)
        continue;
      next.spends.push_back(output);
      payments.push_back(make_spend({images[output]}));
    }
    return next;
  };
  const auto expect = [](const std::vector<plain_block> &chain, uint64_t height) {
    uint64_t paid = 0;
    bool is_spent = false;
    for (uint64_t at = 1; at <= height; ++at)
    {
      paid = chain[at].pays ? at : paid;
      is_spent = is_spent || !chain[at].spends.empty();
    }
    return paid == 0 || paid + AGE > height ? state::missing : is_spent ? state::spent : state::good;
  };

  std::map<state, size_t> found;
  std::vector<plain_block> main_chain{{false, {}}};
  std::vector<payment> payments;
  for (int round = 0; round < 4000; ++round)
  {
    if (crypto::rand<uint32_t>() % 8 == 0 || db.height() > 100)
      for (uint32_t count = crypto::rand<uint32_t>() % 100; count > 0 && db.height() > 1; --count)
      {
        db.pop();
        main_chain.pop_back();
      }
    for (uint32_t count = crypto::rand<uint32_t>() % 20; count > 0; --count)
    {
      main_chain.push_back(make_next(main_chain, payments));
      db.add(payments);
    }
    const uint64_t height = crypto::rand<uint64_t>() % db.height();
    ASSERT_EQ(get(height), expect(main_chain, height)) << "height " << height << " of " << db.height() - 1;

    test_branch branch(crypto::rand<uint64_t>() % db.height());
    std::vector<plain_block> chain(main_chain.begin(), main_chain.begin() + branch.fork + 1);
    for (uint32_t count = 1 + crypto::rand<uint32_t>() % 30; count > 0; --count)
    {
      chain.push_back(make_next(chain, payments));
      branch.add(payments);
    }
    const state expected = expect(chain, chain.size() - 1);
    ASSERT_EQ(get(branch), expected) << "a branch from " << branch.fork << " to " << chain.size() - 1 << ", main chain up to " << db.height() - 1;
    ++found[expected];
  }
  for (const state expected : {state::good, state::missing, state::spent})
    EXPECT_GT(found[expected], 100u) << (int)expected;
}

TEST_F(signer_bonds_test, reads_no_more_than_it_must)
{
  bonds.set_limits(5, 100);
  const payment one = outsider.pay({1}), other = outsider.pay({1});
  db.add({one, other});
  signer_list list = make_list(1);
  std::string error;
  for (const uint8_t signer : {3, 4})
    list.bonds[signer] = {outsider.get_address(), outsider.prove(signer_bonds::get_message(TESTNET, 1, list.keys[signer]), {{signer == 3 ? one : other, 0}})};
  ASSERT_TRUE(bonds.init(TESTNET, {list}, error)) << error;
  db.add_empty(48);
  db.add({make_spend({outsider.get_key_image(one, 0)})}); // block 50
  db.add_empty(100);
  ASSERT_EQ(db.height() - 1, 150u);

  // nobody has spent it, so there is nothing to read
  EXPECT_EQ(get(150, 4), state::good);
  EXPECT_EQ(db.reads, 0u);
  // on top there is nothing to read either
  EXPECT_EQ(get(150), state::spent);
  EXPECT_EQ(db.reads, 0u);
  EXPECT_EQ(get(140), state::spent);
  EXPECT_EQ(db.reads, 10u);
  EXPECT_EQ(get(145), state::spent); // known by now, as is all above 140
  EXPECT_EQ(get(140), state::spent);
  EXPECT_EQ(db.reads, 10u);
  EXPECT_EQ(get(50), state::spent);
  EXPECT_EQ(db.reads, 100u);
  db.add();
  EXPECT_EQ(get(51), state::spent);
  EXPECT_EQ(db.reads, 100u);
  EXPECT_EQ(get(100), state::spent);
  EXPECT_EQ(db.reads, 100u);

  // 101 blocks are too deep to look, which says nothing about this block
  EXPECT_EQ(get(50), state::spent);  // known
  EXPECT_EQ(get(49), state::deep);
  db.pop();
  db.pop();
  EXPECT_EQ(get(49), state::good);
  EXPECT_EQ(db.reads, 101u);
  EXPECT_EQ(get(48), state::deep);
  db.pop();
  EXPECT_EQ(get(48), state::good);
  EXPECT_EQ(db.reads, 101u);         // and once found, the place is known for all heights
  // if nobody has spent it, there is no depth
  EXPECT_EQ(get(6, 4), state::good);
  EXPECT_EQ(db.reads, 101u);
}

TEST_F(signer_bonds_test, a_branch_has_its_own_spends)
{
  bonds.set_limits(5, 30);
  const payment one = outsider.pay({1});
  const crypto::key_image image = outsider.get_key_image(one, 0);
  db.add({one});
  ASSERT_EQ(init(1, prove({{one, 0}})), "");
  db.add_empty(18);
  db.add({make_spend({image})}); // block 20
  db.add_empty(10);
  ASSERT_EQ(db.height() - 1, 30u);

  // it forks off below the spend, or right there
  for (const uint64_t fork : {15, 19, 20, 25})
  {
    test_branch branch(fork);
    for (int i = 0; i < 15; ++i)
    {
      branch.add({make_spend({crypto::rand<crypto::key_image>()})});
      EXPECT_EQ(get(branch), fork < 20 ? state::good : state::spent) << fork << " " << i;
    }
  }

  // the branch spends it itself: up to there it counts
  test_branch branch(10);
  branch.add_empty(3);
  EXPECT_EQ(get(branch), state::good);
  branch.add({make_spend({crypto::rand<crypto::key_image>()}), make_spend({image, crypto::rand<crypto::key_image>()})});
  EXPECT_EQ(get(branch), state::spent);
  branch.add_empty(2);
  EXPECT_EQ(get(branch), state::spent);

  // the same block, once the main chain holds it: nothing has changed
  EXPECT_EQ(get(19), state::good);
  EXPECT_EQ(get(20), state::spent);

  // the limit goes by the block where the chains part: from there on, all blocks of the main chain are to be read
  db.add_empty(10);
  test_branch at_the_limit(10), too_deep(9);
  at_the_limit.add_empty(20);
  too_deep.add_empty(20);
  EXPECT_EQ(get(at_the_limit), state::good);
  EXPECT_EQ(get(too_deep), state::deep);
  db.pop();
  EXPECT_EQ(get(too_deep), state::good);
}

TEST_F(signer_bonds_test, a_branch_has_its_own_outputs)
{
  bonds.set_limits(5, 1000);
  const payment one = outsider.pay({1}), reward = outsider.pay({1}, 12);
  db.add_empty(20);
  ASSERT_EQ(init(2, prove({{one, 0}, {reward, 0}})), "");
  EXPECT_EQ(get(20), state::missing);

  // on the branch only: a transaction in block 11, and the reward of block 12
  test_branch branch(10);
  branch.add({make_spend({crypto::rand<crypto::key_image>()}), one});
  branch.add({}, &reward);
  branch.add_empty(4);
  EXPECT_EQ(get(branch), state::missing); // block 16
  branch.add();
  EXPECT_EQ(get(branch), state::good);
  EXPECT_EQ(get(20), state::missing);
  // another branch without them
  test_branch other(10);
  other.add_empty(20);
  EXPECT_EQ(get(other), state::missing);

  // on the main chain only, and there above the fork
  db.add({one, reward}); // block 21
  db.add_empty(10);
  EXPECT_EQ(get(25), state::missing);
  EXPECT_EQ(get(26), state::good);
  test_branch without(20);
  without.add_empty(20);
  EXPECT_EQ(get(without), state::missing);
  // on both, with another height on each
  test_branch later(15);
  later.add_empty(9);
  later.add({one, reward}); // block 25
  later.add_empty(4);
  EXPECT_EQ(get(later), state::missing);
  later.add();
  EXPECT_EQ(get(later), state::good);
  // below the fork, the main chain's own height counts
  test_branch above(22);
  above.add_empty(3);
  EXPECT_EQ(get(above), state::missing);
  above.add();
  EXPECT_EQ(get(above), state::good);
}

TEST_F(signer_bonds_test, a_branch_without_all_its_transactions)
{
  bonds.set_limits(5, 1000);
  const payment one = outsider.pay({1}), other = make_spend({crypto::rand<crypto::key_image>()}), spend = make_spend({outsider.get_key_image(one, 0)});
  db.add_empty(10);
  ASSERT_EQ(init(1, prove({{one, 0}})), "");

  test_branch branch(10);
  branch.add({one});
  branch.add({other});
  branch.add_empty(5);
  const test_branch whole = branch;
  crypto::hash incomplete = crypto::null_hash;

  // the output itself is not there, and later it is
  branch.transactions.erase(one.id);
  EXPECT_EQ(get(branch, &incomplete), state::unknown);
  EXPECT_EQ(incomplete, get_block_hash(branch.blocks[0]));
  EXPECT_EQ(get(branch), state::unknown);

  // any other one may spend it
  branch = whole;
  branch.transactions.erase(other.id);
  EXPECT_EQ(get(branch, &incomplete), state::unknown);
  EXPECT_EQ(incomplete, get_block_hash(branch.blocks[1]));

  incomplete = crypto::null_hash;
  EXPECT_EQ(get(whole, &incomplete), state::good);
  EXPECT_EQ(incomplete, crypto::null_hash);
  EXPECT_EQ(get(branch), state::good); // known by now

  branch = whole;
  branch.add({spend});
  branch.transactions.erase(spend.id);
  EXPECT_EQ(get(branch, &incomplete), state::unknown);
  EXPECT_EQ(incomplete, get_block_hash(branch.blocks[7]));
  branch.transactions[spend.id] = spend.tx;
  EXPECT_EQ(get(branch), state::spent);
}

TEST_F(signer_bonds_test, proofs_that_do_not_even_need_the_outputs)
{
  const payment one = outsider.pay(std::vector<uint64_t>(6, 1));
  const signer_list list = make_list(1);
  const auto message = [&list](uint8_t signer) { return signer_bonds::get_message(TESTNET, 1, list.keys[signer]); };
  const std::string good = outsider.prove(message(3), {{one, 0}});
  EXPECT_EQ(message(3), "ombre-signer-bond:1:testnet:1:ca93ac1705187071d67b83c7ff0efe8108e8ec4530575d7726879333dbdabe7c");
  EXPECT_EQ(signer_bonds::get_message(MAINNET, 12, list.keys[0]), "ombre-signer-bond:1:mainnet:12:8a88e3dd7409f195fd52db2d3cba5d72ca6709bf1d94121bf3748801b40f6f5c");
  EXPECT_EQ(signer_bonds::get_message(STAGENET, 1, list.keys[0]).substr(0, 30), "ombre-signer-bond:1:stagenet:1");
  EXPECT_EQ(signer_bonds::get_message(FAKECHAIN, 1, list.keys[0]).substr(0, 31), "ombre-signer-bond:1:fakechain:1");
  EXPECT_EQ(init(1, good), "");
  EXPECT_EQ(init(1, outsider.prove(message(3), {{one, 0}, {one, 1}, {one, 2}, {one, 3}, {one, 4}})), "");

  // for another signer, list or network, or for no signer at all
  const std::string prefix = "signer 3 of list 1: ", other_message = prefix + "the proof is not for this address alone, or not for the message " + message(3);
  for (const std::string &text : {message(4), signer_bonds::get_message(TESTNET, 2, list.keys[3]), signer_bonds::get_message(MAINNET, 1, list.keys[3]), std::string()})
    EXPECT_EQ(init(1, outsider.prove(text, {{one, 0}})), other_message) << text;
  // somebody else's
  signer_list changed = list;
  changed.bonds[3] = {owner().get_address(), good};
  EXPECT_EQ(init(changed), other_message);

  // what is no address of this kind
  const account_public_address &address = outsider.account.get_keys().m_account_address;
  for (const std::string &text : {std::string(), std::string("exempt"), outsider.get_address(MAINNET), get_account_address_as_str(TESTNET, true, address),
      get_account_integrated_address_as_str(TESTNET, address, crypto::null_hash8)})
  {
    changed.bonds[3] = {text, good};
    EXPECT_EQ(init(changed), prefix + "it takes a primary address of this network") << text;
  }

  // what is no proof
  for (const std::string &text : {std::string(), std::string("ReserveProofV"), "ReserveProofV1" + good.substr(14), good.substr(1), good + "0"})
    EXPECT_EQ(init(1, text), prefix + "this is no ReserveProofV2") << text;
  const std::string number = prefix + "the proof must be for one to 5 outputs";
  std::string blob;
  ASSERT_TRUE(tools::base58::decode(good.substr(14), blob));
  for (const std::string &text : {std::string(), std::string(1, '\0'), blob.substr(0, blob.size() - 1), std::string("\xff\xff\xff\xff\xff\xff\xff\xff\x01"), std::string(500, '\x05')})
    EXPECT_EQ(init(1, "ReserveProofV2" + tools::base58::encode(text)), number);
  EXPECT_EQ(init(1, outsider.prove(message(3), {})), number);
  EXPECT_EQ(init(1, outsider.prove(message(3), {{one, 0}, {one, 1}, {one, 2}, {one, 3}, {one, 4}, {one, 5}})), number);
  for (const uint8_t byte : {0, 1})
  {
    // no point of the curve, and one of small order
    const auto change = [byte](std::vector<reserve_proof::entry> &entries) { memset(&entries[0].key_image, 0, 32); entries[0].key_image.data[0] = byte; };
    EXPECT_EQ(init(1, outsider.prove(message(3), {{one, 0}}, change)), prefix + "a key image is not valid") << (int)byte;
  }

  // the same coins twice, for one signer or for two
  EXPECT_EQ(init(1, outsider.prove(message(3), {{one, 0}, {one, 0}})), prefix + "an output is there twice");
  changed.bonds[3] = {outsider.get_address(), good};
  changed.bonds[4] = {outsider.get_address(), outsider.prove(message(4), {{one, 1}, {one, 0}})};
  EXPECT_EQ(init(changed), "signer 4 of list 1: an output is there twice");
  // with another name for the output, the key image is still the same
  const auto rename = [](std::vector<reserve_proof::entry> &entries) { entries[0].index_in_tx = 7; };
  changed.bonds[4] = {outsider.get_address(), outsider.prove(message(4), {{one, 0}}, rename)};
  EXPECT_EQ(init(changed), "signer 4 of list 1: an output is there twice");
  changed.bonds[4] = {outsider.get_address(), outsider.prove(message(4), {{one, 1}})};
  EXPECT_EQ(init(changed), "");

  // but the next list may have the same ones, with new proofs
  signer_list next = make_list(1, 2);
  next.first_height = 100;
  next.bonds[3] = {outsider.get_address(), outsider.prove(signer_bonds::get_message(TESTNET, 2, list.keys[3]), {{one, 0}})};
  std::string error;
  EXPECT_TRUE(bonds.init(TESTNET, {changed, next}, error)) << error;
  next.bonds[3] = changed.bonds[3];
  EXPECT_FALSE(bonds.init(TESTNET, {changed, next}, error));
  EXPECT_EQ(error.find("signer 3 of list 2: the proof is not for"), 0u) << error;

  // any byte of it that is another one: it is either wrong now, or when the outputs are there
  bonds.set_limits(1, 1000);
  db.add({one});
  db.add_empty(5);
  for (size_t at = 0; at < blob.size(); ++at)
  {
    if (at == 1)
      continue; // the format of the entry, which nobody looks at
    std::string other = blob;
    other[at] ^= 1 << crypto::rand<uint32_t>() % 8;
    const bool possible = init(1, "ReserveProofV2" + tools::base58::encode(other)).empty();
    EXPECT_FALSE(possible && get(5) == state::good) << at;
  }
  EXPECT_EQ(init(1, good), "");
  EXPECT_EQ(get(5), state::good);
}

TEST_F(signer_bonds_test, proofs_that_the_outputs_show_to_be_wrong)
{
  bonds.set_limits(1, 1000);
  const owner other;
  const payment one = outsider.pay({5, 6, 7}), more_keys = outsider.pay({8, 9}, 0, true), not_his = other.pay({100});
  payment wrong_amount = outsider.pay({10}), no_key = outsider.pay({10});
  wrong_amount.tx.rct_signatures.outPk[0].mask = rct::commit(11, rct::identity()); // he says that it holds something else
  db.add({one, more_keys, not_his, wrong_amount});
  db.add_empty(5);
  const auto look = [this](uint64_t least, const std::string &proof) {
    EXPECT_EQ(init(least, proof), "");
    const state found = get(5);
    EXPECT_EQ(get(4), found);
    return found;
  };

  // the sum
  EXPECT_EQ(look(18, prove({{one, 0}, {one, 1}, {one, 2}})), state::good);
  EXPECT_EQ(look(19, prove({{one, 0}, {one, 1}, {one, 2}})), state::wrong);
  EXPECT_EQ(look(7, prove({{one, 2}})), state::good);
  EXPECT_EQ(look(8, prove({{one, 2}})), state::wrong);
  EXPECT_EQ(look(1, prove({{wrong_amount, 0}})), state::wrong);
  EXPECT_EQ(look(1, prove({{wrong_amount, 0}, {one, 0}})), state::good); // it just does not add anything
  EXPECT_EQ(look(6, prove({{wrong_amount, 0}, {one, 0}})), state::wrong);
  // a transaction that has a key for each output
  EXPECT_EQ(look(17, prove({{more_keys, 1}, {more_keys, 0}})), state::good);
  EXPECT_EQ(look(18, prove({{more_keys, 1}, {more_keys, 0}})), state::wrong);

  // whoever signs himself can write what he wants, but it does not fit
  // Avoid lambdas directly inside EXPECT_EQ() because bundled gtest uses sizeof() (illegal before C++20).
  const auto check_with = [&](state expected, const std::function<void(std::vector<reserve_proof::entry>&)> &change) {
    EXPECT_EQ(look(1, prove({{one, 0}, {one, 1}}, change)), expected);
  };
  check_with(state::good, [](std::vector<reserve_proof::entry> &entries) {});
  check_with(state::wrong, [](std::vector<reserve_proof::entry> &entries) { std::swap(entries[0].index_in_tx, entries[1].index_in_tx); });
  check_with(state::wrong, [](std::vector<reserve_proof::entry> &entries) { std::swap(entries[0].key_image, entries[1].key_image); });
  check_with(state::wrong, [](std::vector<reserve_proof::entry> &entries) { entries[1].index_in_tx = 2; });
  check_with(state::wrong, [](std::vector<reserve_proof::entry> &entries) { entries[1].index_in_tx = 3; });                // there are three
  check_with(state::wrong, [](std::vector<reserve_proof::entry> &entries) { entries[1].index_in_tx = uint64_t(-1); });
  check_with(state::wrong, [&](std::vector<reserve_proof::entry> &entries) { entries[1].key_image = outsider.get_key_image(one, 2); });
  check_with(state::wrong, [&](std::vector<reserve_proof::entry> &entries) { entries[1].txid = not_his.id; entries[1].index_in_tx = 0; });
  check_with(state::missing, [&](std::vector<reserve_proof::entry> &entries) { entries[1].txid = crypto::rand<crypto::hash>(); });
  // the key image of an output that he has spent already, so that nobody sees it
  const payment spent = outsider.pay({5});
  db.add({spent});
  db.add({make_spend({outsider.get_key_image(spent, 0)})});
  db.add_empty(5);
  EXPECT_EQ(look(1, prove({{one, 0}})), state::good);
  const std::string forged = prove({{spent, 0}}, [&](std::vector<reserve_proof::entry> &entries) { entries[0].key_image = outsider.get_key_image(one, 0); });
  EXPECT_EQ(init(1, forged), "");
  EXPECT_EQ(get(12), state::wrong);
}

TEST_F(signer_bonds_test, outputs_of_a_subaddress)
{
  // The list names an address, and these outputs belong to another one of the same wallet. Nobody could see that.
  bonds.set_limits(1, 1000);
  outsider.address.index = {0, 1};
  const payment one = outsider.pay({5}), reward = outsider.pay({5}, 1);
  db.add({one}, &reward);
  db.add_empty(5);
  for (const payment &from : {one, reward})
  {
    outsider.address.named = true;
    EXPECT_EQ(init(5, prove({{from, 0}})).find("signer 3 of list 1: the proof is not for this address alone"), 0u);
    outsider.address.named = false;
    EXPECT_EQ(init(5, prove({{from, 0}})), "");
    EXPECT_EQ(get(5), state::wrong);
  }
}

TEST_F(signer_bonds_test, one_block_at_a_time)
{
  // 12,000 blocks, and somebody asks for all of them. What is known does not grow without end, and stays right.
  bonds.set_limits(5, 20000);
  const payment one = outsider.pay({1});
  db.add({one});
  ASSERT_EQ(init(1, prove({{one, 0}})), "");
  db.add_empty(8000);
  db.add({make_spend({outsider.get_key_image(one, 0)})}); // block 8002
  db.add_empty(4000);
  for (int round = 0; round < 2; ++round)
    for (uint64_t height = 6; height < db.height(); ++height)
      ASSERT_EQ(get(height), height < 8002 ? state::good : state::spent) << height;
  EXPECT_EQ(db.reads, 4000u + 1);
}
