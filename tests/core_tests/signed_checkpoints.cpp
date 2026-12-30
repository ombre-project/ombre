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

#include <algorithm>
#include <thread>
#include <boost/uuid/nil_generator.hpp>
#include <sodium/crypto_sign.h>

#include "chaingen.h"
#include "signed_checkpoints.h"
#include "../reserve_proof.h"

using namespace cryptonote;
typedef signed_checkpoints::verdict verdict;

// Everybody knows these keys: the seed of the signer with this number is one byte, 32 times.
static std::pair<signer_key, std::array<uint8_t, crypto_sign_SECRETKEYBYTES>> make_signer_keys(uint8_t number)
{
  std::array<uint8_t, crypto_sign_SEEDBYTES> seed;
  seed.fill(number + 1);
  std::pair<signer_key, std::array<uint8_t, crypto_sign_SECRETKEYBYTES>> keys;
  crypto_sign_seed_keypair(keys.first.data(), keys.second.data(), seed.data());
  return keys;
}

std::vector<block> signed_checkpoint_base::add_blocks(std::vector<test_event_entry>& events, test_generator& generator, const account_base& miner, const block& prev, size_t count)
{
  std::vector<block> blocks{prev};
  for (size_t i = 0; i < count; ++i)
  {
    blocks.emplace_back();
    generator.construct_block(blocks.back(), blocks[i], miner);
    events.push_back(blocks.back());
  }
  return blocks;
}

bool signed_checkpoint_base::add_bad_block(std::vector<test_event_entry>& events, test_generator& generator, const account_base& miner_account, const block& prev)
{
  MAKE_MINER_TX_MANUALLY(miner_tx, prev);
  miner_tx.vout[0].amount *= 2;
  block bad;
  generator.construct_block_manually(bad, prev, miner_account, test_generator::bf_miner_tx, 0, 0, 0, crypto::hash(), 0, miner_tx);
  events.push_back(bad);
  return true;
}

std::vector<block> signed_checkpoint_base::get_blocks(const std::vector<test_event_entry>& events)
{
  std::vector<block> blocks;
  for (const test_event_entry& event : events)
    if (event.type() == typeid(block))
      blocks.push_back(boost::get<block>(event));
  return blocks;
}

signed_checkpoint signed_checkpoint_base::make_checkpoint(const block& b, const block& prev)
{
  return {1, FAKECHAIN, get_block_height(b), get_block_hash(b), get_block_height(prev), get_block_hash(prev)};
}

bool signed_checkpoint_base::set_limit(core& c, uint64_t seconds)
{
  c.get_blockchain_storage().get_watch().set_limit(5, seconds);
  c.watch_chain(true);
  return true;
}

bool signed_checkpoint_base::set_signers(core& c, const std::vector<test_event_entry>& events, bool two_from_outside)
{
  DEFINE_TESTS_ERROR_CONTEXT("signed_checkpoint_base::set_signers");
  const account_keys& keys = boost::get<account_base>(events[1]).get_keys();
  signer_list list{1, 0, 1000, 3, {}};
  for (uint8_t number = 0; number < 5; ++number)
    list.keys.push_back(make_signer_keys(number).first);
  for (uint8_t number = 3; number < (two_from_outside ? 5 : 4); ++number)
  {
    const transaction reward = get_blocks(events)[number - 2].miner_tx;
    const size_t last = reward.vout.size() - 1; // the biggest one
    if (number == 3)
      list.bond = reward.vout[last].amount;
    CHECK_EQ(list.bond, reward.vout[last].amount);
    list.bonds[number] = {get_account_address_as_str(FAKECHAIN, false, keys.m_account_address),
        reserve_proof::make(keys, signer_bonds::get_message(FAKECHAIN, 1, list.keys[number]), {{get_transaction_hash(reward), reward, last}})};
  }
  std::string error;
  const bool good = c.get_blockchain_storage().init_signers(FAKECHAIN, {list}, error);
  CHECK_AND_ASSERT_MES(good, false, "the signer list is not possible: " << error);
  c.get_blockchain_storage().get_bonds().set_limits(2, 1000);
  return true;
}

static std::string make_record(const signed_checkpoint& checkpoint, std::initializer_list<uint8_t> signers)
{
  checkpoint_record record{checkpoint, {}};
  const std::string message = checkpoint.to_blob();
  for (const uint8_t number : signers)
    crypto_sign_detached(record.signatures[number].data(), NULL, reinterpret_cast<const unsigned char*>(message.data()), message.size(), make_signer_keys(number).second.data());
  return record.to_blob();
}

verdict signed_checkpoint_base::sign(core& c, const signed_checkpoint& checkpoint, std::initializer_list<uint8_t> signers)
{
  std::string reason;
  boost::uuids::uuid peer = boost::uuids::nil_uuid();
  peer.data[0] = 1;
  return c.handle_checkpoint(make_record(checkpoint, signers), peer, reason);
}

transaction signed_checkpoint_base::spend(const std::vector<test_event_entry>& events, const account_base& outsider, const account_base& to, const block& head)
{
  // the default fee of these tests is more than one block reward
  const uint64_t fee = COIN;
  transaction tx;
  construct_tx_to_key(events, tx, head, outsider, to, get_outs_money_amount(get_blocks(events)[1].miner_tx) - fee, fee, 0);
  return tx;
}

bool signed_checkpoint_base::forget_transactions(core& c)
{
  DEFINE_TESTS_ERROR_CONTEXT("signed_checkpoint_base::forget_transactions");
  std::vector<crypto::hash> ids;
  c.get_pool_transaction_hashes(ids, true);
  CHECK_TEST_CONDITION(!ids.empty());
  c.get_blockchain_storage().flush_txes_from_pool(ids);
  CHECK_EQ(0, c.get_pool_transactions_count(true));
  return true;
}

bool signed_checkpoint_base::check(core& c, const block& top, uint64_t final_height, uint64_t pending_height, size_t alternative_blocks, uint64_t refused_height)
{
  DEFINE_TESTS_ERROR_CONTEXT("signed_checkpoint_base::check");
  boost::optional<signed_checkpoint> last_final, pending;
  c.get_blockchain_storage().get_followed_checkpoints(last_final, pending);
  CHECK_EQ(get_block_height(top), c.get_current_blockchain_height() - 1);
  CHECK_EQ(get_block_hash(top), c.get_tail_id());
  CHECK_EQ(final_height, (last_final ? last_final->height : 0));
  CHECK_EQ(final_height, c.get_final_checkpoint_height());
  CHECK_EQ(pending_height, (pending ? pending->height : 0));
  CHECK_EQ(alternative_blocks, c.get_alternative_blocks_count());
  CHECK_EQ(refused_height, c.get_blockchain_storage().get_refused_height());
  return true;
}

//-----------------------------------------------------------------------------------------------------
signed_checkpoint_final::signed_checkpoint_final()
{
  REGISTER_CALLBACK_METHOD(signed_checkpoint_final, sign);
  REGISTER_CALLBACK_METHOD(signed_checkpoint_final, check_not_switched);
  REGISTER_CALLBACK_METHOD(signed_checkpoint_final, check_switched);
  REGISTER_CALLBACK_METHOD(signed_checkpoint_final, check_not_switched_again);
}

bool signed_checkpoint_final::generate(std::vector<test_event_entry>& events) const
{
  // number of the block, height in brackets where it differs:
  //   0 - 1 - ... - 5 - 6 - 7* - 8 - 9 - 10
  //                 |        \ 22(8) - 23 - 24 - 25(11)
  //                 | \ 14(6) - 15 - ... - 21(13)
  //                  \ 11(6) - 12 - 13(8) | then 26(9) - ... - 30(13)
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, genesis, 10);
  const std::vector<block> known = add_blocks(events, generator, miner, main_chain[5], 3);
  DO_CALLBACK(events, "sign");
  add_blocks(events, generator, miner, main_chain[5], 8);
  DO_CALLBACK(events, "check_not_switched");
  add_blocks(events, generator, miner, main_chain[7], 4);
  DO_CALLBACK(events, "check_switched");
  add_blocks(events, generator, miner, known[3], 5);
  DO_CALLBACK(events, "check_not_switched_again");
  return true;
}

bool signed_checkpoint_final::sign(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("signed_checkpoint_final::sign");
  const std::vector<block> blocks = get_blocks(events);
  CHECK_TEST_CONDITION(check(c, blocks[10], 0, 0, 3));
  CHECK_TEST_CONDITION(checkpoint_state::final == c.follow_signed_checkpoint(make_checkpoint(blocks[7], blocks[0])));
  return check(c, blocks[10], 7, 0, 3);
}

