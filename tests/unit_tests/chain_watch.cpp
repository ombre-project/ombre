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

#include <cstring>
#include <boost/filesystem.hpp>

#include "gtest/gtest.h"

#include "cryptonote_config.h"
#include "cryptonote_core/chain_watch.h"
#include "file_io_utils.h"

using cryptonote::chain_watch;

namespace
{
  constexpr uint64_t HOUR = 3600;

  struct temporary_file
  {
    const std::string path = (boost::filesystem::temp_directory_path() / boost::filesystem::unique_path()).string();
    ~temporary_file() { boost::filesystem::remove(path); }
  };

  // A node with its chain, whose idle loop comes every second
  struct node
  {
    chain_watch watch;
    std::vector<crypto::hash> chain;
    chain_watch::clock::time_point now{std::chrono::hours(1)};
    int looks = 0;
    const chain_watch::main_chain get_hash = [this](uint64_t height) { return height < chain.size() ? chain[height] : crypto::null_hash; };

    node() { mine(1); }

    uint64_t top() const { return chain.size() - 1; }

    void mine(uint64_t blocks, uint8_t branch = 0)
    {
      for (; blocks > 0; --blocks)
      {
        crypto::hash hash = crypto::null_hash;
        const uint64_t height = chain.size();
        memcpy(hash.data, &height, sizeof(height));
        hash.data[30] = 1;
        hash.data[31] = branch;
        chain.push_back(hash);
      }
    }

    // other blocks take the place of the last ones
    void replace(uint64_t gone, uint64_t blocks, uint8_t branch = 0)
    {
      chain.resize(chain.size() - gone);
      mine(blocks, branch);
      watch.forget_from(chain.size() - blocks, get_hash);
    }

    void look(bool in_touch = true)
    {
      if (!watch.tick(now, in_touch))
        return;
      ++looks;
      watch.look(top(), get_hash);
    }

    void wait(uint64_t seconds, bool in_touch = true)
    {
      for (; seconds > 0; --seconds)
      {
        now += std::chrono::seconds(1);
        look(in_touch);
      }
    }

    void live(uint64_t blocks, uint8_t branch = 0, uint64_t seconds = 60)
    {
      for (; blocks > 0; --blocks)
      {
        mine(1, branch);
        wait(seconds);
      }
    }

    uint64_t firm() const { return watch.get_firm_height(top(), get_hash); }
    uint64_t followed() const { return watch.get_followed_time(top(), get_hash); }
  };
}

TEST(chain_watch, limits)
{
  EXPECT_EQ(OMBRE_REORG_LIMIT_BLOCKS, 600);
  EXPECT_EQ(OMBRE_REORG_LIMIT_SECONDS, 10 * HOUR);
}

TEST(chain_watch, ten_hours_and_600_blocks)
{
  node one;
  EXPECT_EQ(one.firm(), 0u);
  EXPECT_EQ(one.followed(), 0u);
  one.mine(5000); // a new node has fetched them
  one.look();     // and now it is in touch
  one.wait(10 * HOUR - 1);
  EXPECT_EQ(one.firm(), 0u);
  one.wait(1);
  EXPECT_EQ(one.firm(), 4400u);
  EXPECT_EQ(one.followed(), 10 * HOUR);

  // a block every two minutes: the 600 blocks decide, and not only once a minute
  for (int i = 0; i < 1000; ++i)
  {
    one.mine(1);
    EXPECT_EQ(one.firm(), 4401u + i);
    one.wait(120);
  }
  EXPECT_EQ(one.followed(), 10 * HOUR + 1000 * 120);
  EXPECT_LE(one.looks, 1 + 10 * 60 + 2000 + 1); // once a minute

  // 30 seconds: ten hours decide, up to the minute that it takes until a block is marked
  one.live(3000, 0, 30);
  EXPECT_EQ(one.top(), 9000u);
  EXPECT_GE(one.firm(), 9000u - 1200 - 2);
  EXPECT_LE(one.firm(), 9000u - 1200);
}

