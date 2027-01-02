// Copyright (c) 2014-2022, The Monero Project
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
//
// Parts of this file are originally copyright (c) 2012-2013 The Cryptonote developers

#include "gtest/gtest.h"
#include "cryptonote_core/cryptonote_core.h"
#include "p2p/net_node.h"
#include "p2p/net_node.inl"
#include "cryptonote_core/i_core_events.h"
#include "cryptonote_protocol/cryptonote_protocol_handler.h"
#include "cryptonote_protocol/cryptonote_protocol_handler.inl"
#include "net/i2p_address.h"
#include "net/tor_address.h"
#include "unit_tests_utils.h"
#include <algorithm>
#include <array>
#include <condition_variable>
#include <cstring>
#include <thread>

#define MAKE_IPV4_ADDRESS(a,b,c,d) epee::net_utils::ipv4_network_address{MAKE_IP(a,b,c,d),0}
#define MAKE_IPV4_ADDRESS_PORT(a,b,c,d,e) epee::net_utils::ipv4_network_address{MAKE_IP(a,b,c,d),e}
#define MAKE_IPV4_SUBNET(a,b,c,d,e) epee::net_utils::ipv4_network_subnet{MAKE_IP(a,b,c,d),e}

namespace
{
  epee::net_utils::network_address make_ipv6(const char* ip)
  {
    return epee::net_utils::ipv6_network_address{boost::asio::ip::make_address_v6(ip), 18080};
  }

  boost::filesystem::path create_temp_dir()
  {
    boost::system::error_code ec;
    auto path = boost::filesystem::temp_directory_path() / boost::filesystem::unique_path("daemon-%%%%%%%%%%%%%%%%", ec);
    if (ec)
      return boost::filesystem::path{};
    auto success = boost::filesystem::create_directory(path, ec);
    if (!ec && success)
      return path;
    return boost::filesystem::path{};
  }
}

namespace cryptonote {
  class blockchain_storage;
}

class test_core : public cryptonote::i_core_events
{
public:
  virtual bool is_synchronized() const final { return true; }
  void on_synchronized(){}
  void safesyncmode(const bool){}
  virtual uint64_t get_current_blockchain_height() const override {return 1;}
  void set_target_blockchain_height(uint64_t) {}
  bool init(const boost::program_options::variables_map& vm) {return true ;}
  bool deinit(){return true;}
  bool get_short_chain_history(std::list<crypto::hash>& ids, uint64_t& current_height) const { return true; }
  bool have_block(const crypto::hash& id, int *where = NULL) const {return false;}
  bool have_block_unlocked(const crypto::hash& id, int *where = NULL) const {return false;}
  void get_blockchain_top(uint64_t& height, crypto::hash& top_id)const{height=0;top_id=crypto::null_hash;}
  void get_blockchain_top(uint64_t& height, crypto::hash& top_id, cryptonote::difficulty_type& cumulative_difficulty)const{height=0;top_id=crypto::null_hash;cumulative_difficulty=0;}
  bool handle_incoming_tx(const cryptonote::blobdata& tx_blob, cryptonote::tx_verification_context& tvc, cryptonote::relay_method tx_relay, bool relayed) { return true; }
  bool handle_single_incoming_block(const cryptonote::blobdata& block_blob, const cryptonote::block *b, cryptonote::block_verification_context& bvc, cryptonote::pool_supplement& extra_block_txs, bool update_miner_blocktemplate = true) { return true; }
  bool handle_incoming_block(const cryptonote::blobdata& block_blob, const cryptonote::block *block, cryptonote::block_verification_context& bvc, bool update_miner_blocktemplate = true) { return true; }
  bool handle_incoming_block(const cryptonote::blobdata& block_blob, const cryptonote::block *block, cryptonote::block_verification_context& bvc, cryptonote::pool_supplement& extra_block_txs, bool update_miner_blocktemplate = true) { return true; }
  void pause_mine(){}
  void resume_mine(){}
  bool on_idle(){return true;}
  bool find_blockchain_supplement(const std::list<crypto::hash>& qblock_ids, bool clip_pruned, cryptonote::NOTIFY_RESPONSE_CHAIN_ENTRY::request& resp){return true;}
  bool handle_get_objects(cryptonote::NOTIFY_REQUEST_GET_OBJECTS::request& arg, cryptonote::NOTIFY_RESPONSE_GET_OBJECTS::request& rsp, cryptonote::cryptonote_connection_context& context){return true;}
  cryptonote::blockchain_storage &get_blockchain_storage() { throw std::runtime_error("Called invalid member function: please never call get_blockchain_storage on the TESTING class test_core."); }
  bool get_test_drop_download() const {return true;}
  bool get_test_drop_download_height() const {return true;}
  bool prepare_handle_incoming_blocks(const std::vector<cryptonote::block_complete_entry>  &blocks_entry, std::vector<cryptonote::block> &blocks) { return true; }
  bool cleanup_handle_incoming_blocks(bool force_sync = false) { return true; }
  bool check_incoming_block_size(const cryptonote::blobdata& block_blob) const { return true; }
  bool update_checkpoints(const bool skip_dns = false) { return true; }
  uint64_t get_target_blockchain_height() const { return 1; }
  size_t get_block_sync_size(uint64_t height) const { return BLOCKS_SYNCHRONIZING_DEFAULT_COUNT; }
  virtual void on_transactions_relayed(epee::span<const cryptonote::blobdata> tx_blobs, cryptonote::relay_method tx_relay) {}
  cryptonote::network_type get_nettype() const { return cryptonote::MAINNET; }
  bool get_pool_transaction(const crypto::hash& id, cryptonote::blobdata& tx_blob, cryptonote::relay_category tx_category) const { return false; }
  bool pool_has_tx(const crypto::hash &txid) const { return false; }
  bool get_blocks(uint64_t start_offset, size_t count, std::vector<std::pair<cryptonote::blobdata, cryptonote::block>>& blocks, std::vector<cryptonote::blobdata>& txs) const { return false; }
  bool get_transactions(const std::vector<crypto::hash>& txs_ids, std::vector<cryptonote::blobdata>& txs, std::vector<crypto::hash>& missed_txs, bool pruned = false) const { return false; }
  bool get_transactions(const std::vector<crypto::hash>& txs_ids, std::vector<cryptonote::transaction>& txs, std::vector<crypto::hash>& missed_txs) const { return false; }
  bool get_block_by_hash(const crypto::hash &h, cryptonote::block &blk, bool *orphan = NULL) const { return false; }
  uint8_t get_ideal_hard_fork_version() const { return 0; }
  uint8_t get_ideal_hard_fork_version(uint64_t height) const { return 0; }
  uint8_t get_hard_fork_version(uint64_t height) const { return 0; }
  uint64_t get_earliest_ideal_height_for_version(uint8_t version) const { return 0; }
  cryptonote::difficulty_type get_block_cumulative_difficulty(uint64_t height) const { return 0; }
  uint64_t prevalidate_block_hashes(uint64_t height, const std::vector<crypto::hash> &hashes, const std::vector<uint64_t> &weights) { return 0; }
  bool pad_transactions() { return false; }
  uint32_t get_blockchain_pruning_seed() const { return 0; }
  bool prune_blockchain(uint32_t pruning_seed = 0) { return true; }
  bool is_within_compiled_block_hash_area(uint64_t height) const { return false; }
  bool has_block_weights(uint64_t height, uint64_t nblocks) const { return false; }
  bool get_txpool_complement(const std::vector<crypto::hash> &hashes, std::vector<cryptonote::blobdata> &txes) { return false; }
  bool get_pool_transaction_hashes(std::vector<crypto::hash>& txs, bool include_unrelayed_txes = true) const { return false; }
  crypto::hash get_block_id_by_height(uint64_t height) const { return crypto::null_hash; }
  cryptonote::signed_checkpoints::verdict handle_checkpoint(const cryptonote::blobdata& record, const boost::uuids::uuid& source, std::string& reason) { return cryptonote::signed_checkpoints::verdict::ignored; }
  uint64_t get_last_checkpoint(cryptonote::blobdata* record = NULL) const { return 0; }
  uint64_t get_final_checkpoint_height() const { return 0; }
  void watch_chain(bool in_touch) {}
  void stop() {}
};

typedef nodetool::node_server<cryptonote::t_cryptonote_protocol_handler<test_core>> Server;

static bool is_blocked(Server &server, const epee::net_utils::network_address &address, time_t *t = NULL)
{
  std::map<std::string, time_t> hosts = server.get_blocked_hosts();
  for (auto rec: hosts)
  {
    if (rec.first == address.host_str())
    {
      if (t)
        *t = rec.second;
      return true;
    }
  }

  if (address.get_type_id() != epee::net_utils::address_type::ipv4)
    return false;
  
  const epee::net_utils::ipv4_network_address ipv4_address = address.as<epee::net_utils::ipv4_network_address>();

  // check if in a blocked ipv4 subnet
  const std::map<epee::net_utils::ipv4_network_subnet, time_t> subnets = server.get_blocked_subnets();
  for (const auto &subnet : subnets)
    if (subnet.first.matches(ipv4_address))
      return true;

  return false;
}

TEST(node_server, p2p_connection_limit_ipv6_by_64)
{
  const epee::net_utils::network_address ipv6_a{
    epee::net_utils::ipv6_network_address{
      boost::asio::ip::make_address_v6("2001:db8:abcd:1234:1111:2222:3333:4444"), 18080
    }
  };
  const epee::net_utils::network_address ipv6_b{
    epee::net_utils::ipv6_network_address{
      boost::asio::ip::make_address_v6("2001:db8:abcd:1234:ffff:eeee:dddd:cccc"), 18080
    }
  };
  const epee::net_utils::network_address ipv6_c{
    epee::net_utils::ipv6_network_address{
      boost::asio::ip::make_address_v6("2001:db8:abcd:1235::1"), 18080
    }
  };

  EXPECT_TRUE(nodetool::is_same_p2p_connection_limit_host(ipv6_a, ipv6_b));
  EXPECT_FALSE(nodetool::is_same_p2p_connection_limit_host(ipv6_a, ipv6_c));

  const epee::net_utils::network_address loopback_a{
    epee::net_utils::ipv6_network_address{boost::asio::ip::address_v6::loopback(), 18080}
  };
  const epee::net_utils::network_address loopback_b{
    epee::net_utils::ipv6_network_address{boost::asio::ip::make_address_v6("::2"), 18080}
  };
  EXPECT_FALSE(nodetool::is_same_p2p_connection_limit_host(loopback_a, loopback_b));

  const epee::net_utils::network_address link_local_a{
    epee::net_utils::ipv6_network_address{boost::asio::ip::make_address_v6("fe80::1"), 18080}
  };
  const epee::net_utils::network_address link_local_b{
    epee::net_utils::ipv6_network_address{boost::asio::ip::make_address_v6("fe80::2"), 18080}
  };
  EXPECT_FALSE(nodetool::is_same_p2p_connection_limit_host(link_local_a, link_local_b));

  const epee::net_utils::network_address unique_local_a{
    epee::net_utils::ipv6_network_address{boost::asio::ip::make_address_v6("fc00::1"), 18080}
  };
  const epee::net_utils::network_address unique_local_b{
    epee::net_utils::ipv6_network_address{boost::asio::ip::make_address_v6("fc00::2"), 18080}
  };
  EXPECT_FALSE(nodetool::is_same_p2p_connection_limit_host(unique_local_a, unique_local_b));

  const epee::net_utils::network_address unique_local_c{
    epee::net_utils::ipv6_network_address{boost::asio::ip::make_address_v6("fd00::1"), 18080}
  };
  const epee::net_utils::network_address unique_local_d{
    epee::net_utils::ipv6_network_address{boost::asio::ip::make_address_v6("fd00::2"), 18080}
  };
  EXPECT_FALSE(nodetool::is_same_p2p_connection_limit_host(unique_local_c, unique_local_d));

  const epee::net_utils::network_address multicast_a{
    epee::net_utils::ipv6_network_address{boost::asio::ip::make_address_v6("ff00::1"), 18080}
  };
  const epee::net_utils::network_address multicast_b{
    epee::net_utils::ipv6_network_address{boost::asio::ip::make_address_v6("ff00::2"), 18080}
  };
  EXPECT_FALSE(nodetool::is_same_p2p_connection_limit_host(multicast_a, multicast_b));

  const epee::net_utils::network_address site_local_a{
    epee::net_utils::ipv6_network_address{boost::asio::ip::make_address_v6("fec0::1"), 18080}
  };
  const epee::net_utils::network_address site_local_b{
    epee::net_utils::ipv6_network_address{boost::asio::ip::make_address_v6("fec0::2"), 18080}
  };
  EXPECT_FALSE(nodetool::is_same_p2p_connection_limit_host(site_local_a, site_local_b));

  const epee::net_utils::network_address ipv4_a{MAKE_IPV4_ADDRESS_PORT(203, 0, 113, 1, 18080)};
  const epee::net_utils::network_address ipv4_b{MAKE_IPV4_ADDRESS_PORT(203, 0, 113, 2, 18080)};
  EXPECT_FALSE(nodetool::is_same_p2p_connection_limit_host(ipv4_a, ipv4_b));

  boost::asio::ip::address_v6::bytes_type bytes_a = {};
  bytes_a[10] = 0xff;
  bytes_a[11] = 0xff;
  bytes_a[12] = 203;
  bytes_a[13] = 0;
  bytes_a[14] = 113;
  bytes_a[15] = 1;
  const epee::net_utils::network_address mapped_a{
    epee::net_utils::ipv6_network_address{boost::asio::ip::address_v6{bytes_a}, 18080}
  };

  boost::asio::ip::address_v6::bytes_type bytes_b = bytes_a;
  bytes_b[15] = 2;
  const epee::net_utils::network_address mapped_b{
    epee::net_utils::ipv6_network_address{boost::asio::ip::address_v6{bytes_b}, 18080}
  };
  EXPECT_FALSE(nodetool::is_same_p2p_connection_limit_host(mapped_a, mapped_b));
}