bool signed_checkpoint_final::check_not_switched(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  // the new chain has more work than ours, but its first blocks are under the checkpoint, so it was not taken in at all
  return check(c, get_blocks(events)[10], 7, 0, 3);
}

bool signed_checkpoint_final::check_switched(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  // the one that branches off at the checkpoint has more work, too, and wins
  return check(c, get_blocks(events)[25], 7, 0, 3 + 3);
}

bool signed_checkpoint_final::check_not_switched_again(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  // The first blocks of this chain were known before the checkpoint, so it may grow, and has more work than ours in the
  // end. It does not matter.
  return check(c, get_blocks(events)[25], 7, 0, 3 + 3 + 5);
}

//-----------------------------------------------------------------------------------------------------
signed_checkpoint_pending::signed_checkpoint_pending()
{
  REGISTER_CALLBACK_METHOD(signed_checkpoint_pending, sign);
  REGISTER_CALLBACK_METHOD(signed_checkpoint_pending, check_not_switched);
  REGISTER_CALLBACK_METHOD(signed_checkpoint_pending, check_switched);
  REGISTER_CALLBACK_METHOD(signed_checkpoint_pending, check_extended);
}

bool signed_checkpoint_pending::generate(std::vector<test_event_entry>& events) const
{
  //   0 - 1 - ... - 5 - 6 - ... - 10 - 13(11)
  //                  \ 11(6) - 12(7) - 14(8)* - 15(9)
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, genesis, 10);
  DO_CALLBACK(events, "sign");
  const std::vector<block> branch = add_blocks(events, generator, miner, main_chain[5], 2);
  add_blocks(events, generator, miner, main_chain[10], 1);
  DO_CALLBACK(events, "check_not_switched");
  const std::vector<block> signed_block = add_blocks(events, generator, miner, branch[2], 1);
  DO_CALLBACK(events, "check_switched");
  add_blocks(events, generator, miner, signed_block[1], 1);
  DO_CALLBACK(events, "check_extended");
  return true;
}

bool signed_checkpoint_pending::sign(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("signed_checkpoint_pending::sign");
  const std::vector<block> blocks = get_blocks(events);
  CHECK_TEST_CONDITION(checkpoint_state::pending == c.follow_signed_checkpoint(make_checkpoint(blocks[14], blocks[5])));
  // an older one does not replace it, and is not refused either
  CHECK_TEST_CONDITION(checkpoint_state::pending == c.follow_signed_checkpoint(make_checkpoint(blocks[12], blocks[5])));
  return check(c, blocks[10], 0, 8, 0);
}

bool signed_checkpoint_pending::check_not_switched(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  // our chain goes on, even past the height of the checkpoint
  return check(c, get_blocks(events)[13], 0, 8, 2);
}

bool signed_checkpoint_pending::check_switched(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  // from height 11 back to 8. The blocks that were undone are not even alternative ones any more.
  return check(c, get_blocks(events)[14], 8, 0, 0);
}

bool signed_checkpoint_pending::check_extended(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  return check(c, get_blocks(events)[15], 8, 0, 0);
}

//-----------------------------------------------------------------------------------------------------
signed_checkpoint_known_branch::signed_checkpoint_known_branch()
{
  REGISTER_CALLBACK_METHOD(signed_checkpoint_known_branch, sign);
}

bool signed_checkpoint_known_branch::generate(std::vector<test_event_entry>& events) const
{
  //   0 - 1 - ... - 5 - 6 - ... - 12
  //                  \ 13(6) - 14(7)* - 15(8) - 16(9)
  //                          |       \ 17(8) - 18(9) - 19(10) - 20(11), whose miner takes too much
  //                           \ 21(7) - 22 - ... - 25(11)
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, genesis, 12);
  const std::vector<block> branch = add_blocks(events, generator, miner, main_chain[5], 4);
  add_bad_block(events, generator, miner, add_blocks(events, generator, miner, branch[2], 3)[3]);
  add_blocks(events, generator, miner, branch[1], 5);
  DO_CALLBACK(events, "sign");
  return true;
}

bool signed_checkpoint_known_branch::sign(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("signed_checkpoint_known_branch::sign");
  const std::vector<block> blocks = get_blocks(events);
  CHECK_TEST_CONDITION(check(c, blocks[12], 0, 0, 13));
  // The heaviest valid chain that holds the block wins at once, although the main chain has more work. The one from 21 to 25
  // has more work than this one, but not the block.
  CHECK_TEST_CONDITION(checkpoint_state::final == c.follow_signed_checkpoint(make_checkpoint(blocks[14], blocks[5])));
  return check(c, blocks[19], 7, 0, 2 + 5);
}

//-----------------------------------------------------------------------------------------------------
signed_checkpoint_refused::signed_checkpoint_refused()
{
  REGISTER_CALLBACK_METHOD(signed_checkpoint_refused, sign);
  REGISTER_CALLBACK_METHOD(signed_checkpoint_refused, check_not_switched);
}

bool signed_checkpoint_refused::generate(std::vector<test_event_entry>& events) const
{
  //   0 - 1 - ... - 5 - 6* - ... - 10
  //                  \ 11(6) - 12(7) - 13(8) | then 14(9) - ... - 17(12)
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, genesis, 10);
  const std::vector<block> branch = add_blocks(events, generator, miner, main_chain[5], 3);
  DO_CALLBACK(events, "sign");
  add_blocks(events, generator, miner, branch[3], 4);
  DO_CALLBACK(events, "check_not_switched");
  return true;
}

bool signed_checkpoint_refused::sign(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("signed_checkpoint_refused::sign");
  const std::vector<block> blocks = get_blocks(events);
  const auto follow = [&](const block& b, const block& prev) { return c.follow_signed_checkpoint(make_checkpoint(b, prev)); };

  // on the main chain, but the block that it names as the one before is not
  CHECK_TEST_CONDITION(checkpoint_state::refused == follow(blocks[8], blocks[11]));
  CHECK_TEST_CONDITION(check(c, blocks[10], 0, 0, 3));
  // on the branch, with one before that is on the main chain only
  CHECK_TEST_CONDITION(checkpoint_state::refused == follow(blocks[13], blocks[7]));
  CHECK_TEST_CONDITION(check(c, blocks[10], 0, 0, 3));

  CHECK_TEST_CONDITION(checkpoint_state::final == follow(blocks[6], blocks[0]));
  // another block at the same height, and one under it
  CHECK_TEST_CONDITION(checkpoint_state::refused == follow(blocks[11], blocks[5]));
  signed_checkpoint unknown = make_checkpoint(blocks[4], blocks[3]);
  unknown.hash.data[0] ^= 1;
  CHECK_TEST_CONDITION(checkpoint_state::refused == c.follow_signed_checkpoint(unknown));
  // the branch lacks the final one, whether it says so itself or not
  CHECK_TEST_CONDITION(checkpoint_state::refused == follow(blocks[13], blocks[11]));
  CHECK_TEST_CONDITION(checkpoint_state::refused == follow(blocks[13], blocks[5]));
  // nobody has seen the block, but the one before contradicts the final one
  unknown = make_checkpoint(blocks[13], blocks[11]);
  unknown.hash.data[0] ^= 1;
  CHECK_TEST_CONDITION(checkpoint_state::refused == c.follow_signed_checkpoint(unknown));
  CHECK_TEST_CONDITION(check(c, blocks[10], 6, 0, 3));

  // an older one on the main chain is as good as final, and changes nothing
  CHECK_TEST_CONDITION(checkpoint_state::final == follow(blocks[4], blocks[2]));
  CHECK_TEST_CONDITION(checkpoint_state::final == follow(blocks[6], blocks[0]));
  CHECK_TEST_CONDITION(check(c, blocks[10], 6, 0, 3));

  // here nothing contradicts the final one yet; it turns out when the block comes
  CHECK_TEST_CONDITION(checkpoint_state::pending == follow(blocks[16], blocks[6]));
  CHECK_TEST_CONDITION(check(c, blocks[10], 6, 11, 3));

  // the next good one is not held up by all this
  CHECK_TEST_CONDITION(checkpoint_state::final == follow(blocks[9], blocks[6]));
  return check(c, blocks[10], 9, 11, 3);
}

bool signed_checkpoint_refused::check_not_switched(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  // block 14 at height 9 is not above the final one any more, so it was ignored, and those after it have no parent
  return check(c, get_blocks(events)[10], 9, 11, 3);
}

//-----------------------------------------------------------------------------------------------------
signed_checkpoint_invalid_branch::signed_checkpoint_invalid_branch()
{
  REGISTER_CALLBACK_METHOD(signed_checkpoint_invalid_branch, sign);
  REGISTER_CALLBACK_METHOD(signed_checkpoint_invalid_branch, check_not_switched);
  REGISTER_CALLBACK_METHOD(signed_checkpoint_invalid_branch, check_still_works);
}