TEST(chain_watch, counts_only_the_time_in_touch)
{
  node one;
  one.mine(1000);
  one.look();
  one.wait(5 * HOUR);

  // nobody could have shown it anything: no peers for a day
  one.wait(24 * HOUR, false);
  EXPECT_EQ(one.firm(), 0u);
  EXPECT_EQ(one.followed(), 5 * HOUR);

  // the machine was asleep for a day, or the node was busy with something else
  one.wait(1);
  one.now += std::chrono::hours(24);
  one.look();
  EXPECT_EQ(one.firm(), 0u);
  EXPECT_LE(one.followed(), 5 * HOUR + 11);

  one.wait(5 * HOUR);
  EXPECT_EQ(one.firm(), 400u);

  // a clock that stands still or goes back changes nothing
  const uint64_t followed = one.followed();
  one.look();
  one.now -= std::chrono::hours(2);
  one.look();
  EXPECT_EQ(one.followed(), followed);
  one.wait(10);
  EXPECT_EQ(one.followed(), followed + 10);
}

TEST(chain_watch, another_chain)
{
  node one;
  one.mine(1000);
  one.look();
  one.live(1000, 0, 120);
  EXPECT_EQ(one.firm(), 1400u);

  // it undoes 500 blocks: those under them stay as old as they are, and what comes instead is new
  one.replace(500, 1000, 1);
  EXPECT_EQ(one.top(), 2500u);
  EXPECT_EQ(one.firm(), 1500u);
  one.wait(10 * HOUR - 1);
  EXPECT_EQ(one.firm(), 1500u);
  one.wait(61); // it takes up to a minute until a block is marked
  EXPECT_EQ(one.firm(), 1900u);

  // the last blocks give way to others every minute, so no block at the top ever stays, but those under them do
  one.live(700, 1);
  for (int i = 0; i < 1000; ++i)
  {
    one.replace(2, 3, i % 200 + 2);
    one.wait(60);
  }
  EXPECT_EQ(one.top(), 4200u);
  EXPECT_GE(one.firm(), 3600u - 4);
  EXPECT_EQ(one.followed(), 10 * HOUR + 60 + 1700 * 60 - 600); // 1,000 blocks at once count as "at once" for ten minutes
}

TEST(chain_watch, ten_hours_without_a_break)
{
  // Two chains have the most work in turns. While this goes on, the blocks of neither become firm: otherwise some nodes would
  // stay with one of them and some with the other.
  node one;
  one.mine(1000);
  one.look();
  one.live(700, 0, 120);
  const uint64_t firm = one.firm();
  EXPECT_EQ(firm, 1100u);
  std::vector<crypto::hash> chain = one.chain, other(chain.begin(), chain.begin() + 1401);
  for (int i = 0; i < 20; ++i)
  {
    one.watch.forget_from(1401, one.get_hash);
    std::swap(one.chain, other);
    one.mine(100, i % 2 + 1);
    one.wait(9 * HOUR);
    EXPECT_LE(one.firm(), 1400u);
    EXPECT_GE(one.firm(), firm);
  }
  EXPECT_EQ(one.firm(), 1400u);
  one.wait(HOUR + 60);
  EXPECT_EQ(one.firm(), one.top() - 600);
}

TEST(chain_watch, no_way_down_step_by_step)
{
  // A chain of 400 blocks may have more work than one of 600, so the top block may go down with every switch
  node one;
  one.mine(5000);
  one.look();
  one.live(1000, 0, 120);
  EXPECT_EQ(one.top(), 6000u);
  EXPECT_EQ(one.firm(), 5400u);
  one.replace(600, 400, 1);
  EXPECT_EQ(one.top(), 5800u);
  EXPECT_EQ(one.firm(), 5400u);
  one.wait(30 * HOUR);
  EXPECT_EQ(one.firm(), 5400u);
  one.live(200, 1, 120);
  EXPECT_EQ(one.firm(), 5400u);
  one.live(1, 1, 120);
  EXPECT_EQ(one.firm(), 5401u);
}

TEST(chain_watch, firm_blocks_that_go_all_the_same)
{
  // a checkpoint is on another chain with fewer blocks, or the operator pops them
  node one;
  one.mine(5000);
  one.look();
  one.live(1000, 0, 120);
  EXPECT_EQ(one.firm(), 5400u);
  const std::vector<crypto::hash> chain = one.chain;
  one.replace(1000, 300, 1);
  EXPECT_EQ(one.top(), 5300u);
  EXPECT_EQ(one.firm(), 5000u); // the last one that both chains have
  one.live(200, 1, 120);
  EXPECT_EQ(one.firm(), 5000u);

  // the same blocks again are new
  one.chain = chain;
  one.watch.forget_from(5001, one.get_hash);
  one.look();
  one.wait(10 * HOUR - 1);
  EXPECT_EQ(one.firm(), 5000u);
  one.wait(61);
  EXPECT_EQ(one.firm(), 5400u);

  // down to the genesis block
  one.replace(6000, 0);
  EXPECT_EQ(one.top(), 0u);
  EXPECT_EQ(one.firm(), 0u);
  one.look();
  one.mine(1000);
  one.wait(10 * HOUR + 61);
  EXPECT_EQ(one.firm(), 400u);
}