TEST(node_server, peer_group)
{
  using nodetool::get_peer_group;
  const auto ipv4 = get_peer_group(MAKE_IPV4_ADDRESS(192, 0, 2, 1));
  const auto next_ipv4 = get_peer_group(MAKE_IPV4_ADDRESS(192, 0, 3, 1));
  ASSERT_TRUE(ipv4);
  ASSERT_TRUE(next_ipv4);
  EXPECT_TRUE(ipv4 == get_peer_group(MAKE_IPV4_ADDRESS(192, 0, 2, 254)));
  EXPECT_TRUE(ipv4 == get_peer_group(make_ipv6("::ffff:192.0.2.254")));
  EXPECT_FALSE(ipv4 == next_ipv4);

  const auto ipv6 = get_peer_group(make_ipv6("2001:db8:1::1"));
  const auto next_ipv6 = get_peer_group(make_ipv6("2001:db9::1"));
  ASSERT_TRUE(ipv6);
  ASSERT_TRUE(next_ipv6);
  EXPECT_TRUE(ipv6 == get_peer_group(make_ipv6("2001:db8:ffff::1")));
  EXPECT_FALSE(ipv6 == next_ipv6);

  // Unique-local IPv6 addresses also share a /32 pingback limit.
  const auto local = get_peer_group(make_ipv6("fd00:1:2::1"));
  ASSERT_TRUE(local);
  EXPECT_TRUE(local == get_peer_group(make_ipv6("fd00:1:3::2")));

  // The IPv4 subnet and IPv6 prefix both begin with c0 00 02 00.
  const auto ipv6_same_bytes = get_peer_group(make_ipv6("c000:200::1"));
  ASSERT_TRUE(ipv6_same_bytes);
  EXPECT_FALSE(ipv4 == ipv6_same_bytes);
  EXPECT_FALSE(get_peer_group(net::tor_address::unknown()));
  EXPECT_FALSE(get_peer_group(net::i2p_address::unknown()));
}

TEST(node_server, pending_pingbacks_per_host)
{
  nodetool::pending_pingbacks tracker;
  const epee::net_utils::network_address host{MAKE_IPV4_ADDRESS_PORT(203, 0, 113, 1, 18080)};
  const epee::net_utils::network_address other_port{MAKE_IPV4_ADDRESS_PORT(203, 0, 113, 1, 28080)};
  auto slot = tracker.reserve(host);
  ASSERT_TRUE(slot);
  EXPECT_FALSE(tracker.reserve(other_port));
  EXPECT_FALSE(tracker.reserve(make_ipv6("::ffff:203.0.113.1")));

  auto retained = slot;
  slot.reset();
  EXPECT_FALSE(tracker.reserve(host));
  retained->release();
  slot = tracker.reserve(other_port);
  ASSERT_TRUE(slot);
  retained->release();
  retained.reset();
  EXPECT_FALSE(tracker.reserve(host));
  slot.reset();
  EXPECT_TRUE(tracker.reserve(host));

  slot = tracker.reserve(make_ipv6("2001:db8:1:2::1"));
  ASSERT_TRUE(slot);
  EXPECT_FALSE(tracker.reserve(make_ipv6("2001:db8:1:2::2")));
  EXPECT_TRUE(tracker.reserve(make_ipv6("2001:db8:1:3::1")));
}

TEST(node_server, pending_pingbacks_per_group)
{
  using epee::net_utils::network_address;
  const auto check_limit = [](const std::array<network_address, 5>& group, const network_address& other_group) {
    SCOPED_TRACE(other_group.host_str());
    nodetool::pending_pingbacks tracker;
    std::array<decltype(tracker.reserve(other_group)), 4> slots;
    for (size_t i = 0; i < slots.size(); ++i)
    {
      slots[i] = tracker.reserve(group[i]);
      ASSERT_TRUE(slots[i]);
    }
    EXPECT_FALSE(tracker.reserve(group.back()));
    EXPECT_TRUE(tracker.reserve(other_group));
    slots.front()->release();
    EXPECT_TRUE(tracker.reserve(group.back()));
  };

  check_limit({MAKE_IPV4_ADDRESS(192, 0, 2, 1), MAKE_IPV4_ADDRESS(192, 0, 2, 2),
    MAKE_IPV4_ADDRESS(192, 0, 2, 3), make_ipv6("::ffff:192.0.2.4"), MAKE_IPV4_ADDRESS(192, 0, 2, 5)},
    MAKE_IPV4_ADDRESS(192, 0, 3, 1));
  check_limit({make_ipv6("2001:db8:1::1"), make_ipv6("2001:db8:2::1"), make_ipv6("2001:db8:3::1"),
    make_ipv6("2001:db8:4::1"), make_ipv6("2001:db8:5::1")}, make_ipv6("2001:db9::1"));
}

TEST(node_server, pending_pingbacks_total_limit)
{
  nodetool::pending_pingbacks tracker;
  const epee::net_utils::network_address extra_host{MAKE_IPV4_ADDRESS(192, 0, 2, 1)};
  std::array<decltype(tracker.reserve(extra_host)), 64> slots;
  for (unsigned i = 0; i < slots.size(); ++i)
  {
    slots[i] = tracker.reserve(MAKE_IPV4_ADDRESS(203, 0, i, 1));
    ASSERT_TRUE(slots[i]);
  }
  EXPECT_FALSE(tracker.reserve(extra_host));
  slots.back().reset();
  EXPECT_TRUE(tracker.reserve(extra_host));
}

TEST(node_server, pending_pingbacks_shutdown)
{
  const auto reserve_and_stop = [] {
    nodetool::pending_pingbacks tracker;
    auto slot = tracker.reserve(MAKE_IPV4_ADDRESS(203, 0, 113, 1));
    tracker.stop();
    EXPECT_FALSE(tracker.reserve(MAKE_IPV4_ADDRESS(203, 0, 113, 2)));
    return slot;
  };

  auto slot = reserve_and_stop();
  ASSERT_TRUE(slot);
  slot->release();
}

namespace
{
  using path_t = boost::filesystem::path;
  using ec_t = boost::system::error_code;

  path_t create_temp_dir(const char* pattern)
  {
    ec_t ec;
    path_t path = boost::filesystem::temp_directory_path() / boost::filesystem::unique_path(pattern, ec);
    if (ec)
      return path_t{};

    const bool success = boost::filesystem::create_directory(path, ec);
    if (!ec && success)
      return path;

    return path_t{};
  }

  void remove_tree(const path_t& path)
  {
    ec_t ec;
    boost::filesystem::remove_all(path, ec);
  }

  boost::program_options::variables_map make_regtest_options(const path_t& dir)
  {
    boost::program_options::options_description desc;
    cryptonote::core::init_options(desc);
    Server::init_options(desc);

    std::vector<std::string> args{
      "--regtest",
      "--p2p-bind-ip=127.0.0.1",
      "--out-peers=0",
      "--in-peers=0",
      "--data-dir",
      dir.string(),
      "--check-updates=disabled",
      "--disable-dns-checkpoints",
      "--offline",
    };

    boost::program_options::variables_map vm;
    boost::program_options::store(
      boost::program_options::command_line_parser(args).options(desc).run(),
      vm
    );
    boost::program_options::notify(vm);
    return vm;
  }

  nodetool::peerlist_entry make_peer(const epee::net_utils::network_address& address, const nodetool::peerid_type id, const int64_t last_seen)
  {
    nodetool::peerlist_entry peer = AUTO_VAL_INIT(peer);
    peer.adr = address;
    peer.id = id;
    peer.last_seen = last_seen;
    return peer;
  }
}

TEST(ban, add)
{
  test_core pr_core;
  cryptonote::t_cryptonote_protocol_handler<test_core> cprotocol(pr_core, NULL);
  Server server(cprotocol);
  cprotocol.set_p2p_endpoint(&server);

  // starts empty
  ASSERT_TRUE(server.get_blocked_hosts().empty());
  ASSERT_FALSE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,4)));
  ASSERT_FALSE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,5)));

  // add an IP
  ASSERT_TRUE(server.block_host(MAKE_IPV4_ADDRESS(1,2,3,4)));
  ASSERT_TRUE(server.get_blocked_hosts().size() == 1);
  ASSERT_TRUE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,4)));
  ASSERT_FALSE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,5)));

  // add the same, should not change
  ASSERT_TRUE(server.block_host(MAKE_IPV4_ADDRESS(1,2,3,4)));
  ASSERT_TRUE(server.get_blocked_hosts().size() == 1);
  ASSERT_TRUE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,4)));
  ASSERT_FALSE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,5)));

  // remove an unblocked IP, should not change
  ASSERT_FALSE(server.unblock_host(MAKE_IPV4_ADDRESS(1,2,3,5)));
  ASSERT_TRUE(server.get_blocked_hosts().size() == 1);
  ASSERT_TRUE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,4)));
  ASSERT_FALSE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,5)));

  // remove the IP, ends up empty
  ASSERT_TRUE(server.unblock_host(MAKE_IPV4_ADDRESS(1,2,3,4)));
  ASSERT_TRUE(server.get_blocked_hosts().size() == 0);
  ASSERT_FALSE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,4)));
  ASSERT_FALSE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,5)));

  // remove the IP from an empty list, still empty
  ASSERT_FALSE(server.unblock_host(MAKE_IPV4_ADDRESS(1,2,3,4)));
  ASSERT_TRUE(server.get_blocked_hosts().size() == 0);
  ASSERT_FALSE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,4)));
  ASSERT_FALSE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,5)));

  // add two for known amounts of time, they're both blocked
  ASSERT_TRUE(server.block_host(MAKE_IPV4_ADDRESS(1,2,3,4), 1));
  ASSERT_TRUE(server.block_host(MAKE_IPV4_ADDRESS(1,2,3,5), 3));
  ASSERT_TRUE(server.get_blocked_hosts().size() == 2);
  ASSERT_TRUE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,4)));
  ASSERT_TRUE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,5)));
  ASSERT_TRUE(server.unblock_host(MAKE_IPV4_ADDRESS(1,2,3,4)));
  ASSERT_TRUE(server.unblock_host(MAKE_IPV4_ADDRESS(1,2,3,5)));

  // these tests would need to call is_remote_ip_allowed, which is private
#if 0
  // after two seconds, the first IP is unblocked, but not the second yet
  sleep(2);
  ASSERT_TRUE(server.get_blocked_hosts().size() == 1);
  ASSERT_FALSE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,4)));
  ASSERT_TRUE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,5)));

  // after two more seconds, the second IP is also unblocked
  sleep(2);
  ASSERT_TRUE(server.get_blocked_hosts().size() == 0);
  ASSERT_FALSE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,4)));
  ASSERT_FALSE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,5)));
#endif

  // add an IP again, then re-ban for longer, then shorter
  time_t t;
  ASSERT_TRUE(server.block_host(MAKE_IPV4_ADDRESS(1,2,3,4), 2));
  ASSERT_TRUE(server.get_blocked_hosts().size() == 1);
  ASSERT_TRUE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,4), &t));
  ASSERT_FALSE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,5)));
  ASSERT_TRUE(t >= 1);
  ASSERT_TRUE(server.block_host(MAKE_IPV4_ADDRESS(1,2,3,4), 9));
  ASSERT_TRUE(server.get_blocked_hosts().size() == 1);
  ASSERT_TRUE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,4), &t));
  ASSERT_FALSE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,5)));
  ASSERT_TRUE(t >= 8);
  ASSERT_TRUE(server.block_host(MAKE_IPV4_ADDRESS(1,2,3,4), 5));
  ASSERT_TRUE(server.get_blocked_hosts().size() == 1);
  ASSERT_TRUE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,4), &t));
  ASSERT_FALSE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,5)));
  ASSERT_TRUE(t >= 4);
}

TEST(ban, limit)
{
  test_core pr_core;
  cryptonote::t_cryptonote_protocol_handler<test_core> cprotocol(pr_core, NULL);
  Server server(cprotocol);
  cprotocol.set_p2p_endpoint(&server);

  // starts empty
  ASSERT_TRUE(server.get_blocked_hosts().empty());
  ASSERT_FALSE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,4)));
  ASSERT_TRUE(server.block_host(MAKE_IPV4_ADDRESS(1,2,3,4), std::numeric_limits<time_t>::max() - 1));
  ASSERT_TRUE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,4)));
  ASSERT_TRUE(server.block_host(MAKE_IPV4_ADDRESS(1,2,3,4), 1));
  ASSERT_TRUE(is_blocked(server,MAKE_IPV4_ADDRESS(1,2,3,4)));
}