bool signed_checkpoint_invalid_branch::generate(std::vector<test_event_entry>& events) const
{
  //   0 - 1 - ... - 5 - 6 - ... - 10 | then 14(11)
  //                  \ 11(6) - 12(7), whose miner takes too much - 13(8)*
  //                          \ 15(7) - 16(8) - 17(9)**
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, genesis, 10);
  const std::vector<block> branch = add_blocks(events, generator, miner, main_chain[5], 1);
  add_bad_block(events, generator, miner, branch[1]);
  const block bad = boost::get<block>(events.back());
  DO_CALLBACK(events, "sign");
  add_blocks(events, generator, miner, bad, 1);
  add_blocks(events, generator, miner, main_chain[10], 1);
  DO_CALLBACK(events, "check_not_switched");
  add_blocks(events, generator, miner, branch[1], 3);
  DO_CALLBACK(events, "check_still_works");
  return true;
}

bool signed_checkpoint_invalid_branch::sign(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("signed_checkpoint_invalid_branch::sign");
  const std::vector<block> blocks = get_blocks(events);
  CHECK_TEST_CONDITION(check(c, blocks[10], 0, 0, 2));
  CHECK_TEST_CONDITION(checkpoint_state::pending == c.follow_signed_checkpoint(make_checkpoint(blocks[13], blocks[5])));
  return check(c, blocks[10], 0, 8, 2);
}

bool signed_checkpoint_invalid_branch::check_not_switched(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  // The node has tried, and found that the branch is not valid. Its own chain is back, and goes on. Only the first block
  // of the branch is still there.
  return check(c, get_blocks(events)[14], 0, 8, 1);
}

bool signed_checkpoint_invalid_branch::check_still_works(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("signed_checkpoint_invalid_branch::check_still_works");
  const std::vector<block> blocks = get_blocks(events);
  CHECK_TEST_CONDITION(check(c, blocks[14], 0, 8, 4));
  // the next checkpoint is not held up by one that nobody can follow
  CHECK_TEST_CONDITION(checkpoint_state::final == c.follow_signed_checkpoint(make_checkpoint(blocks[17], blocks[5])));
  return check(c, blocks[17], 9, 0, 0);
}

//-----------------------------------------------------------------------------------------------------
signed_checkpoint_no_gap::signed_checkpoint_no_gap()
{
  REGISTER_CALLBACK_METHOD(signed_checkpoint_no_gap, sign);
}

bool signed_checkpoint_no_gap::generate(std::vector<test_event_entry>& events) const
{
  //   0 - 1 - ... - 5 - 6 - ... - 15
  //                  \ 16(6) - 17(7), whose miner takes too much - 18(8) - 19(9)* - 20 - 21(11)
  //                          |                                           \ 22(9) - 23(10)
  //                           \ 24(7) - 25(8)
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, genesis, 15);
  const std::vector<block> branch = add_blocks(events, generator, miner, main_chain[5], 1);
  add_bad_block(events, generator, miner, branch[1]);
  const std::vector<block> bad = add_blocks(events, generator, miner, boost::get<block>(events.back()), 4);
  add_blocks(events, generator, miner, bad[1], 2);
  add_blocks(events, generator, miner, branch[1], 2);
  DO_CALLBACK(events, "sign");
  return true;
}

bool signed_checkpoint_no_gap::sign(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("signed_checkpoint_no_gap::sign");
  const std::vector<block> blocks = get_blocks(events);
  CHECK_TEST_CONDITION(check(c, blocks[15], 0, 0, 10));
  CHECK_TEST_CONDITION(checkpoint_state::pending == c.follow_signed_checkpoint(make_checkpoint(blocks[19], blocks[5])));
  // blocks 16, 24 and 25 are left
  CHECK_TEST_CONDITION(check(c, blocks[15], 0, 9, 3));
  for (const size_t number : {16, 24, 25})
    CHECK_TEST_CONDITION(c.have_block(get_block_hash(blocks[number])));
  return true;
}

//-----------------------------------------------------------------------------------------------------
signed_checkpoint_popped::signed_checkpoint_popped()
{
  REGISTER_CALLBACK_METHOD(signed_checkpoint_popped, sign_and_pop);
  REGISTER_CALLBACK_METHOD(signed_checkpoint_popped, check_other_chain);
  REGISTER_CALLBACK_METHOD(signed_checkpoint_popped, check_back);
}

bool signed_checkpoint_popped::generate(std::vector<test_event_entry>& events) const
{
  //   0 - 1 - ... - 5 - 6 - 7 - 8* - 9 - 10 | down to 5, then 11(6) - ... - 17(12), then 6 to 9 again
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, genesis, 10);
  DO_CALLBACK(events, "sign_and_pop");
  add_blocks(events, generator, miner, main_chain[5], 7);
  DO_CALLBACK(events, "check_other_chain");
  for (size_t i = 6; i < 10; ++i)
    events.push_back(main_chain[i]);
  DO_CALLBACK(events, "check_back");
  return true;
}

bool signed_checkpoint_popped::sign_and_pop(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("signed_checkpoint_popped::sign_and_pop");
  const std::vector<block> blocks = get_blocks(events);
  CHECK_TEST_CONDITION(checkpoint_state::final == c.follow_signed_checkpoint(make_checkpoint(blocks[8], blocks[0])));
  CHECK_TEST_CONDITION(check(c, blocks[10], 8, 0, 0));
  c.get_blockchain_storage().pop_blocks(2);
  CHECK_TEST_CONDITION(check(c, blocks[8], 8, 0, 0));
  c.get_blockchain_storage().pop_blocks(3);
  return check(c, blocks[5], 0, 8, 0);
}

bool signed_checkpoint_popped::check_other_chain(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  return check(c, get_blocks(events)[17], 0, 8, 0);
}

bool signed_checkpoint_popped::check_back(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  return check(c, get_blocks(events)[9], 8, 0, 0);
}

//-----------------------------------------------------------------------------------------------------
reorg_limit_work::reorg_limit_work()
{
  REGISTER_CALLBACK_METHOD(reorg_limit_work, begin);
  REGISTER_CALLBACK_METHOD(reorg_limit_work, check_switched);
  REGISTER_CALLBACK_METHOD(reorg_limit_work, check_refused);
  REGISTER_CALLBACK_METHOD(reorg_limit_work, check_goes_on);
}

bool reorg_limit_work::generate(std::vector<test_event_entry>& events) const
{
  //   0 - 1 - ... - 5 - 6 - ... - 10
  //                 |\ 11(6) - ... - 16(11) | then 25(12) - 26(13) - 27(14)
  //                  \ 17(6) - ... - 24(13)
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, genesis, 10);
  DO_CALLBACK(events, "begin");
  const std::vector<block> branch = add_blocks(events, generator, miner, main_chain[5], 6);
  DO_CALLBACK(events, "check_switched");
  add_blocks(events, generator, miner, main_chain[5], 8);
  DO_CALLBACK(events, "check_refused");
  add_blocks(events, generator, miner, branch[6], 3);
  DO_CALLBACK(events, "check_goes_on");
  return true;
}

bool reorg_limit_work::begin(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  return set_limit(c, 0) && check(c, get_blocks(events)[10], 0, 0, 0);
}

bool reorg_limit_work::check_switched(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  c.watch_chain(true);
  return check(c, get_blocks(events)[16], 0, 0, 5);
}

bool reorg_limit_work::check_refused(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  // from the same block, but now this would be the sixth one
  return check(c, get_blocks(events)[16], 0, 0, 5 + 8, 13);
}

bool reorg_limit_work::check_goes_on(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  // our chain has more work again
  return check(c, get_blocks(events)[27], 0, 0, 5 + 8);
}

//-----------------------------------------------------------------------------------------------------
reorg_limit_checkpoint::reorg_limit_checkpoint()
{
  REGISTER_CALLBACK_METHOD(reorg_limit_checkpoint, begin);
  REGISTER_CALLBACK_METHOD(reorg_limit_checkpoint, sign);
  REGISTER_CALLBACK_METHOD(reorg_limit_checkpoint, sign_next);
  REGISTER_CALLBACK_METHOD(reorg_limit_checkpoint, check_switched_again);
}