TEST(chain_watch, another_program_has_changed_the_database)
{
  temporary_file file;
  node one;
  one.watch.load(file.path, one.get_hash);
  one.mine(1000);
  one.look();
  one.live(1000, 0, 120);
  EXPECT_EQ(one.firm(), 1400u);
  one.watch.store();

  // some blocks at the top are gone
  node next;
  next.chain.assign(one.chain.begin(), one.chain.end() - 300);
  next.watch.load(file.path, next.get_hash);
  EXPECT_EQ(next.firm(), 1400u);
  next.look();
  next.live(700, 1, 120);
  EXPECT_EQ(next.firm(), next.top() - 600);

  // So is the firm one: nothing is known then. The new chain is shorter than the old one.
  next.chain.assign(one.chain.begin(), one.chain.begin() + 1300);
  next.mine(600, 2);
  next.watch.load(file.path, next.get_hash);
  EXPECT_EQ(next.firm(), 0u);
  next.look();
  EXPECT_EQ(next.firm(), 0u);
  next.wait(10 * HOUR);
  EXPECT_EQ(next.firm(), next.top() - 600);
}

TEST(chain_watch, another_database_and_a_switch_before_the_first_look)
{
  temporary_file file;
  node one;
  one.watch.load(file.path, one.get_hash);
  one.mine(1000);
  one.look();
  one.live(1000, 0, 120);

  // The file is of a chain that this database does not have. Before the node is in touch with anybody, blocks leave the main
  // chain, under the old firm one or above it. What stays is as new as everything else.
  for (const uint64_t gone : {100, 1000, 1600})
  {
    one.watch.store();
    node next;
    next.mine(2000, 1);
    next.watch.load(file.path, next.get_hash);
    next.replace(gone, gone + 1, 2);
    EXPECT_EQ(next.firm(), 0u) << gone;
    next.look();
    next.wait(10 * HOUR - 1);
    EXPECT_EQ(next.firm(), 0u) << gone;
    next.wait(1);
    EXPECT_EQ(next.firm(), next.top() - 600) << gone;
  }

  // with its own database, the last block that stays is as old as it is
  one.watch.store();
  node next;
  next.chain = one.chain;
  next.watch.load(file.path, next.get_hash);
  next.replace(1000, 1001, 2);
  EXPECT_EQ(next.firm(), 1000u);
}

TEST(chain_watch, follows_block_by_block)
{
  node one;
  one.mine(1000);
  one.look();
  one.live(700);
  EXPECT_EQ(one.followed(), 700 * 60u);

  // no peers for an hour and a half
  one.wait(5400, false);
  one.mine(90);
  EXPECT_EQ(one.followed(), 700 * 60u);
  one.wait(61);
  EXPECT_EQ(one.followed(), 701 * 60u);

  // two hours are too long, and it says so at once, not only when it looks the next time
  one.wait(7200, false);
  one.mine(120);
  EXPECT_EQ(one.followed(), 0u);
  one.wait(1);
  EXPECT_EQ(one.followed(), 0u);

  // a slow machine that catches up with 40 blocks a minute
  one.live(700);
  EXPECT_GE(one.followed(), 11 * HOUR);
  for (int i = 0; i < 20; ++i)
  {
    one.mine(40);
    one.wait(60);
  }
  EXPECT_LE(one.followed(), 60u);

  // another chain takes the place of 100 blocks, and then of 101
  one.live(700);
  const uint64_t followed = one.followed();
  EXPECT_GE(followed, 11 * HOUR);
  one.replace(100, 100, 1);
  EXPECT_EQ(one.followed(), followed);
  one.wait(60);
  EXPECT_EQ(one.followed(), followed + 60);
  one.live(200);
  one.replace(101, 50, 2);
  EXPECT_EQ(one.followed(), 0u);
  one.wait(60);
  EXPECT_LE(one.followed(), 60u);
}