TEST(ban, subnet)
{
  time_t seconds;
  test_core pr_core;
  cryptonote::t_cryptonote_protocol_handler<test_core> cprotocol(pr_core, NULL);
  Server server(cprotocol);
  {
    boost::program_options::options_description opts{};
    Server::init_options(opts);
    cryptonote::core::init_options(opts);

    const char *argv[] = {"ban_subnet_test"};
    boost::program_options::variables_map vm;
    boost::program_options::store(
      boost::program_options::parse_command_line(1, argv, opts), vm
    );
    server.init(vm);
  }
  cprotocol.set_p2p_endpoint(&server);

  ASSERT_TRUE(server.block_subnet(MAKE_IPV4_SUBNET(1,2,3,4,24), 10));
  ASSERT_TRUE(server.get_blocked_subnets().size() == 1);
  ASSERT_TRUE(server.is_host_blocked(MAKE_IPV4_ADDRESS(1,2,3,4), &seconds));
  ASSERT_TRUE(seconds >= 9);
  ASSERT_TRUE(server.is_host_blocked(MAKE_IPV4_ADDRESS(1,2,3,255), &seconds));
  ASSERT_TRUE(server.is_host_blocked(MAKE_IPV4_ADDRESS(1,2,3,0), &seconds));
  ASSERT_FALSE(server.is_host_blocked(MAKE_IPV4_ADDRESS(1,2,4,0), &seconds));
  ASSERT_FALSE(server.is_host_blocked(MAKE_IPV4_ADDRESS(1,2,2,0), &seconds));
  ASSERT_TRUE(server.unblock_subnet(MAKE_IPV4_SUBNET(1,2,3,8,24)));
  ASSERT_TRUE(server.get_blocked_subnets().size() == 0);
  ASSERT_FALSE(server.is_host_blocked(MAKE_IPV4_ADDRESS(1,2,3,255), &seconds));
  ASSERT_FALSE(server.is_host_blocked(MAKE_IPV4_ADDRESS(1,2,3,0), &seconds));
  ASSERT_TRUE(server.block_subnet(MAKE_IPV4_SUBNET(1,2,3,4,8), 10));
  ASSERT_TRUE(server.get_blocked_subnets().size() == 1);
  ASSERT_TRUE(server.is_host_blocked(MAKE_IPV4_ADDRESS(1,255,3,255), &seconds));
  ASSERT_TRUE(server.is_host_blocked(MAKE_IPV4_ADDRESS(1,0,3,255), &seconds));
  ASSERT_FALSE(server.unblock_subnet(MAKE_IPV4_SUBNET(1,2,3,8,24)));
  ASSERT_TRUE(server.get_blocked_subnets().size() == 1);
  ASSERT_TRUE(server.block_subnet(MAKE_IPV4_SUBNET(1,2,3,4,8), 10));
  ASSERT_TRUE(server.get_blocked_subnets().size() == 1);
  ASSERT_TRUE(server.unblock_subnet(MAKE_IPV4_SUBNET(1,255,0,0,8)));
  ASSERT_TRUE(server.get_blocked_subnets().size() == 0);
}

TEST(ban, ignores_port)
{
  test_core pr_core;
  cryptonote::t_cryptonote_protocol_handler<test_core> cprotocol(pr_core, NULL);
  Server server(cprotocol);
  cprotocol.set_p2p_endpoint(&server);

  ASSERT_FALSE(is_blocked(server,MAKE_IPV4_ADDRESS_PORT(1,2,3,4,5)));
  ASSERT_TRUE(server.block_host(MAKE_IPV4_ADDRESS_PORT(1,2,3,4,5), std::numeric_limits<time_t>::max() - 1));
  ASSERT_TRUE(is_blocked(server,MAKE_IPV4_ADDRESS_PORT(1,2,3,4,5)));
  ASSERT_TRUE(is_blocked(server,MAKE_IPV4_ADDRESS_PORT(1,2,3,4,6)));
  ASSERT_TRUE(server.unblock_host(MAKE_IPV4_ADDRESS_PORT(1,2,3,4,5)));
  ASSERT_FALSE(is_blocked(server,MAKE_IPV4_ADDRESS_PORT(1,2,3,4,5)));
  ASSERT_FALSE(is_blocked(server,MAKE_IPV4_ADDRESS_PORT(1,2,3,4,6)));
}

TEST(ban, file_banlist)
{
  test_core pr_core;
  cryptonote::t_cryptonote_protocol_handler<test_core> cprotocol(pr_core, NULL);
  Server server(cprotocol);
  cprotocol.set_p2p_endpoint(&server);

  const auto node_dir = create_temp_dir();
  ASSERT_TRUE(!node_dir.empty());
  auto auto_remove_node_dir = epee::misc_utils::create_scope_leave_handler([&node_dir](){
      boost::filesystem::remove_all(node_dir);
    });

  boost::program_options::variables_map vm;
  boost::program_options::store(
    boost::program_options::command_line_parser({
      "--data-dir",
      node_dir.string(),
      "--ban-list",
      (unit_test::data_dir / "node" / "banlist_1.txt").string()
    }).options([]{
      boost::program_options::options_description options_description{};
      cryptonote::core::init_options(options_description);
      Server::init_options(options_description);
      return options_description;
    }()).run(),
    vm
  );

  ASSERT_TRUE(server.init(vm));

  // Test cases (look in the banlist_1.txt file)

  // magicfolk
  EXPECT_TRUE(  is_blocked(server, MAKE_IPV4_ADDRESS_PORT(255,255,255,0,9999)) );
  EXPECT_TRUE(  is_blocked(server, MAKE_IPV4_ADDRESS_PORT(128,128,128,0,9999)) );
  EXPECT_TRUE(  is_blocked(server, MAKE_IPV4_ADDRESS_PORT(150,75,0,0,9999)) );
  EXPECT_TRUE(  is_blocked(server, MAKE_IPV4_ADDRESS_PORT(99,98,0,0,9999)) );
  EXPECT_TRUE(  is_blocked(server, MAKE_IPV4_ADDRESS_PORT(99,98,0,255,9999)) );
  EXPECT_TRUE(  is_blocked(server, MAKE_IPV4_ADDRESS_PORT(99,98,1,0,9999)) );
  EXPECT_TRUE(  is_blocked(server, MAKE_IPV4_ADDRESS_PORT(99,98,1,0,9999)) );
  EXPECT_TRUE(  is_blocked(server, MAKE_IPV4_ADDRESS_PORT(99,98,255,255,9999)) );
  EXPECT_FALSE( is_blocked(server, MAKE_IPV4_ADDRESS_PORT(99,99,0,0,9999)) );

  // personal enemies
  EXPECT_TRUE(  is_blocked(server, MAKE_IPV4_ADDRESS_PORT(1,2,3,4,9999)) );
  EXPECT_TRUE(  is_blocked(server, MAKE_IPV4_ADDRESS_PORT(6,7,8,9,9999)) );
  EXPECT_TRUE(  is_blocked(server, MAKE_IPV4_ADDRESS_PORT(1,0,0,7,9999)) );
  EXPECT_TRUE(  is_blocked(server, MAKE_IPV4_ADDRESS_PORT(1,0,0,7,9999)) );
  EXPECT_TRUE(  is_blocked(server, MAKE_IPV4_ADDRESS_PORT(100,98,1,13,9999)) );
  EXPECT_TRUE(  is_blocked(server, MAKE_IPV4_ADDRESS_PORT(100,98,1,0,9999)) );
  EXPECT_TRUE(  is_blocked(server, MAKE_IPV4_ADDRESS_PORT(100,98,1,255,9999)) );
  EXPECT_FALSE( is_blocked(server, MAKE_IPV4_ADDRESS_PORT(100,98,2,0,9999)) );
  EXPECT_FALSE( is_blocked(server, MAKE_IPV4_ADDRESS_PORT(100,98,0,255,9999)) );

  // angel
  EXPECT_FALSE( is_blocked(server, MAKE_IPV4_ADDRESS_PORT(007,007,007,007,9999)) );

  // random IP
  EXPECT_FALSE( is_blocked(server, MAKE_IPV4_ADDRESS_PORT(145,036,205,235,9999)) );
}

TEST(node_server, bind_same_p2p_port)
{
  struct test_data_t
  {
    test_core pr_core;
    cryptonote::t_cryptonote_protocol_handler<test_core> cprotocol;
    std::unique_ptr<Server> server;

    test_data_t(): cprotocol(pr_core, NULL)
    {
      server.reset(new Server(cprotocol));
      cprotocol.set_p2p_endpoint(server.get());
    }
  };

  const auto new_node = []() -> std::unique_ptr<test_data_t> {
    test_data_t *d = new test_data_t;
    return std::unique_ptr<test_data_t>(d);
  };

  const auto init = [](const std::unique_ptr<test_data_t>& server, const char* port) -> bool {
    boost::program_options::options_description desc_options("Command line options");
    cryptonote::core::init_options(desc_options);
    Server::init_options(desc_options);

    const char *argv[] = {"node_server_bind_same_p2p_port_test"};
    boost::program_options::variables_map vm;
    boost::program_options::store(boost::program_options::parse_command_line(1, argv, desc_options), vm);

    /*
    Reason for choosing '127.0.0.2' as the IP:

    A TCP local socket address that has been bound is unavailable for some time after closing, unless the SO_REUSEADDR flag has been set.
    That's why connections with automatically assigned source port 48080/58080 from previous test blocks the next to bind acceptor
    so solution is to either set reuse_addr option for each socket in all tests
    or use ip different from localhost for acceptors in order to not interfere with automatically assigned source endpoints

    Relevant part about REUSEADDR from man:
    https://www.man7.org/linux/man-pages/man7/ip.7.html

    For Mac OSX, set the following alias, before running the test, or else it will fail:
    sudo ifconfig lo0 alias 127.0.0.2
    */
    vm.find(nodetool::arg_p2p_bind_ip.name)->second   = boost::program_options::variable_value(std::string("127.0.0.2"), false);
    vm.find(nodetool::arg_p2p_bind_port.name)->second = boost::program_options::variable_value(std::string(port), false);

    boost::program_options::notify(vm);

    return server->server->init(vm);
  };

  constexpr char port[] = "48080";
  constexpr char port_another[] = "58080";

  const auto node = new_node();
  EXPECT_TRUE(init(node, port));

  EXPECT_FALSE(init(new_node(), port));
  EXPECT_TRUE(init(new_node(), port_another));
}