bool reorg_limit_checkpoint::generate(std::vector<test_event_entry>& events) const
{
  //   0 - 1 - 2 - ... - 12
  //        \ 13(2) - ... - 20(9)* - 21 - ... - 25(14) | then 26(15) - ... - 28(17)
  //                             \ 29(10) - 30(11)*
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, genesis, 12);
  DO_CALLBACK(events, "begin");
  const std::vector<block> branch = add_blocks(events, generator, miner, main_chain[1], 13);
  DO_CALLBACK(events, "sign");
  add_blocks(events, generator, miner, branch[13], 3);
  DO_CALLBACK(events, "sign_next");
  add_blocks(events, generator, miner, branch[8], 2);
  DO_CALLBACK(events, "check_switched_again");
  return true;
}

bool reorg_limit_checkpoint::begin(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  return set_limit(c, 0) && check(c, get_blocks(events)[12], 0, 0, 0);
}

bool reorg_limit_checkpoint::sign(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("reorg_limit_checkpoint::sign");
  const std::vector<block> blocks = get_blocks(events);
  CHECK_TEST_CONDITION(check(c, blocks[12], 0, 0, 13, 14));
  CHECK_TEST_CONDITION(checkpoint_state::final == c.follow_signed_checkpoint(make_checkpoint(blocks[20], blocks[1])));
  return check(c, blocks[25], 9, 0, 0);
}

bool reorg_limit_checkpoint::sign_next(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("reorg_limit_checkpoint::sign_next");
  const std::vector<block> blocks = get_blocks(events);
  c.watch_chain(true);
  CHECK_TEST_CONDITION(checkpoint_state::pending == c.follow_signed_checkpoint(make_checkpoint(blocks[30], blocks[20])));
  return check(c, blocks[28], 9, 11, 0);
}

bool reorg_limit_checkpoint::check_switched_again(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  // eight blocks are gone, and two have come instead
  return check(c, get_blocks(events)[30], 11, 0, 0);
}

//-----------------------------------------------------------------------------------------------------
reorg_limit_fixed_checkpoint::reorg_limit_fixed_checkpoint()
{
  REGISTER_CALLBACK_METHOD(reorg_limit_fixed_checkpoint, begin);
  REGISTER_CALLBACK_METHOD(reorg_limit_fixed_checkpoint, read_file);
  REGISTER_CALLBACK_METHOD(reorg_limit_fixed_checkpoint, check_switched);
}

bool reorg_limit_fixed_checkpoint::generate(std::vector<test_event_entry>& events) const
{
  //   0 - 1 - 2 - 3 - ... - 12
  //            \ 13(3) - 14 - 15 - 16(6)* - 17 - 18(8)* - ... - 24(14) | then 25(15)
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, genesis, 12);
  DO_CALLBACK(events, "begin");
  const std::vector<block> branch = add_blocks(events, generator, miner, main_chain[2], 12);
  DO_CALLBACK(events, "read_file");
  add_blocks(events, generator, miner, branch[12], 1);
  DO_CALLBACK(events, "check_switched");
  return true;
}

bool reorg_limit_fixed_checkpoint::begin(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  return set_limit(c, 0) && check(c, get_blocks(events)[12], 0, 0, 0);
}

bool reorg_limit_fixed_checkpoint::read_file(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("reorg_limit_fixed_checkpoint::read_file");
  const std::vector<block> blocks = get_blocks(events);
  CHECK_TEST_CONDITION(check(c, blocks[12], 0, 0, 12, 14));
  checkpoints points;
  for (const block &b : {blocks[16], blocks[18]})
    CHECK_TEST_CONDITION(points.add_checkpoint(get_block_height(b), epee::string_tools::pod_to_hex(get_block_hash(b))));
  Blockchain &chain = c.get_blockchain_storage();
  chain.set_checkpoints(checkpoints(points));
  chain.check_against_checkpoints(points, true);
  // Both are under the top block, and the first one takes the chain back beyond the second
  return check(c, blocks[3], 0, 0, 12, 14);
}

bool reorg_limit_fixed_checkpoint::check_switched(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  return check(c, get_blocks(events)[25], 0, 0, 0);
}

//-----------------------------------------------------------------------------------------------------
reorg_limit_young_node::reorg_limit_young_node()
{
  REGISTER_CALLBACK_METHOD(reorg_limit_young_node, begin);
  REGISTER_CALLBACK_METHOD(reorg_limit_young_node, check_switched);
}

bool reorg_limit_young_node::generate(std::vector<test_event_entry>& events) const
{
  //   0 - 1 - 2 - ... - 10
  //        \ 11(2) - ... - 20(11)
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, genesis, 10);
  DO_CALLBACK(events, "begin");
  add_blocks(events, generator, miner, main_chain[1], 10);
  DO_CALLBACK(events, "check_switched");
  return true;
}

bool reorg_limit_young_node::begin(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  return set_limit(c, 3600) && check(c, get_blocks(events)[10], 0, 0, 0);
}

bool reorg_limit_young_node::check_switched(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  return check(c, get_blocks(events)[20], 0, 0, 9);
}

//-----------------------------------------------------------------------------------------------------
reorg_limit_after_a_switch::reorg_limit_after_a_switch()
{
  REGISTER_CALLBACK_METHOD(reorg_limit_after_a_switch, begin);
  REGISTER_CALLBACK_METHOD(reorg_limit_after_a_switch, look);
  REGISTER_CALLBACK_METHOD(reorg_limit_after_a_switch, check_refused);
}

bool reorg_limit_after_a_switch::generate(std::vector<test_event_entry>& events) const
{
  //   0 - 1 - ... - 7 - 8 - 9 - 10
  //                 |    \ 11(9) - ... - 17(15)
  //                  \ 18(8) - ... - 26(16)
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, genesis, 10);
  DO_CALLBACK(events, "begin");
  add_blocks(events, generator, miner, main_chain[8], 7);
  DO_CALLBACK(events, "look");
  add_blocks(events, generator, miner, main_chain[7], 9);
  DO_CALLBACK(events, "check_refused");
  return true;
}

bool reorg_limit_after_a_switch::begin(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  // the first ten blocks have been there for two seconds
  set_limit(c, 2);
  std::this_thread::sleep_for(std::chrono::milliseconds(2100));
  c.watch_chain(true);
  return check(c, get_blocks(events)[10], 0, 0, 0);
}

bool reorg_limit_after_a_switch::look(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  c.watch_chain(true);
  return check(c, get_blocks(events)[17], 0, 0, 2);
}

bool reorg_limit_after_a_switch::check_refused(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  // Block 8 has the new ones on top, and it is as old as before. So it stays.
  return check(c, get_blocks(events)[17], 0, 0, 2 + 9, 16);
}

//-----------------------------------------------------------------------------------------------------
reorg_limit_after_a_pop::reorg_limit_after_a_pop()
{
  REGISTER_CALLBACK_METHOD(reorg_limit_after_a_pop, begin_and_pop);
  REGISTER_CALLBACK_METHOD(reorg_limit_after_a_pop, look);
  REGISTER_CALLBACK_METHOD(reorg_limit_after_a_pop, check_refused);
}

bool reorg_limit_after_a_pop::generate(std::vector<test_event_entry>& events) const
{
  //   0 - 1 - ... - 7 - 8 - 9 - 10 | down to 8, then 11(9) - ... - 17(15)
  //                  \ 18(8) - ... - 26(16)
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, genesis, 10);
  DO_CALLBACK(events, "begin_and_pop");
  add_blocks(events, generator, miner, main_chain[8], 7);
  DO_CALLBACK(events, "look");
  add_blocks(events, generator, miner, main_chain[7], 9);
  DO_CALLBACK(events, "check_refused");
  return true;
}

bool reorg_limit_after_a_pop::begin_and_pop(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  set_limit(c, 2);
  std::this_thread::sleep_for(std::chrono::milliseconds(2100));
  c.watch_chain(true);
  c.get_blockchain_storage().pop_blocks(2);
  return check(c, get_blocks(events)[8], 0, 0, 0);
}

bool reorg_limit_after_a_pop::look(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  c.watch_chain(true);
  return check(c, get_blocks(events)[17], 0, 0, 0);
}

bool reorg_limit_after_a_pop::check_refused(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  return check(c, get_blocks(events)[17], 0, 0, 9, 16);
}

//-----------------------------------------------------------------------------------------------------
reorg_limit_invalid_branch::reorg_limit_invalid_branch()
{
  REGISTER_CALLBACK_METHOD(reorg_limit_invalid_branch, begin);
  REGISTER_CALLBACK_METHOD(reorg_limit_invalid_branch, check_not_switched);
  REGISTER_CALLBACK_METHOD(reorg_limit_invalid_branch, check_refused);
}

