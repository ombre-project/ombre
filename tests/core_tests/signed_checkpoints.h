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

#pragma once
#include <initializer_list>
#include <memory>

#include "chaingen.h"

/************************************************************************/
/* What signed checkpoints do to two chains (docs/SIGNED_CHECKPOINTS.md) */
/************************************************************************/
class signed_checkpoint_base: public test_chain_unit_base
{
protected:
  // `count` blocks on top of a block
  static std::vector<cryptonote::block> add_blocks(std::vector<test_event_entry>& events, test_generator& generator, const cryptonote::account_base& miner, const cryptonote::block& prev, size_t count);
  // one whose miner takes too much, which shows only when it is to go into the main chain
  static bool add_bad_block(std::vector<test_event_entry>& events, test_generator& generator, const cryptonote::account_base& miner_account, const cryptonote::block& prev);
  // all blocks of the test in the order in which generate() has made them; the genesis block is number 0
  static std::vector<cryptonote::block> get_blocks(const std::vector<test_event_entry>& events);
  static cryptonote::signed_checkpoint make_checkpoint(const cryptonote::block& block, const cryptonote::block& prev);
  static bool check(cryptonote::core& c, const cryptonote::block& top, uint64_t final_height, uint64_t pending_height, size_t alternative_blocks, uint64_t refused_height = 0);
  // a block is firm once this node has had it for so many seconds with five blocks on top
  static bool set_limit(cryptonote::core& c, uint64_t seconds);

  // Signers 0, 1, 2 and 4 are exempt, and signer 3 holds an output of the reward of block 1, which must be two blocks old. The
  // event after the genesis block is his wallet. If there are two from outside, signer 4 holds one of block 2.
  static bool set_signers(cryptonote::core& c, const std::vector<test_event_entry>& events, bool two_from_outside = false);
  // the signatures come from another node, all at once
  static cryptonote::signed_checkpoints::verdict sign(cryptonote::core& c, const cryptonote::signed_checkpoint& checkpoint, std::initializer_list<uint8_t> signers);
  // signer 3 pays all that he holds to somebody
  static cryptonote::transaction spend(const std::vector<test_event_entry>& events, const cryptonote::account_base& outsider, const cryptonote::account_base& to, const cryptonote::block& head);
  static bool forget_transactions(cryptonote::core& c);
};

#define SIGNED_CHECKPOINT_TEST(name, ...) \
class name: public signed_checkpoint_base \
{ \
public: \
  name(); \
  bool generate(std::vector<test_event_entry>& events) const; \
  __VA_ARGS__ \
}
#define SIGNED_CHECKPOINT_CALLBACK(name) bool name(cryptonote::core& c, size_t ev_index, const std::vector<test_event_entry>& events)

// nothing up to a final checkpoint is undone, however much work the other chain has
SIGNED_CHECKPOINT_TEST(signed_checkpoint_final,
  SIGNED_CHECKPOINT_CALLBACK(sign);
  SIGNED_CHECKPOINT_CALLBACK(check_not_switched);
  SIGNED_CHECKPOINT_CALLBACK(check_switched);
  SIGNED_CHECKPOINT_CALLBACK(check_not_switched_again);
);

// the chain switches to the signed block when it comes, and less work is enough
SIGNED_CHECKPOINT_TEST(signed_checkpoint_pending,
  SIGNED_CHECKPOINT_CALLBACK(sign);
  SIGNED_CHECKPOINT_CALLBACK(check_not_switched);
  SIGNED_CHECKPOINT_CALLBACK(check_switched);
  SIGNED_CHECKPOINT_CALLBACK(check_extended);
);

// the signed block is there already, with two chains on top of it
SIGNED_CHECKPOINT_TEST(signed_checkpoint_known_branch,
  SIGNED_CHECKPOINT_CALLBACK(sign);
);