TEST(cryptonote_protocol_handler, race_condition)
{
  struct contexts {
    using basic = epee::net_utils::connection_context_base;
    using cryptonote = cryptonote::cryptonote_connection_context;
    using p2p = nodetool::p2p_connection_context_t<cryptonote>;
  };
  using context_t = contexts::p2p;
  using handler_t = epee::levin::async_protocol_handler<context_t>;
  using connection_t = epee::net_utils::connection<handler_t>;
  using connection_ptr = boost::shared_ptr<connection_t>;
  using connections_t = std::vector<connection_ptr>;
  using shared_state_t = typename connection_t::shared_state;
  using shared_state_ptr = std::shared_ptr<shared_state_t>;
  using io_context_t = boost::asio::io_context;
  using event_t = epee::simple_event;
  using ec_t = boost::system::error_code;
  auto create_conn_pair = [](connection_ptr in, connection_ptr out) {
    using endpoint_t = boost::asio::ip::tcp::endpoint;
    using acceptor_t = boost::asio::ip::tcp::acceptor;
    io_context_t io_context;
    endpoint_t endpoint(boost::asio::ip::make_address("127.0.0.1"), 5262);
    acceptor_t acceptor(io_context);
    ec_t ec;
    acceptor.open(endpoint.protocol(), ec);
    EXPECT_EQ(ec.value(), 0);
    acceptor.set_option(boost::asio::ip::tcp::acceptor::reuse_address(true));
    acceptor.bind(endpoint, ec);
    EXPECT_EQ(ec.value(), 0);
    acceptor.listen(boost::asio::socket_base::max_listen_connections, ec);
    EXPECT_EQ(ec.value(), 0);
    out->socket().open(endpoint.protocol(), ec);
    EXPECT_EQ(ec.value(), 0);
    acceptor.async_accept(in->socket(), [](const ec_t &ec){});
    out->socket().async_connect(endpoint, [](const ec_t &ec){});
    io_context.run();
    acceptor.close(ec);
    EXPECT_EQ(ec.value(), 0);
    EXPECT_TRUE(in->start(true, true));
    EXPECT_TRUE(out->start(false, true));
    return std::make_pair<>(std::move(in), std::move(out));
  };
  auto get_conn_tag = [](connection_t &conn){
    context_t context;
    conn.get_context(context);
    return context.m_connection_id;
  };
  using work_t = boost::asio::executor_work_guard<boost::asio::io_context::executor_type>;
  using work_ptr = std::shared_ptr<work_t>;
  using workers_t = std::vector<std::thread>;
  using commands_handler_t = epee::levin::levin_commands_handler<context_t>;
  using p2p_endpoint_t = nodetool::i_p2p_endpoint<contexts::cryptonote>;
  using core_t = cryptonote::core;
  using core_ptr = std::unique_ptr<core_t>;
  using core_protocol_t = cryptonote::t_cryptonote_protocol_handler<core_t>;
  using core_protocol_ptr = std::shared_ptr<core_protocol_t>;
  using block_t = cryptonote::block;
  using diff_t = cryptonote::difficulty_type;
  using reward_t = uint64_t;
  using height_t = uint64_t;
  struct span {
    using blocks = epee::span<const block_t>;
  };
  auto get_block_template = [](
    core_t &core,
    block_t &block,
    diff_t &diff,
    reward_t &reward
  ){
    auto &storage = core.get_blockchain_storage();
    const auto height = storage.get_current_blockchain_height();
    const auto hardfork = storage.get_current_hard_fork_version();
    block.major_version = hardfork;
    block.minor_version = storage.get_ideal_hard_fork_version();
    block.prev_id = storage.get_tail_id();
    auto &db = storage.get_db();
    block.timestamp = db.get_top_block_timestamp();
    block.nonce = 0xACAB;
    block.miner_tx.vin.clear();
    block.miner_tx.vout.clear();
    block.miner_tx.extra.clear();
    block.miner_tx.version = hardfork >= 4 ? 2 : 1;
    block.miner_tx.unlock_time = height + CRYPTONOTE_MINED_MONEY_UNLOCK_WINDOW;
    block.miner_tx.vin.push_back(cryptonote::txin_gen{height});
    cryptonote::add_tx_pub_key_to_extra(block.miner_tx, {});
    cryptonote::get_block_reward(
      db.get_block_weight(height - 1),
      {},
      db.get_block_already_generated_coins(height - 1),
      reward,
      hardfork
    );
    // Ombre runs version 16 from block 1, and outputs need view tags from version 15 on
    if (hardfork >= HF_VERSION_VIEW_TAGS)
      block.miner_tx.vout.push_back(cryptonote::tx_out{reward, cryptonote::txout_to_tagged_key{}});
    else
      block.miner_tx.vout.push_back(cryptonote::tx_out{reward, cryptonote::txout_to_key{}});
    diff = storage.get_difficulty_for_next_block();
  };
  struct stat {
    struct chain {
      diff_t diff;
      reward_t reward;
    };
  };
  auto add_block = [](
    core_t &core,
    const block_t &block,
    const stat::chain &stat
  ){
    core.get_blockchain_storage().get_db().batch_start({}, {});
    core.get_blockchain_storage().get_db().add_block(
      {block, cryptonote::block_to_blob(block)},
      cryptonote::get_transaction_weight(block.miner_tx),
      core.get_blockchain_storage().get_next_long_term_block_weight(
        cryptonote::get_transaction_weight(block.miner_tx)
      ),
      stat.diff,
      stat.reward,
      {}
    );
    core.get_blockchain_storage().get_db().batch_stop();
  };
  struct messages {
    struct core {
      using sync = cryptonote::CORE_SYNC_DATA;
    };
    using handshake = nodetool::COMMAND_HANDSHAKE_T<core::sync>;
  };
  struct net_node_t: commands_handler_t, p2p_endpoint_t {
    using span_t = epee::span<const uint8_t>;
    using zone_t = epee::net_utils::zone;
    using uuid_t = boost::uuids::uuid;
    using relay_t = cryptonote::relay_method;
    using blobs_t = std::vector<cryptonote::blobdata>;
    using id_t = nodetool::peerid_type;
    using callback_t = std::function<bool(contexts::cryptonote &, id_t, uint32_t)>;
    using address_t = epee::net_utils::network_address;
    using connections_t = std::vector<std::pair<zone_t, uuid_t>>;
    struct bans {
      using subnets = std::map<epee::net_utils::ipv4_network_subnet, time_t>;
      using hosts = std::map<std::string, time_t>;
    };
    shared_state_ptr shared_state;
    core_protocol_ptr core_protocol;
    virtual int invoke(int command, const span_t in, epee::byte_stream &out, context_t &context) override {
      if (core_protocol) {
        if (command == messages::handshake::ID) {
          return epee::net_utils::buff_to_t_adapter<void, typename messages::handshake::request, typename messages::handshake::response>(
            command,
            in,
            out,
            [this](int command, typename messages::handshake::request &in, typename messages::handshake::response &out, context_t &context){
              core_protocol->process_payload_sync_data(in.payload_data, context, true);
              core_protocol->get_payload_sync_data(out.payload_data);
              return 1;
            },
            context
          );
        }
        bool handled;
        return core_protocol->handle_invoke_map(false, command, in, out, context, handled);
      }
      else
        return {};
    }
    virtual int notify(int command, const span_t in, context_t &context) override {
      if (core_protocol) {
        bool handled;
        epee::byte_stream out;
        return core_protocol->handle_invoke_map(true, command, in, out, context, handled);
      }
      else
        return {};
    }
    virtual void callback(context_t &context) override {
      if (core_protocol)
        core_protocol->on_callback(context);
    }
    virtual void on_connection_new(context_t&) override {}
    virtual void on_connection_close(context_t &context) override {
      if (core_protocol)
        core_protocol->on_connection_close(context);
    }
    virtual ~net_node_t() override {}
    virtual bool add_host_fail(const address_t&, unsigned int = {}) override {
      return {};
    }
    virtual bool block_host(address_t address, time_t = {}, bool = {}) override {
      return {};
    }
    virtual bool drop_connection(const contexts::basic& context) override {
      if (shared_state)
        return shared_state->close(context.m_connection_id, true);
      else
        return {};
    }
    virtual bool for_connection(const uuid_t& uuid, callback_t f) override {
      if (shared_state)
        return shared_state->for_connection(uuid,[&f](context_t &context){
          return f(context, context.peer_id, context.support_flags);
        });
      else
        return {};
    }
    virtual bool invoke_notify_to_peer(int command, epee::levin::message_writer in, const contexts::basic& context) override {
      if (shared_state)
        return shared_state->send(in.finalize_notify(command), context.m_connection_id);
      else
        return {};
    }
    virtual bool relay_notify_to_list(int command, epee::levin::message_writer in, connections_t connections) override {
      if (shared_state) {
        for (auto &e: connections)
          shared_state->send(in.finalize_notify(command), e.second);
      }
      return {};
    }
    virtual bool unblock_host(const address_t&) override {
      return {};
    }
    virtual zone_t send_txs(blobs_t, const zone_t, const uuid_t&, relay_t) override {
      return {};
    }
    virtual bans::subnets get_blocked_subnets() override {
      return {};
    }
    virtual bans::hosts get_blocked_hosts() override {
      return {};
    }
    virtual uint64_t get_public_connections_count() override {
      if (shared_state)
        return shared_state->get_connections_count();
      else
        return {};
    }
    virtual void add_used_stripe_peer(const contexts::cryptonote&) override {}
    virtual void clear_used_stripe_peers() override {}
    virtual void remove_used_stripe_peer(const contexts::cryptonote&) override {}
    virtual void for_each_connection(callback_t f) override {
      if (shared_state)
        shared_state->foreach_connection([&f](context_t &context){
          return f(context, context.peer_id, context.support_flags);
        });
    }
    virtual void request_callback(const contexts::basic &context) override {
      if (shared_state)
        shared_state->request_callback(context.m_connection_id);
    }
  };
  auto conduct_handshake = [get_conn_tag](net_node_t &net_node, connection_ptr conn){
    event_t handshaked;
    net_node.shared_state->for_connection(
      get_conn_tag(*conn),
      [&handshaked, &net_node](context_t &context){
        typename messages::handshake::request msg;
        net_node.core_protocol->get_payload_sync_data(msg.payload_data);
        epee::net_utils::async_invoke_remote_command2<typename messages::handshake::response>(
          context,
          messages::handshake::ID,
          msg,
          *net_node.shared_state,
          [&handshaked, &net_node](int code, const typename messages::handshake::response &msg, context_t &context){
            EXPECT_TRUE(code >= 0);
            net_node.core_protocol->process_payload_sync_data(msg.payload_data, context, true);
            handshaked.raise();
          },
          P2P_DEFAULT_HANDSHAKE_INVOKE_TIMEOUT
        );
        return true;
      }
    );
    handshaked.wait();
  };
  using path_t = boost::filesystem::path;
  auto remove_tree = [](const path_t &path){
    ec_t ec;
    boost::filesystem::remove_all(path, ec);
  };
  using options_t = boost::program_options::variables_map;
  struct daemon_t {
    options_t options;
    core_ptr core;
    core_protocol_ptr core_protocol;
    net_node_t net_node;
    shared_state_ptr shared_state;
    connections_t conn;
  };
  struct daemons_t {
    daemon_t main;
    daemon_t alt;
  };
  using options_description_t = boost::program_options::options_description;

  const auto dir = create_temp_dir();
  ASSERT_TRUE(not dir.empty());

  daemons_t daemon{
    {
      [&dir]{
        options_t options;
        boost::program_options::store(
          boost::program_options::command_line_parser({
            "--data-dir",
            (dir / "main").string(),
            // regtest keeps upstream's rules: Ombre's mainnet refuses blocks dated before its launch
            "--regtest",
            "--disable-dns-checkpoints",
            "--check-updates=disabled",
            "--fixed-difficulty=1",
            "--block-sync-size=1",
            "--db-sync-mode=fastest:async:50000",
          }).options([]{
            options_description_t options_description{};
            cryptonote::core::init_options(options_description);
            return options_description;
          }()).run(),
          options
        );
        return options;
      }(),
      {},
      {},
      {},
      {},
      {},
    },
    {
      [&dir]{
        options_t options;
        boost::program_options::store(
          boost::program_options::command_line_parser({
            "--data-dir",
            (dir / "alt").string(),
            "--regtest",
            "--disable-dns-checkpoints",
            "--check-updates=disabled",
            "--fixed-difficulty=1",
            "--block-sync-size=1",
            "--db-sync-mode=fastest:async:50000",
          }).options([]{
            options_description_t options_description{};
            cryptonote::core::init_options(options_description);
            return options_description;
          }()).run(),
          options
        );
        return options;
      }(),
      {},
      {},
      {},
      {},
      {},
    },
  };

  io_context_t io_context;
  work_ptr work = std::make_shared<work_t>(io_context.get_executor());
  workers_t workers;
  while (workers.size() < 4) {
    workers.emplace_back([&io_context]{
      io_context.run();
    });
  }

  connection_t::set_rate_up_limit(std::numeric_limits<int64_t>::max());
  connection_t::set_rate_down_limit(std::numeric_limits<int64_t>::max());

  {
    daemon.main.core = core_ptr(new core_t(nullptr));
    daemon.main.core->init(daemon.main.options, nullptr, nullptr);
    daemon.main.net_node.core_protocol = daemon.main.core_protocol = core_protocol_ptr(new core_protocol_t(
      *daemon.main.core, &daemon.main.net_node, {}
    ));
    daemon.main.core->set_cryptonote_protocol(daemon.main.core_protocol.get());
    daemon.main.core_protocol->init(daemon.main.options);
    daemon.main.net_node.shared_state = daemon.main.shared_state = std::make_shared<shared_state_t>();
    daemon.main.shared_state->set_handler(&daemon.main.net_node);
    daemon.alt.shared_state = std::make_shared<shared_state_t>();
    daemon.alt.shared_state->set_handler(&daemon.alt.net_node);

    struct {
      event_t prepare;
      event_t check;
      event_t finish;
    } events;
    auto connections = create_conn_pair(
      connection_ptr(new connection_t(io_context, daemon.main.shared_state, {}, {})),
      connection_ptr(new connection_t(io_context, daemon.alt.shared_state, {}, {}))
    );
    {
      auto conn = connections.first;
      auto shared_state = daemon.main.shared_state;
      const auto tag = get_conn_tag(*conn);
      boost::asio::post(conn->strand_, [tag, conn, shared_state, &events]{
        shared_state->for_connection(tag, [](context_t &context){
          context.m_expect_height = -1;
          context.m_expect_response = -1;
          context.m_last_request_time = boost::date_time::min_date_time;
          context.m_score = 0;
          context.m_state = contexts::cryptonote::state_synchronizing;
          return true;
        });
        events.prepare.raise();
        events.check.wait();
        shared_state->for_connection(tag, [](context_t &context){
          EXPECT_TRUE(context.m_expect_height == -1);
          EXPECT_TRUE(context.m_expect_response == -1);
          EXPECT_TRUE(context.m_last_request_time == boost::date_time::min_date_time);
          EXPECT_TRUE(context.m_score == 0);
          EXPECT_TRUE(context.m_state == contexts::cryptonote::state_synchronizing);
          return true;
        });
        events.finish.raise();
      });
    }
    events.prepare.wait();
    daemon.main.core_protocol->on_idle();
    events.check.raise();
    events.finish.wait();

    boost::asio::post(connections.first->strand_, [connections]{
      connections.first->cancel();
    });
    boost::asio::post(connections.second->strand_, [connections]{
      connections.second->cancel();
    });
    connections.first.reset();
    connections.second.reset();
    while (daemon.main.shared_state->sock_count);
    while (daemon.alt.shared_state->sock_count);
    daemon.main.core_protocol->deinit();
    daemon.main.core->stop();
    daemon.main.core->deinit();
    daemon.main.net_node.shared_state.reset();
    daemon.main.shared_state.reset();
    daemon.main.core_protocol.reset();
    daemon.main.core.reset();
    daemon.alt.shared_state.reset();
  }

  {
    daemon.main.core = core_ptr(new core_t(nullptr));
    daemon.main.core->init(daemon.main.options, nullptr, nullptr);
    daemon.main.net_node.core_protocol = daemon.main.core_protocol = core_protocol_ptr(new core_protocol_t(
      *daemon.main.core, &daemon.main.net_node, {}
    ));
    daemon.main.core->set_cryptonote_protocol(daemon.main.core_protocol.get());
    daemon.main.core->set_checkpoints({});
    daemon.main.core_protocol->init(daemon.main.options);
    daemon.main.net_node.shared_state = daemon.main.shared_state = std::make_shared<shared_state_t>();
    daemon.main.shared_state->set_handler(&daemon.main.net_node);
    daemon.alt.core = core_ptr(new core_t(nullptr));
    daemon.alt.core->init(daemon.alt.options, nullptr, nullptr);
    daemon.alt.net_node.core_protocol = daemon.alt.core_protocol = core_protocol_ptr(new core_protocol_t(
      *daemon.alt.core, &daemon.alt.net_node, {}
    ));
    daemon.alt.core->set_cryptonote_protocol(daemon.alt.core_protocol.get());
    daemon.alt.core->set_checkpoints({});
    daemon.alt.core_protocol->init(daemon.alt.options);
    daemon.alt.net_node.shared_state = daemon.alt.shared_state = std::make_shared<shared_state_t>();
    daemon.alt.shared_state->set_handler(&daemon.alt.net_node);

    struct {
      io_context_t io_context;
      work_ptr work;
      workers_t workers;
    } check;
    check.work = std::make_shared<work_t>(check.io_context.get_executor());
    while (check.workers.size() < 2) {
      check.workers.emplace_back([&check]{
        check.io_context.run();
      });
    }
    while (daemon.main.conn.size() < 1) {
      daemon.main.conn.emplace_back(new connection_t(check.io_context, daemon.main.shared_state, {}, {}));
      daemon.alt.conn.emplace_back(new connection_t(io_context, daemon.alt.shared_state, {}, {}));
      create_conn_pair(daemon.main.conn.back(), daemon.alt.conn.back());
      conduct_handshake(daemon.alt.net_node, daemon.alt.conn.back());
    }
    struct {
      event_t prepare;
      event_t sync;
      event_t finish;
    } events;
    {
      auto conn = daemon.main.conn.back();
      auto shared_state = daemon.main.shared_state;
      const auto tag = get_conn_tag(*conn);
      boost::asio::post(conn->strand_, [tag, conn, shared_state, &events]{
        shared_state->for_connection(tag, [](context_t &context){
          EXPECT_TRUE(context.m_state == contexts::cryptonote::state_normal);
          return true;
        });
        events.prepare.raise();
        events.sync.wait();
        shared_state->for_connection(tag, [](context_t &context){
          EXPECT_TRUE(context.m_state == contexts::cryptonote::state_normal);
          return true;
        });
        events.finish.raise();
      });
    }
    events.prepare.wait();
    daemon.main.core->get_blockchain_storage().add_block_notify(
      [&events](height_t height, span::blocks blocks){
        if (height >= CRYPTONOTE_PRUNING_STRIPE_SIZE)
          events.sync.raise();
      }
    );
    {
      stat::chain stat{
        daemon.alt.core->get_blockchain_storage().get_db().get_block_cumulative_difficulty(
          daemon.alt.core->get_current_blockchain_height() - 1
        ),
        daemon.alt.core->get_blockchain_storage().get_db().get_block_already_generated_coins(
          daemon.alt.core->get_current_blockchain_height() - 1
        ),
      };
      while (daemon.alt.core->get_current_blockchain_height() < CRYPTONOTE_PRUNING_STRIPE_SIZE + CRYPTONOTE_PRUNING_TIP_BLOCKS) {
        block_t block;
        diff_t diff;
        reward_t reward;
        get_block_template(*daemon.alt.core, block, diff, reward);
        stat.diff += diff;
        stat.reward = stat.reward < (MONEY_SUPPLY - stat.reward) ? stat.reward + reward : MONEY_SUPPLY;
        add_block(*daemon.alt.core, block, stat);
        if (daemon.main.core->get_current_blockchain_height() + 1 < CRYPTONOTE_PRUNING_STRIPE_SIZE)
          add_block(*daemon.main.core, block, stat);
      }
    }
    while (daemon.main.conn.size() < 2) {
      daemon.main.conn.emplace_back(new connection_t(check.io_context, daemon.main.shared_state, {}, {}));
      daemon.alt.conn.emplace_back(new connection_t(io_context, daemon.alt.shared_state, {}, {}));
      create_conn_pair(daemon.main.conn.back(), daemon.alt.conn.back());
      conduct_handshake(daemon.alt.net_node, daemon.alt.conn.back());
    }
    events.finish.wait();

    for (;daemon.main.conn.size(); daemon.main.conn.pop_back()) {
      auto conn = daemon.main.conn.back();
      boost::asio::post(conn->strand_, [conn]{
        conn->cancel();
      });
    }
    for (;daemon.alt.conn.size(); daemon.alt.conn.pop_back()) {
      auto conn = daemon.alt.conn.back();
      boost::asio::post(conn->strand_, [conn]{
        conn->cancel();
      });
    }
    while (daemon.main.shared_state->sock_count);
    while (daemon.alt.shared_state->sock_count);
    daemon.main.core_protocol->deinit();
    daemon.main.core->stop();
    daemon.main.core->deinit();
    daemon.main.net_node.shared_state.reset();
    daemon.main.shared_state.reset();
    daemon.main.core_protocol.reset();
    daemon.main.core.reset();
    daemon.alt.core_protocol->deinit();
    daemon.alt.core->stop();
    daemon.alt.core->deinit();
    daemon.alt.net_node.shared_state.reset();
    daemon.alt.shared_state.reset();
    daemon.alt.core_protocol.reset();
    daemon.alt.core.reset();
    check.work.reset();
    for (auto& w: check.workers) {
      w.join();
    }
  }

  work.reset();
  for (auto& w: workers) {
    w.join();
  }
  remove_tree(dir);
}

