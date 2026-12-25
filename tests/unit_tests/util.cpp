// Copyright (c) 2023-2023, The Monero Project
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
#include <atomic>
#include <chrono>
#include <csignal>
#include <thread>
#include <vector>

#ifndef _WIN32
#include <unistd.h>
#endif

#include "gtest/gtest.h"

#include "common/util.h"

TEST(LocalAddress, localhost) { ASSERT_TRUE(tools::is_local_address("localhost")); }
TEST(LocalAddress, localhost_port) { ASSERT_TRUE(tools::is_local_address("localhost:18081")); }
TEST(LocalAddress, localhost_suffix) { ASSERT_TRUE(tools::is_local_address("test.localhost")); }
TEST(LocalAddress, loopback) { ASSERT_TRUE(tools::is_local_address("127.0.0.1")); }
TEST(LocalAddress, loopback_port) { ASSERT_TRUE(tools::is_local_address("127.0.0.1:18081")); }
TEST(LocalAddress, loopback_protocol) { ASSERT_TRUE(tools::is_local_address("http://127.0.0.1")); }
TEST(LocalAddress, loopback_hi) { ASSERT_TRUE(tools::is_local_address("127.255.255.255")); }
TEST(LocalAddress, loopback_lo) { ASSERT_TRUE(tools::is_local_address("127.0.0.0")); }
TEST(LocalAddress, loopback_ipv6) { ASSERT_TRUE(tools::is_local_address("[0:0:0:0:0:0:0:1]")); }

TEST(LocalAddress, onion) { ASSERT_FALSE(tools::is_local_address("vww6ybal4bd7szmgncyruucpgfkqahzddi37ktceo3ah7ngmcopnpyyd.onion")); }
TEST(LocalAddress, i2p) { ASSERT_FALSE(tools::is_local_address("xmrto2bturnore26xmrto2bturnore26xmrto2bturnore26xmr2.b32.i2p")); }
TEST(LocalAddress, valid_ip) { ASSERT_FALSE(tools::is_local_address("1.2.3.4")); }
TEST(LocalAddress, valid_ipv6) { ASSERT_FALSE(tools::is_local_address("[0:0:0:0:0:0:0:2]")); }
TEST(LocalAddress, valid_domain) { ASSERT_FALSE(tools::is_local_address("getmonero.org")); }
TEST(LocalAddress, local_prefix) { ASSERT_FALSE(tools::is_local_address("localhost.com")); }
TEST(LocalAddress, invalid) { ASSERT_FALSE(tools::is_local_address("test")); }
TEST(LocalAddress, empty) { ASSERT_FALSE(tools::is_local_address("")); }

#ifndef _WIN32
// install() and ignore() change what the two signals do to the whole program: the later tests get that back as it was.
class signal_handler : public ::testing::Test
{
protected:
  void SetUp() override
  {
    sigaction(SIGINT, nullptr, &m_int);
    sigaction(SIGTERM, nullptr, &m_term);
    sigaction(SIGPIPE, nullptr, &m_pipe);
    alarm(60); // what goes wrong here waits for ever
  }

  void TearDown() override
  {
    alarm(0);
    tools::signal_handler::ignore(); // the handler uses what has gone with the test
    sigaction(SIGINT, &m_int, nullptr);
    sigaction(SIGTERM, &m_term, nullptr);
    sigaction(SIGPIPE, &m_pipe, nullptr);
  }

private:
  struct sigaction m_int, m_term, m_pipe;
};

TEST_F(signal_handler, runs_until_ignore)
{
  std::vector<int> got;
  got.reserve(4);
  ASSERT_TRUE(tools::signal_handler::install([&got](int type) { got.push_back(type); }));
  ASSERT_EQ(0, raise(SIGTERM));
  ASSERT_EQ(0, raise(SIGINT));
  const std::vector<int> both{SIGTERM, SIGINT};
  EXPECT_EQ(both, got);
  tools::signal_handler::ignore();
  ASSERT_EQ(0, raise(SIGTERM));
  ASSERT_EQ(0, raise(SIGINT));
  EXPECT_EQ(both, got);
}

// Sends a signal whenever it is copied, and install() copies a handler to the place where it is kept
struct sends_when_copied
{
  explicit sends_when_copied(std::vector<int> &got): m_got(got) {}
  sends_when_copied(const sends_when_copied &other): m_got(other.m_got) { raise(SIGTERM); }
  sends_when_copied(sends_when_copied &&) = default;
  void operator()(int type) const { m_got.push_back(type); }

  std::vector<int> &m_got;
};

TEST_F(signal_handler, gets_a_signal_that_comes_during_install)
{
  std::vector<int> first, second;
  first.reserve(4);
  second.reserve(4);
  const std::vector<int> once{SIGTERM};
  ASSERT_TRUE(tools::signal_handler::install(sends_when_copied(first)));
  EXPECT_EQ(once, first);
  // ombre-wallet-rpc installs three, one after the other
  ASSERT_TRUE(tools::signal_handler::install(sends_when_copied(second)));
  EXPECT_EQ(once, first);
  EXPECT_EQ(once, second);
}

TEST_F(signal_handler, one_signal_does_not_interrupt_the_other)
{
  int inside = 0, deepest = 0, calls = 0;
  ASSERT_TRUE(tools::signal_handler::install([&](int type) {
    ++calls;
    deepest = std::max(deepest, ++inside);
    if (type == SIGINT)
      raise(SIGTERM); // comes when this handler has ended
    --inside;
  }));
  ASSERT_EQ(0, raise(SIGINT));
  EXPECT_EQ(2, calls);
  EXPECT_EQ(1, deepest);
}

TEST_F(signal_handler, runs_in_the_thread_that_installed_it)
{
  const std::thread::id here = std::this_thread::get_id();
  std::atomic<int> calls(0), elsewhere(0);
  ASSERT_TRUE(tools::signal_handler::install([&](int) {
    ++calls;
    if (std::this_thread::get_id() != here)
      ++elsewhere;
  }));
  std::thread other([] {
    raise(SIGTERM);
    raise(SIGINT);
  });
  other.join();
  for (int i = 0; i < 10000 && calls < 2; ++i)
    std::this_thread::sleep_for(std::chrono::milliseconds(1));
  EXPECT_EQ(2, calls);
  EXPECT_EQ(0, elsewhere);
}

TEST_F(signal_handler, may_wait_for_a_thread_that_gets_the_next_signal)
{
  // as in ombre-wallet-cli, where it waits for the thread that reads the console
  std::atomic<bool> running(false);
  std::thread reader([&running] {
    while (!running)
      std::this_thread::yield();
    raise(SIGTERM);
  });
  std::vector<int> got;
  got.reserve(4);
  ASSERT_TRUE(tools::signal_handler::install([&](int type) {
    got.push_back(type);
    running = true;
    if (reader.joinable())
      reader.join();
  }));
  ASSERT_EQ(0, raise(SIGINT));
  const std::vector<int> both{SIGINT, SIGTERM};
  EXPECT_EQ(both, got);
}
#endif
