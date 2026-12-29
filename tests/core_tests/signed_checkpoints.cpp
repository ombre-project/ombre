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

#include <thread>

#include "chaingen.h"
#include "signed_checkpoints.h"

using namespace cryptonote;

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