namespace
{
  // A core with 21 blocks (heights 0 to 20) that knows a signed checkpoint, or gives the verdict that the test wants
  struct checkpoint_core: public test_core
  {
    cryptonote::signed_checkpoints::verdict verdict = cryptonote::signed_checkpoints::verdict::kept;
    std::vector<cryptonote::blobdata> records;
    uint64_t last_height = 0, final_height = 0, target = 0;
    std::vector<uint64_t> alternative;                    // heights of the other chain's blocks that it has taken in
    std::unordered_set<crypto::hash> alternative_ids;
    std::pair<uint64_t, uint64_t> becomes_final{0, 0};    // with this alternative block, a checkpoint at this height

    static crypto::hash id(uint64_t height, uint8_t chain = 0)
    {
      crypto::hash hash{};
      hash.data[0] = chain;
      hash.data[1] = height + 1;
      return hash;
    }
    uint64_t get_current_blockchain_height() const override { return 21; }
    void get_blockchain_top(uint64_t& height, crypto::hash& top_id, cryptonote::difficulty_type& cumulative_difficulty) const { height = 20; top_id = id(20); cumulative_difficulty = 21; }
    crypto::hash get_block_id_by_height(uint64_t height) const { return height <= 20 ? id(height) : crypto::null_hash; }
    bool have_block(const crypto::hash& block, int *where = NULL) const { return have_block_unlocked(block, where); }
    bool have_block_unlocked(const crypto::hash& block, int *where = NULL) const
    {
      if (where)
        *where = block.data[0] == 0 ? HAVE_BLOCK_MAIN_CHAIN : HAVE_BLOCK_ALT_CHAIN;
      return block.data[0] == 0 || alternative_ids.count(block);
    }
    size_t get_block_sync_size(uint64_t height) const { return 4; }
    bool handle_incoming_block(const cryptonote::blobdata& blob, const cryptonote::block*, cryptonote::block_verification_context& bvc, cryptonote::pool_supplement&, bool)
    {
      cryptonote::block block;
      crypto::hash hash;
      EXPECT_TRUE(cryptonote::parse_and_validate_block_from_blob(blob, block, hash));
      const uint64_t height = cryptonote::get_block_height(block);
      bvc.m_below_checkpoint = height <= final_height;
      bvc.m_marked_as_orphaned = !bvc.m_below_checkpoint && !have_block(block.prev_id);
      if (bvc.m_below_checkpoint || bvc.m_marked_as_orphaned)
        return false;
      alternative.push_back(height);
      alternative_ids.insert(hash);
      if (height == becomes_final.first)
        final_height = becomes_final.second;
      return true;
    }
    uint64_t prevalidate_block_hashes(uint64_t height, const std::vector<crypto::hash> &hashes, const std::vector<uint64_t> &weights) { return hashes.size(); }
    void set_target_blockchain_height(uint64_t height) { target = height; }
    uint64_t get_target_blockchain_height() const { return target; }

    cryptonote::signed_checkpoints::verdict handle_checkpoint(const cryptonote::blobdata& record, const boost::uuids::uuid& source, std::string& reason)
    {
      records.push_back(record);
      return verdict;
    }
    uint64_t get_last_checkpoint(cryptonote::blobdata* record = NULL) const
    {
      if (record)
        *record = "record " + std::to_string(last_height);
      return last_height;
    }
    uint64_t get_final_checkpoint_height() const { return final_height; }
  };

  void set_address(cryptonote::cryptonote_connection_context& context, const epee::net_utils::network_address& address)
  {
    static_cast<epee::net_utils::connection_context_base&>(context) = {boost::uuids::random_generator()(), address, true, false};
  }

  // Three peers. What the handler wants to do to them is only written down.
  struct checkpoint_network: public nodetool::p2p_endpoint_stub<cryptonote::cryptonote_connection_context>
  {
    std::vector<cryptonote::cryptonote_connection_context> peers;
    std::vector<std::pair<boost::uuids::uuid, int>> sent;   // to whom, which command
    std::vector<boost::uuids::uuid> dropped, callbacks;
    unsigned fails = 0;

    checkpoint_network(): peers(3)
    {
      for (size_t i = 0; i < peers.size(); ++i)
      {
        set_address(peers[i], MAKE_IPV4_ADDRESS(1, 2, 3, uint8_t(i + 1)));
        peers[i].m_state = cryptonote::cryptonote_connection_context::state_normal;
      }
    }
    bool relay_notify_to_list(int command, epee::levin::message_writer message, std::vector<std::pair<epee::net_utils::zone, boost::uuids::uuid>> connections) override
    {
      for (const auto &connection : connections)
        sent.push_back({connection.second, command});
      return true;
    }
    bool invoke_notify_to_peer(int command, epee::levin::message_writer message, const epee::net_utils::connection_context_base& context) override
    {
      sent.push_back({context.m_connection_id, command});
      return true;
    }
    bool drop_connection(const epee::net_utils::connection_context_base& context) override
    {
      dropped.push_back(context.m_connection_id);
      return true;
    }
    void request_callback(const epee::net_utils::connection_context_base& context) override { callbacks.push_back(context.m_connection_id); }
    void for_each_connection(std::function<bool(cryptonote::cryptonote_connection_context&, nodetool::peerid_type, uint32_t)> f) override
    {
      for (auto &peer : peers)
        if (!f(peer, 1, 0))
          return;
    }
    bool add_host_fail(const epee::net_utils::network_address &address, unsigned int score) override { fails += score; return true; }
  };

  struct checkpoint_protocol: public ::testing::Test
  {
    typedef cryptonote::cryptonote_connection_context context_t;
    typedef cryptonote::signed_checkpoints::verdict verdict;
    checkpoint_core core;
    checkpoint_network network;
    cryptonote::t_cryptonote_protocol_handler<checkpoint_core> handler{core, &network};

    // as if a peer had sent it
    template<typename T>
    int receive(typename T::request &arg, context_t &context)
    {
      epee::byte_slice data;
      epee::serialization::store_t_to_binary(arg, data);
      epee::byte_stream out;
      bool handled = false;
      return handler.handle_invoke_map(true, T::ID, epee::to_span(data), out, context, handled);
    }
    int receive_record(context_t &context, const std::string &text = "anything")
    {
      cryptonote::NOTIFY_CHECKPOINT::request arg{};
      arg.record = text;
      return receive<cryptonote::NOTIFY_CHECKPOINT>(arg, context);
    }
    // the peer's chain: ours up to `split`, and another one from there to `top`
    int receive_chain(context_t &context, uint64_t start, uint64_t split, uint64_t top)
    {
      cryptonote::NOTIFY_RESPONSE_CHAIN_ENTRY::request arg{};
      arg.start_height = start;
      arg.total_height = top + 1;
      for (uint64_t height = start; height <= top; ++height)
        arg.m_block_ids.push_back(checkpoint_core::id(height, height > split));
      context.m_expect_response = cryptonote::NOTIFY_RESPONSE_CHAIN_ENTRY::ID;
      context.m_expect_height = 21;
      context.m_state = context_t::state_synchronizing;
      return receive<cryptonote::NOTIFY_RESPONSE_CHAIN_ENTRY>(arg, context);
    }
    bool sync(context_t &context, uint64_t checkpoint_height, bool handshake)
    {
      cryptonote::CORE_SYNC_DATA data{};
      data.current_height = 21;
      data.top_id = checkpoint_core::id(20);
      data.checkpoint_height = checkpoint_height;
      return handler.process_payload_sync_data(data, context, handshake);
    }
  };
}

TEST_F(checkpoint_protocol, wrong_records)
{
  for (const verdict v : {verdict::ignored, verdict::kept, verdict::complete})
  {
    core.verdict = v;
    EXPECT_GE(receive_record(network.peers[0], "record"), 0);
  }
  EXPECT_EQ(core.records, std::vector<cryptonote::blobdata>(3, "record"));
  EXPECT_TRUE(network.dropped.empty());
  EXPECT_EQ(network.fails, 0);

  // a wrong format closes the connection
  core.verdict = verdict::wrong_format;
  EXPECT_LT(receive_record(network.peers[0]), 0);
  EXPECT_EQ(network.dropped.size(), 1);
  EXPECT_LE(network.fails, 1);

  // a wrong signature blocks the host at once
  network.fails = 0;
  core.verdict = verdict::wrong_signature;
  EXPECT_LT(receive_record(network.peers[1]), 0);
  EXPECT_EQ(network.dropped.size(), 2);
  EXPECT_EQ(network.dropped[1], network.peers[1].m_connection_id);
  EXPECT_GT(network.fails, P2P_IP_FAILS_BEFORE_BLOCK);

  // a message that nobody can read closes the connection, too
  const std::string nonsense = "nonsense";
  epee::byte_stream out;
  bool handled = false;
  EXPECT_LT(handler.handle_invoke_map(true, cryptonote::NOTIFY_CHECKPOINT::ID, epee::strspan<uint8_t>(nonsense), out, network.peers[2], handled), 0);
  EXPECT_EQ(cryptonote::cryptonote_connection_context::get_max_bytes(cryptonote::NOTIFY_CHECKPOINT::ID), 1024);
}

TEST_F(checkpoint_protocol, the_61st_record_within_a_minute)
{
  context_t &peer = network.peers[0];
  for (int i = 0; i < 60; ++i)
    EXPECT_GE(receive_record(peer), 0);
  EXPECT_GE(receive_record(network.peers[1]), 0);   // each peer has its own limit
  EXPECT_EQ(core.records.size(), 61);
  EXPECT_LT(receive_record(peer), 0);
  EXPECT_EQ(core.records.size(), 61);
  EXPECT_EQ(network.dropped, std::vector<boost::uuids::uuid>{peer.m_connection_id});
  EXPECT_LE(network.fails, 1);

  // a minute after the first one, there is room for another one
  peer.m_checkpoint_times.front() -= std::chrono::minutes(1);
  EXPECT_GE(receive_record(peer), 0);
  EXPECT_LT(receive_record(peer), 0);
}

TEST_F(checkpoint_protocol, before_the_handshake_and_over_hidden_networks)
{
  network.peers[0].m_state = context_t::state_before_handshake;
  EXPECT_GE(receive_record(network.peers[0]), 0);
  context_t hidden;
  set_address(hidden, net::tor_address::unknown());
  hidden.m_state = context_t::state_normal;
  EXPECT_GE(receive_record(hidden), 0);
  EXPECT_TRUE(core.records.empty());

  // but a peer that is synchronizing may send them, and gets them
  network.peers[1].m_state = context_t::state_synchronizing;
  EXPECT_GE(receive_record(network.peers[1]), 0);
  EXPECT_EQ(core.records.size(), 1);

  core.last_height = 15;
  EXPECT_TRUE(sync(hidden, 0, false));
  EXPECT_TRUE(network.callbacks.empty());
}

