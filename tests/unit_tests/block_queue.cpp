// Copyright (c) 2017-2022, The Monero Project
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

#include <boost/uuid/uuid.hpp>
#include "gtest/gtest.h"
#include "common/pruning.h"
#include "crypto/crypto.h"
#include "cryptonote_config.h"
#include "cryptonote_protocol/cryptonote_protocol_defs.h"
#include "cryptonote_protocol/block_queue.h"

static const boost::uuids::uuid &uuid1()
{
  static const boost::uuids::uuid uuid = crypto::rand<boost::uuids::uuid>();
  return uuid;
}

static const boost::uuids::uuid &uuid2()
{
  static const boost::uuids::uuid uuid = crypto::rand<boost::uuids::uuid>();
  return uuid;
}

TEST(block_queue, empty)
{
  cryptonote::block_queue bq;
  ASSERT_EQ(bq.get_max_block_height(), 0);
}

TEST(block_queue, add_stepwise)
{
  epee::net_utils::network_address na;
  cryptonote::block_queue bq;
  bq.add_blocks(0, 200, uuid1(), na);
  ASSERT_EQ(bq.get_max_block_height(), 199);
  bq.add_blocks(200, 200, uuid1(), na);
  ASSERT_EQ(bq.get_max_block_height(), 399);
  bq.add_blocks(401, 200, uuid1(), na);
  ASSERT_EQ(bq.get_max_block_height(), 600);
  bq.add_blocks(400, 10, uuid1(), na);
  ASSERT_EQ(bq.get_max_block_height(), 600);
}

TEST(block_queue, flush_uuid)
{
  cryptonote::block_queue bq;
  epee::net_utils::network_address na;

  bq.add_blocks(0, 200, uuid1(), na);
  ASSERT_EQ(bq.get_max_block_height(), 199);
  bq.add_blocks(200, 200, uuid2(), na);
  ASSERT_EQ(bq.get_max_block_height(), 399);
  bq.flush_spans(uuid2());
  ASSERT_EQ(bq.get_max_block_height(), 199);
  bq.flush_spans(uuid1());
  ASSERT_EQ(bq.get_max_block_height(), 0);

  bq.add_blocks(0, 200, uuid1(), na);
  ASSERT_EQ(bq.get_max_block_height(), 199);
  bq.add_blocks(200, 200, uuid2(), na);
  ASSERT_EQ(bq.get_max_block_height(), 399);
  bq.flush_spans(uuid1());
  ASSERT_EQ(bq.get_max_block_height(), 399);
  bq.add_blocks(0, 200, uuid1(), na);
  ASSERT_EQ(bq.get_max_block_height(), 399);
}

// Monero's test for 4dea5b894, for this older queue: a span that starts behind blocks which another peer was asked for
// must be judged by where it starts now. The node keeps stripe 2, so from its first block on it needs full blocks.
TEST(block_queue, pruned_sync_looks_at_the_block_that_a_span_starts_with)
{
  std::vector<std::pair<crypto::hash, uint64_t>> hashes;
  for (int i = 0; i < 4; ++i)
    hashes.push_back({crypto::rand<crypto::hash>(), 0});
  const uint64_t boundary = CRYPTONOTE_PRUNING_STRIPE_SIZE, chain = 10 * CRYPTONOTE_PRUNING_STRIPE_SIZE;
  const uint32_t stripe_2 = tools::make_pruning_seed(2, CRYPTONOTE_PRUNING_LOG_STRIPES);
  const uint32_t stripe_3 = tools::make_pruning_seed(3, CRYPTONOTE_PRUNING_LOG_STRIPES);
  typedef std::pair<uint64_t, uint64_t> span;
  epee::net_utils::network_address na;
  cryptonote::block_queue bq;

  // a peer with stripe 3 can send the last two blocks of stripe 1 without what it has pruned, and nothing behind them
  EXPECT_EQ(span(boundary - 2, 2), bq.reserve_span(boundary - 2, boundary + 1, 4, uuid1(), na, true, stripe_2, stripe_3, chain, hashes));
  EXPECT_EQ(span(0, 0), bq.reserve_span(boundary - 2, boundary + 1, 2, uuid2(), na, true, stripe_2, stripe_3, chain, hashes));
  EXPECT_FALSE(bq.requested(hashes[2].first));
  EXPECT_FALSE(bq.requested(hashes[3].first));
  // a peer with stripe 2 has them
  EXPECT_EQ(span(boundary, 2), bq.reserve_span(boundary - 2, boundary + 1, 2, uuid2(), na, true, stripe_2, stripe_2, chain, hashes));
  EXPECT_TRUE(bq.requested(hashes[2].first));
  EXPECT_TRUE(bq.requested(hashes[3].first));

  // at the end of stripe 2, the peer with stripe 3 does not have the next two blocks in full, but it has those behind them
  cryptonote::block_queue other;
  EXPECT_EQ(span(2 * boundary, 2), other.reserve_span(2 * boundary - 2, 2 * boundary + 1, 4, uuid1(), na, true, stripe_2, stripe_3, chain, hashes));
}