bool reorg_limit_invalid_branch::generate(std::vector<test_event_entry>& events) const
{
  //   0 - ... - 3 - 4 - 5 - 6 - ... - 10
  //              \         \ 11(6) - ... - 15(10) - 16(11), whose miner takes too much
  //               \ 17(4) - ... - 24(11)
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, genesis, 10);
  DO_CALLBACK(events, "begin");
  add_bad_block(events, generator, miner, add_blocks(events, generator, miner, main_chain[5], 5)[5]);
  DO_CALLBACK(events, "check_not_switched");
  add_blocks(events, generator, miner, main_chain[3], 8);
  DO_CALLBACK(events, "check_refused");
  return true;
}

bool reorg_limit_invalid_branch::begin(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  return set_limit(c, 0) && check(c, get_blocks(events)[10], 0, 0, 0);
}

bool reorg_limit_invalid_branch::check_not_switched(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  // the node has tried it, and its own chain is back
  return check(c, get_blocks(events)[10], 0, 0, 5);
}

bool reorg_limit_invalid_branch::check_refused(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  return check(c, get_blocks(events)[10], 0, 0, 5 + 8, 11);
}

//-----------------------------------------------------------------------------------------------------
signer_bond_spent_on_the_main_chain::signer_bond_spent_on_the_main_chain()
{
  REGISTER_CALLBACK_METHOD(signer_bond_spent_on_the_main_chain, sign_all);
}

bool signer_bond_spent_on_the_main_chain::generate(std::vector<test_event_entry>& events) const
{
  // number of the block, height in brackets where it differs:
  //   0 - 1 (the bond) - ... - 65 - 66 (spends it) - ... - 70
  //                             \ 71(66) - 72(67)* - 73(68)
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  MAKE_ACCOUNT(events, outsider);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, add_blocks(events, generator, outsider, genesis, 1)[1], 64);
  const transaction spent = spend(events, outsider, miner, main_chain[64]);
  events.push_back(spent);
  MAKE_NEXT_BLOCK_TX1(events, spending, main_chain[64], miner, spent);
  add_blocks(events, generator, miner, spending, 4);
  add_blocks(events, generator, miner, main_chain[64], 3);
  DO_CALLBACK(events, "sign_all");
  return true;
}

bool signer_bond_spent_on_the_main_chain::sign_all(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("signer_bond_spent_on_the_main_chain::sign_all");
  const std::vector<block> blocks = get_blocks(events);
  CHECK_TEST_CONDITION(set_signers(c, events));
  CHECK_TEST_CONDITION(check(c, blocks[70], 0, 0, 3));

  // in the block that spends it, his signature does not count any more; in the one before, it does
  CHECK_TEST_CONDITION(verdict::claimed == sign(c, make_checkpoint(blocks[66], blocks[0]), {0, 1, 3}));
  CHECK_TEST_CONDITION(check(c, blocks[70], 0, 0, 3));
  CHECK_TEST_CONDITION(verdict::claimed == sign(c, make_checkpoint(blocks[70], blocks[0]), {0, 1, 3}));
  CHECK_TEST_CONDITION(check(c, blocks[70], 0, 0, 3));
  CHECK_TEST_CONDITION(verdict::claimed == sign(c, make_checkpoint(blocks[65], blocks[0]), {0, 2, 3}));
  CHECK_TEST_CONDITION(check(c, blocks[70], 65, 0, 3));

  // the other chain does not spend it, so there it counts, and the node switches although this chain has more work
  CHECK_TEST_CONDITION(verdict::claimed == sign(c, make_checkpoint(blocks[72], blocks[65]), {1, 2, 3}));
  CHECK_TEST_CONDITION(check(c, blocks[73], 67, 0, 0));
  std::string record;
  CHECK_EQ(67, c.get_last_checkpoint(&record));
  checkpoint_record complete;
  CHECK_TEST_CONDITION(checkpoint_record::from_blob(record, complete));
  CHECK_EQ(3, complete.signatures.size());
  return true;
}

//-----------------------------------------------------------------------------------------------------
signer_bond_spent_on_a_branch::signer_bond_spent_on_a_branch()
{
  REGISTER_CALLBACK_METHOD(signer_bond_spent_on_a_branch, sign_all);
}

bool signer_bond_spent_on_a_branch::generate(std::vector<test_event_entry>& events) const
{
  //   0 - 1 (the bond) - ... - 65 - 66 - ... - 70
  //                             \ 71(66) (spends it) - 72(67)* - 73(68)
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  MAKE_ACCOUNT(events, outsider);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, add_blocks(events, generator, outsider, genesis, 1)[1], 69);
  const transaction spent = spend(events, outsider, miner, main_chain[64]);
  events.push_back(spent);
  MAKE_NEXT_BLOCK_TX1(events, spending, main_chain[64], miner, spent);
  add_blocks(events, generator, miner, spending, 2);
  DO_CALLBACK(events, "sign_all");
  return true;
}

bool signer_bond_spent_on_a_branch::sign_all(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("signer_bond_spent_on_a_branch::sign_all");
  const std::vector<block> blocks = get_blocks(events);
  CHECK_TEST_CONDITION(set_signers(c, events));
  CHECK_TEST_CONDITION(check(c, blocks[70], 0, 0, 3));

  // a new output is worth nothing yet
  CHECK_TEST_CONDITION(verdict::claimed == sign(c, make_checkpoint(blocks[2], blocks[0]), {2, 3, 4}));
  CHECK_TEST_CONDITION(check(c, blocks[70], 0, 0, 3));

  const signed_checkpoint there = make_checkpoint(blocks[72], blocks[0]);
  CHECK_TEST_CONDITION(verdict::claimed == sign(c, there, {0, 1, 3}));
  CHECK_TEST_CONDITION(check(c, blocks[70], 0, 0, 3));
  CHECK_EQ(0, c.get_last_checkpoint());
  // the same again changes nothing, but with a third exempt signature it does not matter what signer 3 holds
  CHECK_TEST_CONDITION(verdict::ignored == sign(c, there, {0, 1, 3}));
  CHECK_TEST_CONDITION(check(c, blocks[70], 0, 0, 3));
  CHECK_TEST_CONDITION(verdict::complete == sign(c, there, {4}));
  return check(c, blocks[73], 67, 0, 0);
}

//-----------------------------------------------------------------------------------------------------
signer_bond_before_the_block::signer_bond_before_the_block()
{
  REGISTER_CALLBACK_METHOD(signer_bond_before_the_block, sign_all);
  REGISTER_CALLBACK_METHOD(signer_bond_before_the_block, check_not_switched);
  REGISTER_CALLBACK_METHOD(signer_bond_before_the_block, check_switched);
}

bool signer_bond_before_the_block::generate(std::vector<test_event_entry>& events) const
{
  //   0 - 1 (the bond) - ... - 65 - 66 - ... - 70
  //                            | \ 71(66) - 72(67) (spends it)*
  //                             \ 73(66) - 74(67) - 75(68)*
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  MAKE_ACCOUNT(events, outsider);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, add_blocks(events, generator, outsider, genesis, 1)[1], 69);
  DO_CALLBACK(events, "sign_all");
  const block branch = add_blocks(events, generator, miner, main_chain[64], 1)[1];
  const transaction spent = spend(events, outsider, miner, main_chain[64]);
  events.push_back(spent);
  MAKE_NEXT_BLOCK_TX1(events, spending, branch, miner, spent);
  DO_CALLBACK(events, "check_not_switched");
  add_blocks(events, generator, miner, main_chain[64], 3);
  DO_CALLBACK(events, "check_switched");
  return true;
}

bool signer_bond_before_the_block::sign_all(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("signer_bond_before_the_block::sign_all");
  const std::vector<block> blocks = get_blocks(events);
  CHECK_TEST_CONDITION(set_signers(c, events));
  CHECK_TEST_CONDITION(verdict::claimed == sign(c, make_checkpoint(blocks[72], blocks[0]), {0, 1, 3}));
  CHECK_TEST_CONDITION(verdict::claimed == sign(c, make_checkpoint(blocks[75], blocks[0]), {0, 2, 3}));
  // nobody can say yet whether they count, so the node does not say that something is pending
  CHECK_TEST_CONDITION(check(c, blocks[70], 0, 0, 0));
  CHECK_EQ(2, c.get_blockchain_storage().get_signed_checkpoints().get_claims().size());
  return true;
}

bool signer_bond_before_the_block::check_not_switched(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("signer_bond_before_the_block::check_not_switched");
  CHECK_TEST_CONDITION(check(c, get_blocks(events)[70], 0, 0, 2));
  CHECK_EQ(1, c.get_blockchain_storage().get_signed_checkpoints().get_claims().size());
  return true;
}