TEST_F(checkpoint_protocol, goes_to_all_other_peers)
{
  cryptonote::NOTIFY_CHECKPOINT::request arg{};
  arg.record = "record";
  cryptonote::i_cryptonote_protocol &protocol = handler;
  const auto sent_to = [this](std::initializer_list<int> peers) {
    std::vector<std::pair<boost::uuids::uuid, int>> list;
    for (const int i : peers)
      list.push_back({network.peers[i].m_connection_id, cryptonote::NOTIFY_CHECKPOINT::ID});
    return network.sent == list;
  };
  EXPECT_TRUE(protocol.relay_checkpoint(arg, network.peers[1].m_connection_id));
  EXPECT_TRUE(sent_to({0, 2}));

  // from the own signer it goes to everybody who is not behind a hidden network
  network.sent.clear();
  set_address(network.peers[2], net::tor_address::unknown());
  EXPECT_TRUE(protocol.relay_checkpoint(arg, boost::uuids::nil_uuid()));
  EXPECT_TRUE(sent_to({0, 1}));
}

TEST_F(checkpoint_protocol, a_peer_with_an_older_one_gets_the_newer_one_once)
{
  cryptonote::CORE_SYNC_DATA data{};
  EXPECT_TRUE(handler.get_payload_sync_data(data));
  EXPECT_EQ(data.checkpoint_height, 0);
  context_t &peer = network.peers[0];
  peer.m_state = context_t::state_before_handshake;

  // nothing to send
  EXPECT_TRUE(sync(peer, 0, true));
  EXPECT_TRUE(network.callbacks.empty());

  core.last_height = 15;
  EXPECT_TRUE(handler.get_payload_sync_data(data));
  EXPECT_EQ(data.checkpoint_height, 15);
  peer.m_state = context_t::state_before_handshake;
  EXPECT_TRUE(sync(peer, 10, true));
  // not before the response to the handshake is out
  EXPECT_TRUE(network.sent.empty());
  ASSERT_EQ(network.callbacks.size(), 1);
  EXPECT_TRUE(handler.on_callback(peer));
  ASSERT_EQ(network.sent.size(), 1);
  EXPECT_EQ(network.sent[0].first, peer.m_connection_id);
  EXPECT_EQ(network.sent[0].second, int(cryptonote::NOTIFY_CHECKPOINT::ID));

  // an old node, or one with --no-notary, states 0 forever; it does not get the same one every minute
  EXPECT_TRUE(sync(peer, 10, false));
  EXPECT_EQ(network.callbacks.size(), 1);
  core.last_height = 20;
  EXPECT_TRUE(sync(peer, 20, false));
  EXPECT_EQ(network.callbacks.size(), 1);
  EXPECT_TRUE(sync(peer, 25, false));
  EXPECT_EQ(network.callbacks.size(), 1);
  EXPECT_TRUE(sync(peer, 15, false));
  EXPECT_EQ(network.callbacks.size(), 2);

  // also while its blocks are coming in
  core.last_height = 25;
  peer.m_state = context_t::state_synchronizing;
  EXPECT_TRUE(sync(peer, 20, false));
  EXPECT_EQ(network.callbacks.size(), 3);
}

TEST_F(checkpoint_protocol, a_chain_without_the_final_one_is_left_alone)
{
  context_t &peer = network.peers[0];
  const auto wants_blocks = [&]() {
    const bool r = !network.sent.empty() && network.sent.back().second == cryptonote::NOTIFY_REQUEST_GET_OBJECTS::ID;
    network.sent.clear();
    return r;
  };
  network.peers[1].m_remote_blockchain_height = 23;

  // no checkpoint: any chain is worth a look
  EXPECT_GE(receive_chain(peer, 8, 10, 30), 0);
  EXPECT_TRUE(wants_blocks());
  EXPECT_EQ(core.target, 31);
  // it branches off above the final one, or right on top of it
  core.final_height = 9;
  EXPECT_GE(receive_chain(peer, 8, 10, 30), 0);
  EXPECT_TRUE(wants_blocks());
  core.final_height = 10;
  EXPECT_GE(receive_chain(peer, 8, 10, 30), 0);
  EXPECT_TRUE(wants_blocks());
  // the list begins above the checkpoint, with a block that we have
  EXPECT_GE(receive_chain(peer, 12, 12, 30), 0);
  EXPECT_TRUE(wants_blocks());

  // one block lower: its blocks are not wanted, its height is not our target, but it stays connected
  core.final_height = 11;
  for (int i = 0; i < 5; ++i)
  {
    EXPECT_GE(receive_chain(peer, 8, 10, 30), 0);
    EXPECT_FALSE(wants_blocks());
    EXPECT_EQ(core.target, 23);
    EXPECT_EQ(peer.m_state, context_t::state_normal);
    EXPECT_TRUE(peer.m_needed_objects.empty());
  }
  // also if its list ends below the checkpoint
  core.final_height = 20;
  EXPECT_GE(receive_chain(peer, 8, 10, 15), 0);
  EXPECT_FALSE(wants_blocks());
  EXPECT_TRUE(network.dropped.empty());
  EXPECT_EQ(network.fails, 0);

  // when it follows the checkpoint within ten minutes, all is well
  peer.m_conflict_time -= boost::posix_time::minutes(9);
  EXPECT_GE(receive_chain(peer, 8, 10, 30), 0);
  EXPECT_TRUE(network.dropped.empty());
  EXPECT_GE(receive_chain(peer, 20, 20, 30), 0);
  EXPECT_TRUE(wants_blocks());
  EXPECT_TRUE(peer.m_conflict_time == boost::date_time::not_a_date_time);

  // when it does not, it has to go
  EXPECT_GE(receive_chain(peer, 8, 10, 30), 0);
  EXPECT_TRUE(network.dropped.empty());
  peer.m_conflict_time -= boost::posix_time::minutes(11);
  EXPECT_LT(receive_chain(peer, 8, 10, 30), 0);
  EXPECT_EQ(network.dropped, std::vector<boost::uuids::uuid>{peer.m_connection_id});
  EXPECT_LE(network.fails, 1);
}

TEST_F(checkpoint_protocol, a_chain_that_we_have_and_do_not_follow)
{
  // The other chain leaves ours after block 10 and has 31 blocks, and we have all of them. We have stayed with our 21.
  for (uint64_t height = 11; height <= 30; ++height)
    core.alternative_ids.insert(checkpoint_core::id(height, 1));
  const auto say = [this](context_t &peer, uint64_t height, const crypto::hash &top, bool handshake) {
    cryptonote::CORE_SYNC_DATA data{};
    data.current_height = height;
    data.top_id = top;
    peer.m_state = handshake ? context_t::state_before_handshake : context_t::state_normal;
    return handler.process_payload_sync_data(data, peer, handshake);
  };
  context_t &first = network.peers[0], &second = network.peers[1], &honest = network.peers[2];
  const auto is_passed_over = [](const context_t &peer) { return peer.m_state == context_t::state_normal && peer.m_remote_blockchain_height == 0; };

  // While somebody has more blocks that we do not know, we are not synchronized
  EXPECT_FALSE(handler.is_synchronized());
  EXPECT_TRUE(say(honest, 25, checkpoint_core::id(24, 2), true));
  EXPECT_EQ(core.target, 25);
  EXPECT_TRUE(say(first, 31, checkpoint_core::id(30, 1), true));
  EXPECT_TRUE(is_passed_over(first));
  EXPECT_EQ(core.target, 25);
  EXPECT_FALSE(handler.is_synchronized());

  // Two peers tell us about this chain, and their heights are a target for as long as we do not know the last block
  core.alternative_ids.erase(checkpoint_core::id(30, 1));
  honest.m_state = context_t::state_normal;
  honest.m_remote_blockchain_height = 21;
  EXPECT_TRUE(say(first, 31, checkpoint_core::id(30, 1), true));
  EXPECT_TRUE(say(second, 31, checkpoint_core::id(30, 1), true));
  EXPECT_EQ(first.m_state, context_t::state_synchronizing);
  EXPECT_EQ(core.target, 31);
  EXPECT_GE(receive_chain(second, 9, 10, 30), 0);
  EXPECT_EQ(core.target, 31);
  EXPECT_FALSE(handler.is_synchronized());
  network.sent.clear();

  // The second one asks us for blocks. After that, it takes no minutes until we ask it about its next block.
  second.m_last_request_time = boost::posix_time::microsec_clock::universal_time();
  EXPECT_TRUE(say(second, 31, checkpoint_core::id(30, 1), false));
  EXPECT_TRUE(second.m_last_request_time == boost::date_time::not_a_date_time);
  EXPECT_EQ(second.m_state, context_t::state_synchronizing);
  network.sent.clear();

  // Then it is known, and the first one says so. The second one still waits for something, but that does not matter.
  core.alternative_ids.insert(checkpoint_core::id(30, 1));
  EXPECT_GE(receive_chain(first, 9, 10, 30), 0);
  EXPECT_TRUE(is_passed_over(first));
  EXPECT_EQ(second.m_state, context_t::state_synchronizing);
  EXPECT_EQ(second.m_remote_blockchain_height, 31);
  EXPECT_EQ(core.target, 21);
  EXPECT_TRUE(handler.is_synchronized());

  // the same once a minute
  EXPECT_TRUE(say(second, 31, checkpoint_core::id(30, 1), false));
  EXPECT_TRUE(is_passed_over(second));
  EXPECT_TRUE(say(second, 31, checkpoint_core::id(30, 1), false));
  EXPECT_TRUE(is_passed_over(second));

  // a chain that has no more blocks than ours is nothing special
  EXPECT_TRUE(say(second, 21, checkpoint_core::id(20, 1), false));
  EXPECT_EQ(second.m_remote_blockchain_height, 21);

  // nobody has asked for blocks, and nobody has done anything wrong
  EXPECT_TRUE(network.sent.empty());
  EXPECT_TRUE(network.dropped.empty());
  EXPECT_EQ(network.fails, 0);
}

TEST_F(checkpoint_protocol, a_checkpoint_overtakes_blocks_of_another_chain)
{
  // the other chain leaves ours after block 10
  std::map<uint64_t, cryptonote::block> blocks;
  std::vector<crypto::hash> ids{checkpoint_core::id(9), checkpoint_core::id(10)};
  for (uint64_t height = 11; height <= 30; ++height)
  {
    cryptonote::block &block = blocks[height];
    block.major_version = block.minor_version = 1;
    block.timestamp = block.nonce = 0;
    block.prev_id = ids.back();
    block.miner_tx.version = 1;
    block.miner_tx.vin.push_back(cryptonote::txin_gen{height});
    crypto::hash hash;
    do
    {
      ++block.nonce;
      block.invalidate_hashes();
      hash = cryptonote::get_block_hash(block);
    } while (hash.data[0] == 0); // this would be one of ours
    ids.push_back(hash);
  }
  const auto send_chain = [&](context_t &peer) {
    cryptonote::NOTIFY_RESPONSE_CHAIN_ENTRY::request arg{};
    arg.start_height = 9;
    arg.total_height = 31;
    arg.m_block_ids = ids;
    peer.m_expect_response = cryptonote::NOTIFY_RESPONSE_CHAIN_ENTRY::ID;
    peer.m_expect_height = 21;
    peer.m_state = context_t::state_synchronizing;
    EXPECT_GE(receive<cryptonote::NOTIFY_RESPONSE_CHAIN_ENTRY>(arg, peer), 0);
  };
  const auto send_blocks = [&](context_t &peer, uint64_t first, uint64_t last) {
    ASSERT_EQ(peer.m_expect_response, int(cryptonote::NOTIFY_RESPONSE_GET_OBJECTS::ID));
    ASSERT_EQ(peer.m_requested_objects.size(), last - first + 1);
    ASSERT_EQ(peer.m_expect_height, first);
    cryptonote::NOTIFY_RESPONSE_GET_OBJECTS::request arg{};
    arg.current_blockchain_height = 31;
    for (uint64_t height = first; height <= last; ++height)
    {
      arg.blocks.push_back({});
      arg.blocks.back().block = cryptonote::block_to_blob(blocks[height]);
    }
    EXPECT_GE(receive<cryptonote::NOTIFY_RESPONSE_GET_OBJECTS>(arg, peer), 0);
  };
  const auto is_left_alone = [&](const context_t &peer) {
    return peer.m_state == context_t::state_normal && peer.m_expect_response == 0 && peer.m_needed_objects.empty() &&
      peer.m_remote_blockchain_height == 0 && peer.m_conflict_time != boost::date_time::not_a_date_time;
  };
  context_t &first = network.peers[0], &second = network.peers[1];

  // four blocks are on their way when ours at height 13 becomes final
  send_chain(first);
  core.final_height = 13;
  send_blocks(first, 11, 14);
  EXPECT_TRUE(core.alternative.empty());
  EXPECT_TRUE(is_left_alone(first));
  EXPECT_EQ(core.target, 0);

  // Now two peers have this chain, and the checkpoint comes in between their blocks. The first one's thread takes in the
  // blocks of both.
  core.final_height = 0;
  core.becomes_final = {14, 16};
  send_chain(first);
  send_chain(second);
  send_blocks(second, 15, 18);
  EXPECT_TRUE(core.alternative.empty());
  send_blocks(first, 11, 14);
  EXPECT_EQ(core.alternative, std::vector<uint64_t>({11, 12, 13, 14}));
  EXPECT_EQ(core.final_height, 16);
  send_blocks(first, 15, 18);
  EXPECT_TRUE(is_left_alone(first));
  EXPECT_EQ(core.alternative.size(), 4);

  // nobody has done anything wrong
  EXPECT_TRUE(network.dropped.empty());
  EXPECT_EQ(network.fails, 0);
}

namespace
{
  // Pruned nodes keep one of eight stripes of 4096 blocks each, and the newest 5500 blocks of the chain. This node is
  // far behind a chain of 100,000 blocks, and syncs from such nodes.
  struct stripes_core: public test_core
  {
    uint64_t height = 1, target = 100000;
    uint64_t compiled_hashes = 0;                         // Ombre has none yet
    uint32_t pruning_seed = 0;