// a checkpoint must not contradict the last final one, nor the main chain at the block before it
SIGNED_CHECKPOINT_TEST(signed_checkpoint_refused,
  SIGNED_CHECKPOINT_CALLBACK(sign);
  SIGNED_CHECKPOINT_CALLBACK(check_not_switched);
);

// a signature does not make an invalid block valid
SIGNED_CHECKPOINT_TEST(signed_checkpoint_invalid_branch,
  bool check_block_verification_context(const cryptonote::block_verification_context& bvc, size_t event_idx, const cryptonote::block& blk) { return true; }
  SIGNED_CHECKPOINT_CALLBACK(sign);
  SIGNED_CHECKPOINT_CALLBACK(check_not_switched);
  SIGNED_CHECKPOINT_CALLBACK(check_still_works);
);

// the blocks above a block that cannot go into the main chain do not stay without it
SIGNED_CHECKPOINT_TEST(signed_checkpoint_no_gap,
  SIGNED_CHECKPOINT_CALLBACK(sign);
);

// after somebody has popped the signed block, the chain finds back to it
SIGNED_CHECKPOINT_TEST(signed_checkpoint_popped,
  SIGNED_CHECKPOINT_CALLBACK(sign_and_pop);
  SIGNED_CHECKPOINT_CALLBACK(check_other_chain);
  SIGNED_CHECKPOINT_CALLBACK(check_back);
);

// The reorganization limit, with five blocks in place of 600. Work alone undoes five blocks, but not six
SIGNED_CHECKPOINT_TEST(reorg_limit_work,
  SIGNED_CHECKPOINT_CALLBACK(begin);
  SIGNED_CHECKPOINT_CALLBACK(check_switched);
  SIGNED_CHECKPOINT_CALLBACK(check_refused);
  SIGNED_CHECKPOINT_CALLBACK(check_goes_on);
);

// a checkpoint undoes more, on a chain that the node has refused, and on one that it does not know yet
SIGNED_CHECKPOINT_TEST(reorg_limit_checkpoint,
  SIGNED_CHECKPOINT_CALLBACK(begin);
  SIGNED_CHECKPOINT_CALLBACK(sign);
  SIGNED_CHECKPOINT_CALLBACK(sign_next);
  SIGNED_CHECKPOINT_CALLBACK(check_switched_again);
);

// so do the fixed checkpoints of checkpoints.json, even if the node has had the blocks before it has read the file
SIGNED_CHECKPOINT_TEST(reorg_limit_fixed_checkpoint,
  SIGNED_CHECKPOINT_CALLBACK(begin);
  SIGNED_CHECKPOINT_CALLBACK(read_file);
  SIGNED_CHECKPOINT_CALLBACK(check_switched);
);

// a node that has not had its chain for long goes by the work
SIGNED_CHECKPOINT_TEST(reorg_limit_young_node,
  SIGNED_CHECKPOINT_CALLBACK(begin);
  SIGNED_CHECKPOINT_CALLBACK(check_switched);
);

// when the last blocks go, those under them stay as old as they are: after a switch, and when somebody pops them
SIGNED_CHECKPOINT_TEST(reorg_limit_after_a_switch,
  SIGNED_CHECKPOINT_CALLBACK(begin);
  SIGNED_CHECKPOINT_CALLBACK(look);
  SIGNED_CHECKPOINT_CALLBACK(check_refused);
);
SIGNED_CHECKPOINT_TEST(reorg_limit_after_a_pop,
  SIGNED_CHECKPOINT_CALLBACK(begin_and_pop);
  SIGNED_CHECKPOINT_CALLBACK(look);
  SIGNED_CHECKPOINT_CALLBACK(check_refused);
);

// a chain with an invalid block costs the node nothing, not even the time for which it has had its own
SIGNED_CHECKPOINT_TEST(reorg_limit_invalid_branch,
  bool check_block_verification_context(const cryptonote::block_verification_context& bvc, size_t event_idx, const cryptonote::block& blk) { return true; }
  SIGNED_CHECKPOINT_CALLBACK(begin);
  SIGNED_CHECKPOINT_CALLBACK(check_not_switched);
  SIGNED_CHECKPOINT_CALLBACK(check_refused);
);