bool signer_bond_before_the_block::check_switched(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  // Blocks 66 to 70 are gone. The other branch stays, but it lacks the final checkpoint.
  return check(c, get_blocks(events)[75], 68, 0, 2);
}

//-----------------------------------------------------------------------------------------------------
signer_bond_other_height::signer_bond_other_height()
{
  REGISTER_CALLBACK_METHOD(signer_bond_other_height, sign_all);
  REGISTER_CALLBACK_METHOD(signer_bond_other_height, check_not_switched);
}

bool signer_bond_other_height::generate(std::vector<test_event_entry>& events) const
{
  //   0 - 1 (the bond) - ... - 65 - 66 (spends it) - ... - 70 - 71 - ... - 75
  //                                                          \ 76(71)* - 77(72)*
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  MAKE_ACCOUNT(events, outsider);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, add_blocks(events, generator, outsider, genesis, 1)[1], 64);
  const transaction spent = spend(events, outsider, miner, main_chain[64]);
  events.push_back(spent);
  MAKE_NEXT_BLOCK_TX1(events, spending, main_chain[64], miner, spent);
  const std::vector<block> last = add_blocks(events, generator, miner, spending, 9);
  const std::vector<block> branch = add_blocks(events, generator, miner, last[4], 1);
  DO_CALLBACK(events, "sign_all");
  add_blocks(events, generator, miner, branch[1], 1);
  DO_CALLBACK(events, "check_not_switched");
  return true;
}

bool signer_bond_other_height::sign_all(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("signer_bond_other_height::sign_all");
  const std::vector<block> blocks = get_blocks(events);
  CHECK_TEST_CONDITION(set_signers(c, events));
  // If the node went by the height that the signers name, the chains would part below the block that spends the bond, and the
  // signature would count. And if it then remembered that for this block, the right height would do, too.
  signed_checkpoint checkpoint = make_checkpoint(blocks[76], blocks[0]);
  for (const uint64_t height : {10, 65, 66, 70})
  {
    checkpoint.height = height;
    CHECK_TEST_CONDITION(verdict::claimed == sign(c, checkpoint, {0, 1, 3}));
    CHECK_TEST_CONDITION(check(c, blocks[75], 0, 0, 1));
  }
  CHECK_TEST_CONDITION(verdict::claimed == sign(c, make_checkpoint(blocks[76], blocks[0]), {0, 1, 3}));
  CHECK_TEST_CONDITION(check(c, blocks[75], 0, 0, 1));
  checkpoint.height = 1000;
  CHECK_TEST_CONDITION(verdict::claimed == sign(c, checkpoint, {0, 1, 3}));
  CHECK_TEST_CONDITION(check(c, blocks[75], 0, 0, 1));

  // and for a block that is not there yet
  checkpoint = make_checkpoint(blocks[77], blocks[0]);
  CHECK_TEST_CONDITION(verdict::claimed == sign(c, checkpoint, {0, 2, 3}));
  checkpoint.height = 65;
  CHECK_TEST_CONDITION(verdict::claimed == sign(c, checkpoint, {1, 2, 3}));
  return check(c, blocks[75], 0, 0, 1);
}

bool signer_bond_other_height::check_not_switched(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("signer_bond_other_height::check_not_switched");
  CHECK_TEST_CONDITION(check(c, get_blocks(events)[75], 0, 0, 2));
  CHECK_TEST_CONDITION(c.get_blockchain_storage().get_signed_checkpoints().get_claims().empty());
  CHECK_EQ(0, c.get_last_checkpoint());
  return true;
}

//-----------------------------------------------------------------------------------------------------
signer_bond_lost_transaction::signer_bond_lost_transaction()
{
  REGISTER_CALLBACK_METHOD(signer_bond_lost_transaction, forget_and_sign);
  REGISTER_CALLBACK_METHOD(signer_bond_lost_transaction, forget);
  REGISTER_CALLBACK_METHOD(signer_bond_lost_transaction, check_gone);
  REGISTER_CALLBACK_METHOD(signer_bond_lost_transaction, check_switched);
}

bool signer_bond_lost_transaction::generate(std::vector<test_event_entry>& events) const
{
  //   0 - 1 (the bond) - 2 - ... - 65 - 66 - ... - 70
  //                                 \ 71(66) - 72(67) (with a transaction) - 73(68)* - 74(69)
  // 72 to 74 come again two times, because they do not stay without the transaction
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  MAKE_ACCOUNT(events, outsider);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, add_blocks(events, generator, outsider, genesis, 1)[1], 69);
  const block branch = add_blocks(events, generator, miner, main_chain[64], 1)[1];
  transaction tx;
  construct_tx_to_key(events, tx, main_chain[64], miner, outsider, 1000, TESTS_DEFAULT_FEE, 0);
  events.push_back(tx);
  MAKE_NEXT_BLOCK_TX1(events, with_tx, branch, miner, tx);
  const std::vector<block> last = add_blocks(events, generator, miner, with_tx, 2);
  DO_CALLBACK(events, "forget_and_sign");

  events.push_back(tx);
  events.push_back(with_tx);
  DO_CALLBACK(events, "forget");
  events.push_back(last[1]);
  DO_CALLBACK(events, "check_gone");

  events.push_back(tx);
  events.push_back(with_tx);
  events.push_back(last[1]);
  events.push_back(last[2]);
  DO_CALLBACK(events, "check_switched");
  return true;
}

bool signer_bond_lost_transaction::forget_and_sign(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("signer_bond_lost_transaction::forget_and_sign");
  const std::vector<block> blocks = get_blocks(events);
  CHECK_TEST_CONDITION(set_signers(c, events));
  CHECK_TEST_CONDITION(check(c, blocks[70], 0, 0, 4));
  CHECK_TEST_CONDITION(forget_transactions(c));
  CHECK_TEST_CONDITION(verdict::claimed == sign(c, make_checkpoint(blocks[73], blocks[65]), {0, 1, 3}));
  return check_gone(c, ev_index, events);
}

bool signer_bond_lost_transaction::forget(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  return check(c, get_blocks(events)[70], 0, 0, 2) && forget_transactions(c);
}

bool signer_bond_lost_transaction::check_gone(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("signer_bond_lost_transaction::check_gone");
  // This says nothing about the bond, so nothing is remembered. Only the block below the one without its transaction stays.
  const std::vector<block> blocks = get_blocks(events);
  CHECK_TEST_CONDITION(check(c, blocks[70], 0, 0, 1));
  CHECK_TEST_CONDITION(c.have_block(get_block_hash(blocks[71])));
  CHECK_EQ(1, c.get_blockchain_storage().get_signed_checkpoints().get_claims().size());
  return true;
}

bool signer_bond_lost_transaction::check_switched(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  return check(c, get_blocks(events)[74], 68, 0, 0);
}

//-----------------------------------------------------------------------------------------------------
signer_bond_wrong_branch::signer_bond_wrong_branch()
{
  REGISTER_CALLBACK_METHOD(signer_bond_wrong_branch, sign_all);
}

bool signer_bond_wrong_branch::generate(std::vector<test_event_entry>& events) const
{
  //   0 - 1 (the bond) - ... - 65 - 66 - ... - 70
  //                             \ 71(66) - 72(67), whose miner takes too much - 73(68)* - 74(69)
  //                                     \ 75(67) - 76(68)*
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  MAKE_ACCOUNT(events, outsider);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, add_blocks(events, generator, outsider, genesis, 1)[1], 69);
  const block branch = add_blocks(events, generator, miner, main_chain[64], 1)[1];
  add_bad_block(events, generator, miner, branch);
  add_blocks(events, generator, miner, boost::get<block>(events.back()), 2);
  add_blocks(events, generator, miner, branch, 2);
  DO_CALLBACK(events, "sign_all");
  return true;
}