    static crypto::hash id(uint64_t height)
    {
      crypto::hash hash{};
      ++height;
      std::memcpy(hash.data, &height, sizeof(height));
      return hash;
    }
    uint64_t get_current_blockchain_height() const override { return height; }
    uint64_t get_target_blockchain_height() const { return target; }
    uint32_t get_blockchain_pruning_seed() const { return pruning_seed; }
    bool is_within_compiled_block_hash_area(uint64_t block) const { return block < compiled_hashes; }
    bool has_block_weights(uint64_t block, uint64_t count) const { return block + count <= compiled_hashes; }
    crypto::hash get_block_id_by_height(uint64_t block) const { return block < height ? id(block) : crypto::null_hash; }
    bool have_block(const crypto::hash& block, int *where = NULL) const
    {
      uint64_t after;
      std::memcpy(&after, block.data, sizeof(after));
      if (where)
        *where = HAVE_BLOCK_MAIN_CHAIN;
      return after <= height;
    }
    bool have_block_unlocked(const crypto::hash& block, int *where = NULL) const { return have_block(block, where); }
    uint64_t prevalidate_block_hashes(uint64_t, const std::vector<crypto::hash> &hashes, const std::vector<uint64_t>&) { return hashes.size(); }
  };

  struct stripes_network: public nodetool::p2p_endpoint_stub<cryptonote::cryptonote_connection_context>
  {
    std::vector<cryptonote::cryptonote_connection_context> peers;
    std::vector<std::pair<boost::uuids::uuid, cryptonote::NOTIFY_REQUEST_GET_OBJECTS::request>> requests;
    std::vector<boost::uuids::uuid> dropped;

    bool invoke_notify_to_peer(int command, epee::levin::message_writer message, const epee::net_utils::connection_context_base& context) override
    {
      if (command != cryptonote::NOTIFY_REQUEST_GET_OBJECTS::ID)
        return true;
      epee::byte_slice bytes = message.finalize_notify(command);
      bytes.remove_prefix(sizeof(epee::levin::bucket_head2));
      requests.push_back({context.m_connection_id, {}});
      EXPECT_TRUE(epee::serialization::load_t_from_binary(requests.back().second, epee::to_span(bytes)));
      return true;
    }
    bool drop_connection(const epee::net_utils::connection_context_base& context) override
    {
      dropped.push_back(context.m_connection_id);
      return true;
    }
    void for_each_connection(std::function<bool(cryptonote::cryptonote_connection_context&, nodetool::peerid_type, uint32_t)> f) override
    {
      for (auto &peer : peers)
        if (!f(peer, 1, 0))
          return;
    }
  };

  struct sync_stripes: public ::testing::Test
  {
    typedef cryptonote::cryptonote_connection_context context_t;
    typedef std::pair<uint32_t, uint32_t> stripes;        // the needed one, and the one that new peers should have
    stripes_core core;
    stripes_network network;
    cryptonote::t_cryptonote_protocol_handler<stripes_core> handler{core, &network};

    static uint32_t seed(uint32_t stripe) { return stripe ? tools::make_pruning_seed(stripe, CRYPTONOTE_PRUNING_LOG_STRIPES) : 0; }

    // `sync_pruned` is the option --sync-pruned-blocks
    void start(unsigned out_peers, bool sync_pruned = false)
    {
      auto vm = make_regtest_options(".");
      vm.find(cryptonote::arg_sync_pruned_blocks.name)->second = boost::program_options::variable_value(sync_pruned, false);
      ASSERT_TRUE(handler.init(vm));
      handler.set_max_out_peers(epee::net_utils::zone::public_, out_peers);
      network.peers.reserve(8);
    }
    // a peer with the whole chain, that keeps this stripe, or all blocks if it is 0
    context_t &add_peer(uint32_t stripe)
    {
      network.peers.emplace_back();
      context_t &peer = network.peers.back();
      static_cast<epee::net_utils::connection_context_base&>(peer) =
        {boost::uuids::random_generator()(), MAKE_IPV4_ADDRESS(1, 2, 3, uint8_t(network.peers.size())), false, false};
      peer.m_state = context_t::state_normal;
      peer.m_remote_blockchain_height = core.target;
      peer.m_pruning_seed = seed(stripe);
      return peer;
    }
    // the peer sends the hashes of the next blocks; returns false if it gets dropped for that
    bool receive_hashes(context_t &peer, uint64_t blocks)
    {
      cryptonote::NOTIFY_RESPONSE_CHAIN_ENTRY::request arg{};
      arg.start_height = core.height - 1;
      arg.total_height = core.target;
      for (uint64_t block = 0; block <= blocks; ++block)
        arg.m_block_ids.push_back(core.id(arg.start_height + block));
      arg.m_block_weights.resize(arg.m_block_ids.size(), 1000);
      peer.m_expect_response = cryptonote::NOTIFY_RESPONSE_CHAIN_ENTRY::ID;
      peer.m_expect_height = core.height;
      peer.m_state = context_t::state_synchronizing;
      epee::byte_slice data;
      epee::serialization::store_t_to_binary(arg, data);
      epee::byte_stream out;
      bool handled = false;
      handler.handle_invoke_map(true, arg_id, epee::to_span(data), out, peer, handled);
      EXPECT_TRUE(handled);
      return std::find(network.dropped.begin(), network.dropped.end(), peer.m_connection_id) == network.dropped.end();
    }
    static constexpr int arg_id = cryptonote::NOTIFY_RESPONSE_CHAIN_ENTRY::ID;
  };
}

// Three peers that keep the needed stripe are enough, and the node looks for the next one. Blocks come from public
// peers only, so those on Tor do not count (Monero's fix aa39351aa).
TEST_F(sync_stripes, peers_on_tor_do_not_choose_the_stripe)
{
  start(12);
  for (int i = 0; i < 3; ++i)
    add_peer(0);
  EXPECT_EQ(stripes(1, 2), handler.get_next_needed_pruning_stripe());
  for (context_t &peer : network.peers)
    static_cast<epee::net_utils::connection_context_base&>(peer) =
      {boost::uuids::random_generator()(), net::tor_address::unknown(), false, false};
  EXPECT_EQ(stripes(1, 1), handler.get_next_needed_pruning_stripe());
}

// Nor do peers whose own chain ends before the needed block (Monero's fix b88bdd00b).
TEST_F(sync_stripes, a_peer_counts_if_it_has_the_block)
{
  core.height = CRYPTONOTE_PRUNING_STRIPE_SIZE - 6;
  start(12);
  for (int i = 0; i < 3; ++i)
    add_peer(1);
  network.peers[0].m_remote_blockchain_height = core.height;
  EXPECT_EQ(stripes(1, 1), handler.get_next_needed_pruning_stripe());
  network.peers[0].m_remote_blockchain_height = core.height + 1;
  EXPECT_EQ(stripes(1, 2), handler.get_next_needed_pruning_stripe());

  // the same for the peer that has the next stripe
  context_t &next = add_peer(2);
  next.m_remote_blockchain_height = CRYPTONOTE_PRUNING_STRIPE_SIZE;
  EXPECT_EQ(stripes(1, 2), handler.get_next_needed_pruning_stripe());
  next.m_remote_blockchain_height = CRYPTONOTE_PRUNING_STRIPE_SIZE + 1;
  EXPECT_EQ(stripes(1, 1), handler.get_next_needed_pruning_stripe());
}

// All places for outgoing connections are taken, and a peer cannot send the next blocks. It was dropped to make room
// for one that can, even when another peer with all blocks was there (b88bdd00b).
TEST_F(sync_stripes, a_pruned_peer_stays_while_another_one_has_every_block)
{
  start(2);
  context_t &pruned = add_peer(2), &full = add_peer(0);
  EXPECT_TRUE(receive_hashes(pruned, 100));
  EXPECT_TRUE(network.requests.empty());
  EXPECT_EQ(context_t::state_standby, pruned.m_state);

  full.m_remote_blockchain_height = 1;
  EXPECT_FALSE(receive_hashes(pruned, 100));
  EXPECT_TRUE(network.requests.empty());
}

// With --sync-pruned-blocks, a pruned node can take blocks without what it would prune anyway. That needs the hashes of
// the blocks in the program, and Ombre has none yet. The node asked pruned peers for those blocks all the same, in
// full, which they cannot send (Monero's fix 4dea5b894).
TEST_F(sync_stripes, no_peer_is_asked_for_what_it_has_pruned)
{
  core.height = 5000;                                     // in stripe 2
  core.pruning_seed = seed(1);
  start(12, true);
  context_t &wrong = add_peer(3), &right = add_peer(2);
  EXPECT_TRUE(receive_hashes(wrong, 100));
  EXPECT_TRUE(network.requests.empty());

  EXPECT_TRUE(receive_hashes(right, 100));
  ASSERT_EQ(1u, network.requests.size());
  EXPECT_EQ(right.m_connection_id, network.requests[0].first);
  EXPECT_FALSE(network.requests[0].second.prune);
  ASSERT_FALSE(network.requests[0].second.blocks.empty());
  EXPECT_EQ(core.id(5000), network.requests[0].second.blocks.front());
}

// The same node, once a program has the hashes: now the peer is asked, and told that the pruned blocks will do.
TEST_F(sync_stripes, pruned_blocks_are_enough_where_their_hashes_are_known)
{
  core.height = 5000;
  core.compiled_hashes = 50000;
  core.pruning_seed = seed(1);
  start(12, true);
  context_t &wrong = add_peer(3);
  EXPECT_TRUE(receive_hashes(wrong, 100));
  ASSERT_EQ(1u, network.requests.size());
  EXPECT_TRUE(network.requests[0].second.prune);
  ASSERT_FALSE(network.requests[0].second.blocks.empty());
  EXPECT_EQ(core.id(5000), network.requests[0].second.blocks.front());
}

// A wallet's transaction goes out over Tor or I2P if the node uses one of them. Without a connection there, it went
// nowhere and was marked as sent all the same. Ombre's network has few such nodes, so that is the usual case at first
// (Monero's fix 62332dfe7).
TEST(node_server, own_transactions_need_a_connection_on_tor)
{
  const auto send = [](const std::vector<std::string> &tx_proxy) {
    const path_t dir = create_temp_dir("tx-proxy-%%%%%%%%%%%%%%%%");
    EXPECT_FALSE(dir.empty());
    auto cleanup = epee::misc_utils::create_scope_leave_handler([&dir]{ remove_tree(dir); });
    test_core pr_core;
    cryptonote::t_cryptonote_protocol_handler<test_core> cprotocol(pr_core, NULL);
    Server server(cprotocol);
    cprotocol.set_p2p_endpoint(&server);
    auto vm = make_regtest_options(dir);
    vm.find(cryptonote::arg_offline.name)->second = boost::program_options::variable_value(false, false);
    vm.find(nodetool::arg_p2p_bind_port.name)->second = boost::program_options::variable_value(std::string("0"), false);
    vm.find(nodetool::arg_tx_proxy.name)->second = boost::program_options::variable_value(tx_proxy, false);
    EXPECT_TRUE(server.init(vm));
    nodetool::i_p2p_endpoint<cryptonote::cryptonote_connection_context>& endpoint = server;
    const auto zone = endpoint.send_txs({cryptonote::blobdata(1, 'x')}, epee::net_utils::zone::invalid, boost::uuids::nil_uuid(), cryptonote::relay_method::local);
    EXPECT_TRUE(server.deinit());
    return zone;
  };
  EXPECT_EQ(epee::net_utils::zone::public_, send({}));
  EXPECT_EQ(epee::net_utils::zone::invalid, send({"tor,127.0.0.1:9050"}));
}

