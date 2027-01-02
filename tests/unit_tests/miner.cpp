// Ombre: a test of the miner. Distributed under the license in the LICENSE file.
//
// Where block 1 has to hold the claims, nobody can mine it, and the miner waits for it. It knows this from its network's
// configuration, which a miner has only after init. One without a network, as a test may use it, waits for nothing.

#include <atomic>
#include <chrono>
#include <thread>

#include "gtest/gtest.h"
#include "cryptonote_basic/blobdatatype.h" // miner.h needs it
#include "cryptonote_basic/miner.h"
#include "cryptonote_basic/verification_context.h"

namespace
{
// Always has block 1 to offer, and takes every block.
struct block_1 : public cryptonote::i_miner_handler
{
  std::atomic<bool> found{false};

  bool handle_block_found(cryptonote::block &, cryptonote::block_verification_context &bvc) override
  {
    found = true;
    std::this_thread::sleep_for(std::chrono::milliseconds{50});
    return bvc.m_added_to_main_chain = true;
  }

  bool get_block_template(cryptonote::block &, const cryptonote::account_public_address &, cryptonote::difficulty_type &diffic,
      uint64_t &height, uint64_t &expected_reward, const cryptonote::blobdata &, uint64_t &seed_height, crypto::hash &seed_hash) override
  {
    diffic = 1;
    height = 1;
    expected_reward = seed_height = 0;
    seed_hash = crypto::null_hash;
    return true;
  }
};
}

TEST(miner, mines_block_1_without_a_network)
{
  block_1 handler;
  cryptonote::miner miner(&handler, [](const cryptonote::block &, uint64_t, const crypto::hash *, unsigned int, crypto::hash &hash) {
    hash = crypto::null_hash;
    return true;
  });
  const cryptonote::account_public_address nobody{crypto::null_pkey, crypto::null_pkey};
  ASSERT_NO_THROW(ASSERT_TRUE(miner.start(nobody, 1)));
  for (int i = 0; i < 300 && !handler.found; ++i)
    std::this_thread::sleep_for(std::chrono::milliseconds{100});
  EXPECT_TRUE(miner.stop());
  EXPECT_TRUE(handler.found);
}