TEST(chain_watch, keeps_the_count_in_a_file)
{
  temporary_file file;
  node one;
  one.watch.load(file.path, one.get_hash);
  one.mine(1000);
  one.look();
  one.live(700);
  one.watch.store();
  const uint64_t firm = one.firm(), followed = one.followed();
  EXPECT_EQ(firm, 1100u);

  // days later, and no block has come
  node next;
  next.chain = one.chain;
  next.watch.load(file.path, next.get_hash);
  EXPECT_EQ(next.firm(), firm);
  EXPECT_EQ(next.followed(), followed);
  next.look();
  next.wait(60);
  EXPECT_EQ(next.followed(), followed + 60);
  EXPECT_EQ(next.firm(), firm);

  // 200 more have come, so it has to catch up; but the old ones are still old
  node later;
  later.chain = one.chain;
  later.mine(200);
  later.watch.load(file.path, later.get_hash);
  EXPECT_EQ(later.followed(), 0u);
  later.look();
  EXPECT_EQ(later.followed(), 0u);
  EXPECT_EQ(later.firm(), firm);
  later.wait(9 * HOUR);
  EXPECT_EQ(later.firm(), 1300u);

  // the database belongs to another chain, or is empty
  node other;
  other.mine(3000, 7);
  other.watch.load(file.path, other.get_hash);
  EXPECT_EQ(other.firm(), 0u);
  other.look();
  EXPECT_EQ(other.followed(), 0u);
  EXPECT_EQ(other.firm(), 0u);
  node empty;
  empty.watch.load(file.path, empty.get_hash);
  EXPECT_EQ(empty.firm(), 0u);
  EXPECT_EQ(empty.followed(), 0u);
  empty.look();
  EXPECT_EQ(empty.followed(), 0u);

  // it is written every ten minutes, so a crash costs no more
  node again;
  again.chain = one.chain;
  again.watch.load(file.path, again.get_hash);
  again.look();
  again.live(25);
  node crashed;
  crashed.chain = again.chain;
  crashed.watch.load(file.path, crashed.get_hash);
  EXPECT_GE(crashed.followed() + 600, again.followed());
  EXPECT_GE(crashed.firm() + 11, again.firm());
  EXPECT_LE(boost::filesystem::file_size(file.path), 40 * 1024u);

  // and at once when blocks have gone
  again.replace(20, 21, 3);
  crashed.chain = again.chain;
  crashed.watch.load(file.path, crashed.get_hash);
  EXPECT_EQ(crashed.followed(), again.followed());
  EXPECT_EQ(crashed.firm(), again.firm());
}

TEST(chain_watch, damaged_file)
{
  temporary_file file;
  node one;
  one.watch.load(file.path, one.get_hash);
  one.mine(1000);
  one.look();
  one.live(700);
  one.watch.store();
  std::string good;
  ASSERT_TRUE(epee::file_io_utils::load_file_to_string(file.path, good));

  std::vector<std::string> bad{"", "x", good.substr(1), good.substr(0, good.size() - 1), good + "x", good.substr(0, 72), good.substr(0, 104), std::string(good.size(), '\0')};
  for (size_t size : {0, 8, 71, 73, 72 + 47, 72 + 49}) // the wrong size with the right checksum
  {
    bad.push_back(good.substr(0, size));
    const crypto::hash sum = crypto::cn_fast_hash(bad.back().data(), size);
    bad.back().append(sum.data, sizeof(sum));
  }
  for (size_t at : {0, 8, 16, 24, 32, 40, 72, 80, 112})
  {
    bad.push_back(good);
    bad.back()[at] ^= 1;
  }
  for (const std::string &blob : bad)
  {
    ASSERT_TRUE(epee::file_io_utils::save_string_to_file(file.path, blob));
    node next;
    next.chain = one.chain;
    next.watch.load(file.path, next.get_hash);
    EXPECT_EQ(next.firm(), 0u);
    EXPECT_EQ(next.followed(), 0u);
    next.look();
    next.wait(10 * HOUR);
    EXPECT_EQ(next.firm(), next.top() - 600); // it begins again, and that works
  }

  ASSERT_TRUE(epee::file_io_utils::save_string_to_file(file.path, good));
  node next;
  next.chain = one.chain;
  next.watch.load(file.path, next.get_hash);
  EXPECT_EQ(next.firm(), one.firm());
}