// Every minute, a node visits one of the peers that it only knows from others. If the peer answers, it gets into the
// list of good peers, and was entered there under the ID that the others had told. An ID changes with each start, and
// a node never connects to a peer that has its own ID (Monero's fix 10906543f).
// No address of this computer gets into the lists, so the visitor knows a public one and asks a SOCKS proxy for it. The
// proxy is a few lines here that always connect to the same port.
TEST(node_server, a_visited_peer_is_known_by_its_own_id)
{
  using tcp = boost::asio::ip::tcp;
  struct node
  {
    const path_t dir = create_temp_dir("visited-%%%%%%%%%%%%%%%%");
    test_core pr_core;
    cryptonote::t_cryptonote_protocol_handler<test_core> cprotocol{pr_core, NULL};
    Server server{cprotocol};
    std::thread worker;

    void start(const std::vector<nodetool::peerlist_entry> &known, const std::string &proxy)
    {
      cprotocol.set_p2p_endpoint(&server);
      auto vm = make_regtest_options(dir);
      const auto set = [&vm](const std::string &name, const boost::any &value) { vm.find(name)->second = boost::program_options::variable_value(value, false); };
      set(cryptonote::arg_offline.name, false);
      set(nodetool::arg_p2p_bind_port.name, std::string("0"));
      set(nodetool::arg_no_igd.name, true);
      set(nodetool::arg_in_peers.name, int64_t(4));
      nodetool::peerlist_types peers{};
      peers.gray = known;
      boost::filesystem::create_directories(dir / "fake");
      ASSERT_TRUE(nodetool::peerlist_storage{}.store((dir / "fake" / P2P_NET_DATA_FILENAME).string(), peers));
      ASSERT_TRUE(server.init(vm, proxy));
      worker = std::thread([this] { server.run(); });
    }
    ~node()
    {
      server.send_stop_signal();
      if (worker.joinable())
        worker.join();
      server.deinit();
      remove_tree(dir);
    }
  };
  struct socks_proxy
  {
    boost::asio::io_context io;
    tcp::acceptor acceptor{io, tcp::endpoint(boost::asio::ip::address_v4::loopback(), 0)};
    tcp::socket client{io}, target{io};
    std::array<char, 4096> there, back;
    std::thread worker;

    uint16_t port() const { return acceptor.local_endpoint().port(); }
    static void forward(tcp::socket &from, tcp::socket &to, std::array<char, 4096> &data)
    {
      from.async_read_some(boost::asio::buffer(data), [&from, &to, &data](boost::system::error_code error, size_t size) {
        if (!error)
          boost::asio::write(to, boost::asio::buffer(data, size), error);
        if (!error)
          return forward(from, to, data);
        boost::system::error_code ignored;
        to.shutdown(tcp::socket::shutdown_both, ignored);
      });
    }
    void start(uint16_t target_port)
    {
      acceptor.async_accept(client, [this, target_port](boost::system::error_code error) {
        if (error)
          return;
        // version 4: 4, 1, port, address, user (empty here), 0; the answer has 8 bytes
        std::array<char, 9> request;
        boost::asio::read(client, boost::asio::buffer(request));
        target.connect({boost::asio::ip::address_v4::loopback(), target_port});
        const std::array<char, 8> granted{{0, 90}};
        boost::asio::write(client, boost::asio::buffer(granted));
        forward(client, target, there);
        forward(target, client, back);
      });
      worker = std::thread([this] { io.run(); });
    }
    ~socks_proxy()
    {
      io.stop();
      if (worker.joinable())
        worker.join();
    }
  } proxy;
  constexpr nodetool::peerid_type hearsay = 12345;
  const epee::net_utils::network_address address = MAKE_IPV4_ADDRESS_PORT(1, 2, 3, 4, 48080);
  node visited, visitor;
  ASSERT_NO_FATAL_FAILURE(visited.start({}, {}));
  proxy.start(visited.server.get_this_peer_port());
  ASSERT_NO_FATAL_FAILURE(visitor.start({make_peer(address, hearsay, 100)}, "127.0.0.1:" + std::to_string(proxy.port())));
  for (int i = 0; i < 100 && visitor.server.get_public_white_peers_count() == 0; ++i)
    std::this_thread::sleep_for(std::chrono::milliseconds(100));
  std::vector<nodetool::peerlist_entry> gray, white;
  visitor.server.get_public_peerlist(gray, white);
  ASSERT_EQ(1u, white.size());
  EXPECT_TRUE(gray.empty());
  EXPECT_EQ(address, white[0].adr);
  EXPECT_NE(hearsay, white[0].id);
  EXPECT_NE(0u, white[0].id);
}

TEST(node_server, race_condition)
{
  struct contexts {
    using cryptonote = cryptonote::cryptonote_connection_context;
    using p2p = nodetool::p2p_connection_context_t<cryptonote>;
  };
  using context_t = contexts::cryptonote;
  using options_t = boost::program_options::variables_map;
  using options_description_t = boost::program_options::options_description;
  using worker_t = std::thread;
  struct protocol_t {
  private:
    using p2p_endpoint_t = nodetool::i_p2p_endpoint<context_t>;
    using lock_t = std::mutex;
    using condition_t = std::condition_variable_any;
    using unique_lock_t = std::unique_lock<lock_t>;
    p2p_endpoint_t *p2p_endpoint;
    lock_t lock;
    condition_t condition;
    bool started{};
    size_t counter{};
  public:
    using payload_t = cryptonote::CORE_SYNC_DATA;
    using blob_t = cryptonote::blobdata;
    using connection_context = context_t;
    using payload_type = payload_t;
    using relay_t = cryptonote::relay_method;
    using string_t = std::string;
    using span_t = epee::span<const uint8_t>;
    using blobs_t = epee::span<const cryptonote::blobdata>;
    using connections_t = std::list<cryptonote::connection_info>;
    using block_queue_t = cryptonote::block_queue;
    using stripes_t = std::pair<uint32_t, uint32_t>;
    using byte_stream_t = epee::byte_stream;
    struct core_events_t: cryptonote::i_core_events {
      uint64_t get_current_blockchain_height() const override { return {}; }
      bool is_synchronized() const override { return {}; }
      void on_transactions_relayed(blobs_t blobs, relay_t relay) override {}
    };
    int handle_invoke_map(bool is_notify, int command, const span_t in, byte_stream_t &out, context_t &context, bool &handled) {
      return {};
    }
    bool on_idle() {
      if (not p2p_endpoint)
        return {};
      {
        unique_lock_t guard(lock);
        if (not started)
          started = true;
        else
          return {};
      }
      std::vector<blob_t> txs(128 / 64 * 1024 * 1024, blob_t(1, 'x'));
      worker_t worker([this]{
        p2p_endpoint->for_each_connection(
          [this](context_t &, uint64_t, uint32_t){
            {
              unique_lock_t guard(lock);
              ++counter;
              condition.notify_all();
              condition.wait(guard, [this]{ return counter >= 3; });
            }
            std::this_thread::sleep_for(std::chrono::milliseconds(8));
            return false;
          }
        );
      });
      {
        unique_lock_t guard(lock);
        ++counter;
        condition.notify_all();
        condition.wait(guard, [this]{ return counter >= 3; });
        ++counter;
        condition.notify_all();
        condition.wait(guard, [this]{ return counter >= 5; });
      }
      p2p_endpoint->send_txs(
        std::move(txs),
        epee::net_utils::zone::public_,
        {},
        relay_t::fluff
      );
      worker.join();
      return {};
    }
    bool init(const options_t &options) { return {}; }
    bool deinit() { return {}; }
    void set_p2p_endpoint(p2p_endpoint_t *p2p_endpoint) {
      this->p2p_endpoint = p2p_endpoint;
    }
    bool process_payload_sync_data(const payload_t &payload, contexts::p2p &context, bool is_inital) {
      context.m_state = context_t::state_normal;
      context.m_needed_objects.resize(512 * 1024);
      {
        unique_lock_t guard(lock);
        ++counter;
        condition.notify_all();
        condition.wait(guard, [this]{ return counter >= 3; });
        ++counter;
        condition.notify_all();
        condition.wait(guard, [this]{ return counter >= 5; });
      }
      return true;
    }
    bool get_payload_sync_data(blob_t &blob) { return {}; }
    bool get_payload_sync_data(payload_t &payload) { return {}; }
    bool on_callback(context_t &context) { return {}; }
    core_events_t &get_core(){ static core_events_t core_events; return core_events;}
    void log_connections() {}
    connections_t get_connections() { return {}; }
    const block_queue_t &get_block_queue() const {
      static block_queue_t block_queue;
      return block_queue;
    }
    void stop() {}
    void on_connection_close(context_t &context) {}
    void set_max_out_peers(epee::net_utils::zone zone, unsigned int max) {}
    bool no_sync() const { return {}; }
    void set_no_sync(bool value) {}
    string_t get_peers_overview() const { return {}; }
    stripes_t get_next_needed_pruning_stripe() const { return {}; }
    bool needs_new_sync_connections(epee::net_utils::zone zone) const { return {}; }
    bool is_busy_syncing() { return {}; }
  };
  using node_server_t = nodetool::node_server<protocol_t>;
  auto conduct_test = [](protocol_t &protocol){
    struct messages {
      struct core {
        using sync = cryptonote::CORE_SYNC_DATA;
      };
      using handshake = nodetool::COMMAND_HANDSHAKE_T<core::sync>;
    };
    using handler_t = epee::levin::async_protocol_handler<context_t>;
    using connection_t = epee::net_utils::connection<handler_t>;
    using connection_ptr = boost::shared_ptr<connection_t>;
    using shared_state_t = typename connection_t::shared_state;
    using shared_state_ptr = std::shared_ptr<shared_state_t>;
    using io_context_t = boost::asio::io_context;
    using work_t = boost::asio::executor_work_guard<boost::asio::io_context::executor_type>;
    using work_ptr = std::shared_ptr<work_t>;
    using workers_t = std::vector<std::thread>;
    using endpoint_t = boost::asio::ip::tcp::endpoint;
    using event_t = epee::simple_event;
    struct command_handler_t: epee::levin::levin_commands_handler<context_t> {
      using span_t = epee::span<const uint8_t>;
      using byte_stream_t = epee::byte_stream;
      int invoke(int, const span_t, byte_stream_t &, context_t &) override { return {}; }
      int notify(int, const span_t, context_t &) override { return {}; }
      void callback(context_t &) override {}
      void on_connection_new(context_t &) override {}
      void on_connection_close(context_t &) override {}
      ~command_handler_t() override {}
      static void destroy(epee::levin::levin_commands_handler<context_t>* ptr) { delete ptr; }
    };
    io_context_t io_context;
    work_ptr work = std::make_shared<work_t>(io_context.get_executor());
    workers_t workers;
    while (workers.size() < 4) {
      workers.emplace_back([&io_context]{
        io_context.run();
      });
    }
    boost::asio::post(io_context, [&]{
      protocol.on_idle();
    });
    boost::asio::post(io_context, [&]{
      protocol.on_idle();
    });
    shared_state_ptr shared_state = std::make_shared<shared_state_t>();
    shared_state->set_handler(new command_handler_t, &command_handler_t::destroy);
    connection_ptr conn{new connection_t(io_context, shared_state, {}, {})};
    endpoint_t endpoint(boost::asio::ip::make_address("127.0.0.2"), 48080);
    conn->socket().connect(endpoint);
    conn->socket().set_option(boost::asio::ip::tcp::socket::reuse_address(true));
    conn->start({}, {});
    context_t context;
    conn->get_context(context);
    event_t handshaked;
    typename messages::handshake::request_t msg{{
      ::config::NETWORK_ID,
      58080,
    }};
    epee::net_utils::async_invoke_remote_command2<typename messages::handshake::response>(
      context,
      messages::handshake::ID,
      msg,
      *shared_state,
      [conn, &handshaked](int code, const typename messages::handshake::response &msg, context_t &context){
        EXPECT_TRUE(code >= 0);
        handshaked.raise();
      },
      P2P_DEFAULT_HANDSHAKE_INVOKE_TIMEOUT
    );
    handshaked.wait();
    boost::asio::post(conn->strand_, [conn]{
      conn->cancel();
    });
    conn.reset();
    work.reset();
    for (auto& w: workers) {
      w.join();
    }
  };
  using path_t = boost::filesystem::path;
  using ec_t = boost::system::error_code;
  auto remove_tree = [](const path_t &path){
    ec_t ec;
    boost::filesystem::remove_all(path, ec);
  };
  const auto dir = create_temp_dir();
  ASSERT_TRUE(not dir.empty());
  protocol_t protocol{};
  node_server_t node_server(protocol);
  protocol.set_p2p_endpoint(&node_server);
  node_server.init(
    [&dir]{
      options_t options;
      boost::program_options::store(
        boost::program_options::command_line_parser({
          // not 127.0.0.1: Linux also gives port 48080 to outgoing connections, and after an earlier
          // test closes such a connection, 127.0.0.1:48080 stays taken for 60 s (see bind_same_p2p_port)
          "--p2p-bind-ip=127.0.0.2",
          "--p2p-bind-port=48080",
          "--out-peers=0",
          "--data-dir",
          dir.string(),
          "--add-exclusive-node=127.0.0.2:48080",
          "--check-updates=disabled",
          "--disable-dns-checkpoints",
        }).options([]{
          options_description_t options_description{};
          cryptonote::core::init_options(options_description);
          node_server_t::init_options(options_description);
          return options_description;
        }()).run(),
        options
      );
      return options;
    }()
  );
  worker_t worker([&]{
    node_server.run();
  });
  conduct_test(protocol);
  node_server.send_stop_signal();
  worker.join();
  node_server.deinit();
  remove_tree(dir);
}

TEST(regtest, isolates_p2p_state_from_mainnet_data_dir)
{
  const path_t dir = create_temp_dir("regtest-%%%%%%%%%%%%%%%%");
  ASSERT_TRUE(!dir.empty());
  auto cleanup = epee::misc_utils::create_scope_leave_handler([&dir]{
    remove_tree(dir);
  });

  nodetool::peerlist_types peers{};
  peers.white.push_back(make_peer(MAKE_IPV4_ADDRESS_PORT(11, 22, 33, 44, 18080), 1, 100));
  peers.gray.push_back(make_peer(MAKE_IPV4_ADDRESS_PORT(55, 66, 77, 88, 18080), 2, 200));

  const path_t mainnet_state = dir / P2P_NET_DATA_FILENAME;
  ASSERT_TRUE(nodetool::peerlist_storage{}.store(mainnet_state.string(), peers));

  test_core pr_core;
  cryptonote::t_cryptonote_protocol_handler<test_core> cprotocol(pr_core, NULL);
  Server server(cprotocol);
  cprotocol.set_p2p_endpoint(&server);

  const auto vm = make_regtest_options(dir);
  ASSERT_TRUE(server.init(vm));
  ASSERT_EQ(0u, server.get_public_white_peers_count());
  ASSERT_EQ(0u, server.get_public_gray_peers_count());
  ASSERT_TRUE(server.deinit());

  const path_t regtest_state = dir / "fake" / P2P_NET_DATA_FILENAME;
  ASSERT_TRUE(boost::filesystem::exists(regtest_state));

  auto base_storage = nodetool::peerlist_storage::open(mainnet_state.string());
  ASSERT_TRUE(bool(base_storage));
  nodetool::peerlist_types base_public = base_storage->take_zone(epee::net_utils::zone::public_);
  EXPECT_EQ(1u, base_public.white.size());
  EXPECT_EQ(1u, base_public.gray.size());

  auto regtest_storage = nodetool::peerlist_storage::open(regtest_state.string());
  ASSERT_TRUE(bool(regtest_storage));
  nodetool::peerlist_types regtest_public = regtest_storage->take_zone(epee::net_utils::zone::public_);
  EXPECT_TRUE(regtest_public.white.empty());
  EXPECT_TRUE(regtest_public.gray.empty());
}

namespace nodetool { template class node_server<cryptonote::t_cryptonote_protocol_handler<test_core>>; }
namespace cryptonote { template class t_cryptonote_protocol_handler<test_core>; }