bool signer_bond_wrong_branch::sign_all(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("signer_bond_wrong_branch::sign_all");
  const std::vector<block> blocks = get_blocks(events);
  CHECK_TEST_CONDITION(set_signers(c, events));
  CHECK_TEST_CONDITION(check(c, blocks[70], 0, 0, 6));
  const signed_checkpoints& points = c.get_blockchain_storage().get_signed_checkpoints();

  // the block that they name as the one before is on the other chain: once for our chain, once for the branch
  CHECK_TEST_CONDITION(verdict::claimed == sign(c, make_checkpoint(blocks[69], blocks[71]), {0, 1, 3}));
  CHECK_TEST_CONDITION(check(c, blocks[70], 0, 0, 6));
  CHECK_TEST_CONDITION(verdict::claimed == sign(c, make_checkpoint(blocks[73], blocks[67]), {0, 2, 3}));
  CHECK_TEST_CONDITION(check(c, blocks[70], 0, 0, 6));
  CHECK_TEST_CONDITION(points.get_claims().empty());

  // The node tries to switch, and finds that the branch is not valid. The signatures would still count, but nothing is decided.
  CHECK_TEST_CONDITION(verdict::claimed == sign(c, make_checkpoint(blocks[73], blocks[65]), {1, 2, 3}));
  CHECK_TEST_CONDITION(check(c, blocks[70], 0, 0, 3));
  CHECK_EQ(1, points.get_claims().size());
  CHECK_EQ(0, c.get_last_checkpoint());

  // a lower one is not held up by all this
  CHECK_TEST_CONDITION(verdict::claimed == sign(c, make_checkpoint(blocks[66], blocks[65]), {0, 3, 4}));
  CHECK_TEST_CONDITION(check(c, blocks[70], 66, 0, 3));
  CHECK_EQ(66, c.get_last_checkpoint());

  // this branch is valid, but it lacks the final one
  CHECK_TEST_CONDITION(verdict::claimed == sign(c, make_checkpoint(blocks[76], blocks[65]), {2, 3, 4}));
  CHECK_TEST_CONDITION(check(c, blocks[70], 66, 0, 3));
  CHECK_EQ(66, c.get_last_checkpoint());
  // and the next one of the same signers counts again
  CHECK_TEST_CONDITION(verdict::claimed == sign(c, make_checkpoint(blocks[69], blocks[66]), {2, 3, 4}));
  return check(c, blocks[70], 69, 0, 3);
}

//-----------------------------------------------------------------------------------------------------
signer_bond_nobody_vouches::signer_bond_nobody_vouches()
{
  REGISTER_CALLBACK_METHOD(signer_bond_nobody_vouches, sign_all);
}

bool signer_bond_nobody_vouches::generate(std::vector<test_event_entry>& events) const
{
  //   0 - 1 (the bond) - ... - 65 - 66 - ... - 70
  //                             \ 71(66) - 72(67)* - 73(68)
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  MAKE_ACCOUNT(events, outsider);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, add_blocks(events, generator, outsider, genesis, 1)[1], 69);
  add_blocks(events, generator, miner, main_chain[64], 3);
  DO_CALLBACK(events, "sign_all");
  return true;
}

bool signer_bond_nobody_vouches::sign_all(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("signer_bond_nobody_vouches::sign_all");
  const std::vector<block> blocks = get_blocks(events);
  CHECK_TEST_CONDITION(set_signers(c, events));

  // the contract has decided, but the votes in there may be of signers without a bond
  const signed_checkpoint there = make_checkpoint(blocks[72], blocks[0]), here = make_checkpoint(blocks[67], blocks[0]);
  for (const signed_checkpoint& one : {there, here})
  {
    CHECK_TEST_CONDITION(checkpoint_state::pending == c.follow_signed_checkpoint(one));
    CHECK_TEST_CONDITION(check(c, blocks[70], 0, 0, 3));
  }
  CHECK_TEST_CONDITION(checkpoint_state::refused == c.follow_signed_checkpoint(make_checkpoint(blocks[67], blocks[71])));
  CHECK_TEST_CONDITION(check(c, blocks[70], 0, 0, 3));

  // two signatures are not enough either, and the third one is
  CHECK_TEST_CONDITION(verdict::kept == sign(c, there, {0, 3}));
  CHECK_TEST_CONDITION(checkpoint_state::pending == c.follow_signed_checkpoint(there));
  CHECK_TEST_CONDITION(check(c, blocks[70], 0, 0, 3));
  CHECK_TEST_CONDITION(verdict::claimed == sign(c, there, {1}));
  CHECK_TEST_CONDITION(checkpoint_state::final == c.follow_signed_checkpoint(there));
  return check(c, blocks[73], 67, 0, 0);
}

//-----------------------------------------------------------------------------------------------------
signer_bond_out_for_good::signer_bond_out_for_good()
{
  REGISTER_CALLBACK_METHOD(signer_bond_out_for_good, sign_all);
}

bool signer_bond_out_for_good::generate(std::vector<test_event_entry>& events) const
{
  //   0 - 1 (the bond) - ... - 65 - 66 (spends it) - ... - 70
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  MAKE_ACCOUNT(events, outsider);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, add_blocks(events, generator, outsider, genesis, 1)[1], 64);
  const transaction spent = spend(events, outsider, miner, main_chain[64]);
  events.push_back(spent);
  MAKE_NEXT_BLOCK_TX1(events, spending, main_chain[64], miner, spent);
  add_blocks(events, generator, miner, spending, 4);
  DO_CALLBACK(events, "sign_all");
  return true;
}

bool signer_bond_out_for_good::sign_all(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("signer_bond_out_for_good::sign_all");
  const std::vector<block> blocks = get_blocks(events);
  CHECK_TEST_CONDITION(set_signers(c, events));
  const auto count = [&c](const block& b, const block& prev) {
    return c.get_blockchain_storage().get_signed_checkpoints().find(make_checkpoint(b, prev)).signatures.size();
  };

  // below the block that spends it, he is still in
  CHECK_TEST_CONDITION(verdict::complete == sign(c, make_checkpoint(blocks[65], blocks[0]), {0, 1, 2}));
  CHECK_TEST_CONDITION(check(c, blocks[70], 65, 0, 0));
  CHECK_TEST_CONDITION(verdict::kept == sign(c, make_checkpoint(blocks[67], blocks[65]), {3}));
  CHECK_EQ(1, count(blocks[67], blocks[65]));

  // from there on, nobody even looks at what he signs
  CHECK_TEST_CONDITION(verdict::complete == sign(c, make_checkpoint(blocks[66], blocks[65]), {0, 1, 2}));
  CHECK_TEST_CONDITION(check(c, blocks[70], 66, 0, 0));
  CHECK_TEST_CONDITION(verdict::ignored == sign(c, make_checkpoint(blocks[68], blocks[66]), {3}));
  CHECK_EQ(0, count(blocks[68], blocks[66]));
  CHECK_TEST_CONDITION(verdict::kept == sign(c, make_checkpoint(blocks[68], blocks[66]), {0, 1, 3}));
  CHECK_EQ(2, count(blocks[68], blocks[66]));
  CHECK_TEST_CONDITION(verdict::complete == sign(c, make_checkpoint(blocks[68], blocks[66]), {4}));
  CHECK_TEST_CONDITION(check(c, blocks[70], 68, 0, 0));

  // when somebody pops these blocks, he is in again
  c.get_blockchain_storage().pop_blocks(5);
  CHECK_TEST_CONDITION(check(c, blocks[65], 0, 68, 0));
  CHECK_TEST_CONDITION(verdict::claimed == sign(c, make_checkpoint(blocks[70], blocks[68]), {0, 1, 3}));
  CHECK_EQ(3, count(blocks[70], blocks[68]));
  return true;
}

//-----------------------------------------------------------------------------------------------------
signer_bond_one_exempt_signer::signer_bond_one_exempt_signer()
{
  REGISTER_CALLBACK_METHOD(signer_bond_one_exempt_signer, sign_all);
}

bool signer_bond_one_exempt_signer::generate(std::vector<test_event_entry>& events) const
{
  //   0 - 1 (one bond) - 2 (the other one) - ... - 65 - 66 - ... - 70
  //                                                 \ 71(66) - 72(67)* - 73(68)*
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  MAKE_ACCOUNT(events, outsider);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, add_blocks(events, generator, outsider, genesis, 2)[2], 68);
  add_blocks(events, generator, miner, main_chain[63], 3);
  DO_CALLBACK(events, "sign_all");
  return true;
}

bool signer_bond_one_exempt_signer::sign_all(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("signer_bond_one_exempt_signer::sign_all");
  const std::vector<block> blocks = get_blocks(events);
  CHECK_TEST_CONDITION(set_signers(c, events, true));
  const signed_checkpoints& points = c.get_blockchain_storage().get_signed_checkpoints();

  // for a block of the other chain, and for one of our own
  const signed_checkpoint there = make_checkpoint(blocks[72], blocks[0]), here = make_checkpoint(blocks[69], blocks[0]);
  for (const signed_checkpoint& one : {there, here})
  {
    CHECK_TEST_CONDITION(verdict::kept == sign(c, one, {2, 3, 4}));
    CHECK_EQ(3, points.find(one).signatures.size());
    CHECK_TEST_CONDITION(points.get_claims().empty());
    CHECK_TEST_CONDITION(checkpoint_state::pending == c.follow_signed_checkpoint(one));
    CHECK_TEST_CONDITION(check(c, blocks[70], 0, 0, 3));
    CHECK_EQ(0, c.get_last_checkpoint());
  }

  // Now the thief gets a second key. Then either of the two others is enough, as both bonds count.
  CHECK_TEST_CONDITION(verdict::claimed == sign(c, there, {0, 1, 3}));
  CHECK_TEST_CONDITION(check(c, blocks[73], 67, 0, 0));
  CHECK_TEST_CONDITION(verdict::claimed == sign(c, make_checkpoint(blocks[73], blocks[72]), {0, 2, 4}));
  return check(c, blocks[73], 68, 0, 0);
}