// Signers with bonds. A signature counts on the chain that has not spent the bond, whichever one it is
SIGNED_CHECKPOINT_TEST(signer_bond_spent_on_the_main_chain,
  SIGNED_CHECKPOINT_CALLBACK(sign_all);
);
SIGNED_CHECKPOINT_TEST(signer_bond_spent_on_a_branch,
  SIGNED_CHECKPOINT_CALLBACK(sign_all);
);

// the signatures are there before the blocks: the node looks at the bond when the block comes, and before it switches
SIGNED_CHECKPOINT_TEST(signer_bond_before_the_block,
  SIGNED_CHECKPOINT_CALLBACK(sign_all);
  SIGNED_CHECKPOINT_CALLBACK(check_not_switched);
  SIGNED_CHECKPOINT_CALLBACK(check_switched);
);

// the height in the checkpoint is not the one of its block
SIGNED_CHECKPOINT_TEST(signer_bond_other_height,
  SIGNED_CHECKPOINT_CALLBACK(sign_all);
  SIGNED_CHECKPOINT_CALLBACK(check_not_switched);
);

// the pool has forgotten a transaction of the branch, so nobody can say whether it spends the bond
SIGNED_CHECKPOINT_TEST(signer_bond_lost_transaction,
  bool check_block_verification_context(const cryptonote::block_verification_context& bvc, size_t event_idx, const cryptonote::block& blk) { return true; }
  SIGNED_CHECKPOINT_CALLBACK(forget_and_sign);
  SIGNED_CHECKPOINT_CALLBACK(forget);
  SIGNED_CHECKPOINT_CALLBACK(check_gone);
  SIGNED_CHECKPOINT_CALLBACK(check_switched);
);

// good signatures do not make a wrong branch right, nor an invalid block valid, and neither holds up the next checkpoint
SIGNED_CHECKPOINT_TEST(signer_bond_wrong_branch,
  SIGNED_CHECKPOINT_CALLBACK(sign_all);
);

// the word of the node's own signer is not enough
SIGNED_CHECKPOINT_TEST(signer_bond_nobody_vouches,
  SIGNED_CHECKPOINT_CALLBACK(sign_all);
);

// whoever has lost his bond up to the last final checkpoint is out
SIGNED_CHECKPOINT_TEST(signer_bond_out_for_good,
  SIGNED_CHECKPOINT_CALLBACK(sign_all);
);

// two signers from outside who hold their coins, and one stolen key: that is not enough
SIGNED_CHECKPOINT_TEST(signer_bond_one_exempt_signer,
  SIGNED_CHECKPOINT_CALLBACK(sign_all);
);

// While the node switches to a signed block, the same signers sign a higher one, which it does not have yet. Once the block is
// there before the signatures, and once it comes after them.
SIGNED_CHECKPOINT_TEST(signer_bond_next_claim_during_the_switch,
  SIGNED_CHECKPOINT_CALLBACK(sign_all);
  SIGNED_CHECKPOINT_CALLBACK(check_not_switched_back);
);
SIGNED_CHECKPOINT_TEST(signer_bond_next_claim_when_the_block_comes,
  SIGNED_CHECKPOINT_CALLBACK(sign_all);
  SIGNED_CHECKPOINT_CALLBACK(check_switched);
);

// while the node leaves its chain for one with more work, three signatures come for a block of the chain that it leaves
SIGNED_CHECKPOINT_TEST(signer_bond_claim_for_the_chain_it_leaves,
  SIGNED_CHECKPOINT_CALLBACK(sign_all);
  SIGNED_CHECKPOINT_CALLBACK(check_there_and_back);
  std::shared_ptr<crypto::hash> m_notified = std::make_shared<crypto::hash>(crypto::null_hash);
);