//-----------------------------------------------------------------------------------------------------
// During the next switch, another thread takes in what the same signers have signed after `first`. It has to wait for the
// blockchain only after that.
static signed_checkpoint sign_next_during_the_switch(core& c, const signed_checkpoint& first)
{
  const signed_checkpoint next{1, FAKECHAIN, 90, crypto::cn_fast_hash("somewhere", 9), first.height, first.hash};
  const std::string record = make_record(next, {0, 1, 3});
  Blockchain& chain = c.get_blockchain_storage();
  chain.add_block_notify([&chain, record](uint64_t, epee::span<const block>) {
    chain.get_signed_checkpoints().add(record, 1000, signed_checkpoints::clock::now());
  });
  return next;
}

signer_bond_next_claim_during_the_switch::signer_bond_next_claim_during_the_switch()
{
  REGISTER_CALLBACK_METHOD(signer_bond_next_claim_during_the_switch, sign_all);
  REGISTER_CALLBACK_METHOD(signer_bond_next_claim_during_the_switch, check_not_switched_back);
}

bool signer_bond_next_claim_during_the_switch::generate(std::vector<test_event_entry>& events) const
{
  //   0 - 1 (the bond) - ... - 65 - 66 - ... - 70, five blocks that come again after the switch, with 79(71) on top
  //                             \ 71(66) - 72(67)* - 73(68)
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  MAKE_ACCOUNT(events, outsider);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, add_blocks(events, generator, outsider, genesis, 1)[1], 69);
  add_blocks(events, generator, miner, main_chain[64], 3);
  DO_CALLBACK(events, "sign_all");
  events.insert(events.end(), main_chain.begin() + 65, main_chain.end());
  add_blocks(events, generator, miner, main_chain.back(), 1);
  DO_CALLBACK(events, "check_not_switched_back");
  return true;
}

bool signer_bond_next_claim_during_the_switch::sign_all(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("signer_bond_next_claim_during_the_switch::sign_all");
  const std::vector<block> blocks = get_blocks(events);
  CHECK_TEST_CONDITION(set_signers(c, events));
  const signed_checkpoint first = make_checkpoint(blocks[72], blocks[0]), next = sign_next_during_the_switch(c, first);
  CHECK_TEST_CONDITION(verdict::claimed == sign(c, first, {0, 1, 3}));
  CHECK_TEST_CONDITION(check(c, blocks[73], 67, 0, 0));
  std::string last;
  CHECK_EQ(67, c.get_last_checkpoint(&last));
  CHECK_EQ(make_record(first, {0, 1, 3}), last);

  CHECK_EQ(1, c.get_blockchain_storage().get_signed_checkpoints().get_claims().size());
  CHECK_TEST_CONDITION(checkpoint_state::pending == c.follow_signed_checkpoint(next));
  return check(c, blocks[73], 67, 0, 0);
}

bool signer_bond_next_claim_during_the_switch::check_not_switched_back(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  // the other chain has more work, but it lacks the final checkpoint
  return check(c, get_blocks(events)[73], 67, 0, 0);
}

//-----------------------------------------------------------------------------------------------------
signer_bond_next_claim_when_the_block_comes::signer_bond_next_claim_when_the_block_comes()
{
  REGISTER_CALLBACK_METHOD(signer_bond_next_claim_when_the_block_comes, sign_all);
  REGISTER_CALLBACK_METHOD(signer_bond_next_claim_when_the_block_comes, check_switched);
}

bool signer_bond_next_claim_when_the_block_comes::generate(std::vector<test_event_entry>& events) const
{
  //   0 - 1 (the bond) - ... - 65 - 66 - ... - 70
  //                             \ 71(66) - 72(67)*
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  MAKE_ACCOUNT(events, outsider);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, add_blocks(events, generator, outsider, genesis, 1)[1], 69);
  DO_CALLBACK(events, "sign_all");
  add_blocks(events, generator, miner, main_chain[64], 2);
  DO_CALLBACK(events, "check_switched");
  return true;
}

bool signer_bond_next_claim_when_the_block_comes::sign_all(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("signer_bond_next_claim_when_the_block_comes::sign_all");
  const std::vector<block> blocks = get_blocks(events);
  CHECK_TEST_CONDITION(set_signers(c, events));
  const signed_checkpoint first = make_checkpoint(blocks[72], blocks[0]);
  sign_next_during_the_switch(c, first);
  CHECK_TEST_CONDITION(verdict::claimed == sign(c, first, {0, 1, 3}));
  return check(c, blocks[70], 0, 0, 0);
}

bool signer_bond_next_claim_when_the_block_comes::check_switched(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("signer_bond_next_claim_when_the_block_comes::check_switched");
  const std::vector<block> blocks = get_blocks(events);
  CHECK_TEST_CONDITION(check(c, blocks[72], 67, 0, 0));
  std::string last;
  CHECK_EQ(67, c.get_last_checkpoint(&last));
  CHECK_EQ(make_record(make_checkpoint(blocks[72], blocks[0]), {0, 1, 3}), last);
  return true;
}

//-----------------------------------------------------------------------------------------------------
signer_bond_claim_for_the_chain_it_leaves::signer_bond_claim_for_the_chain_it_leaves()
{
  REGISTER_CALLBACK_METHOD(signer_bond_claim_for_the_chain_it_leaves, sign_all);
  REGISTER_CALLBACK_METHOD(signer_bond_claim_for_the_chain_it_leaves, check_there_and_back);
}

bool signer_bond_claim_for_the_chain_it_leaves::generate(std::vector<test_event_entry>& events) const
{
  //   0 - 1 (the bond) - ... - 65 - 66 - 67* - 68
  //                             \ 69(66) - 70(67) - 71(68) - 72(69)
  GENERATE_ACCOUNT(miner);
  MAKE_GENESIS_BLOCK(events, genesis, miner, 1338224400);
  MAKE_ACCOUNT(events, outsider);
  const std::vector<block> main_chain = add_blocks(events, generator, miner, add_blocks(events, generator, outsider, genesis, 1)[1], 67);
  const std::vector<block> branch = add_blocks(events, generator, miner, main_chain[64], 3);
  DO_CALLBACK(events, "sign_all");
  add_blocks(events, generator, miner, branch.back(), 1);
  DO_CALLBACK(events, "check_there_and_back");
  return true;
}

bool signer_bond_claim_for_the_chain_it_leaves::sign_all(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("signer_bond_claim_for_the_chain_it_leaves::sign_all");
  const std::vector<block> blocks = get_blocks(events);
  CHECK_TEST_CONDITION(set_signers(c, events));
  CHECK_TEST_CONDITION(check(c, blocks[68], 0, 0, 3));
  // Another thread takes in this record. Before it can go on, it has to wait for the blockchain, which is about to switch.
  Blockchain& chain = c.get_blockchain_storage();
  const auto outcome = chain.get_signed_checkpoints().add(make_record(make_checkpoint(blocks[67], blocks[0]), {0, 1, 3}), 68, signed_checkpoints::clock::now());
  CHECK_TEST_CONDITION(verdict::claimed == outcome.what);
  const std::shared_ptr<crypto::hash> notified = m_notified;
  chain.add_block_notify([notified](uint64_t, epee::span<const block> some) {
    *notified = get_block_hash(some[some.size() - 1]);
  });
  return true;
}

bool signer_bond_claim_for_the_chain_it_leaves::check_there_and_back(core& c, size_t ev_index, const std::vector<test_event_entry>& events)
{
  DEFINE_TESTS_ERROR_CONTEXT("signer_bond_claim_for_the_chain_it_leaves::check_there_and_back");
  const std::vector<block> blocks = get_blocks(events);
  // one switch after the other, so whoever listens to the node knows where it is
  CHECK_TEST_CONDITION(check(c, blocks[72], 0, 0, 3));
  CHECK_EQ(c.get_tail_id(), *m_notified);
  CHECK_TEST_CONDITION(checkpoint_state::final == c.follow_signed_checkpoint(make_checkpoint(blocks[67], blocks[0])));
  CHECK_TEST_CONDITION(check(c, blocks[68], 67, 0, 0));
  CHECK_EQ(c.get_tail_id(), *m_notified);
  return true;
}
