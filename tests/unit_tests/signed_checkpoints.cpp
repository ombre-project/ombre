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

#include <boost/filesystem.hpp>
#include <initializer_list>
#include <sodium/crypto_core_ed25519.h>
#include <sodium/crypto_hash_sha512.h>
#include <sodium/crypto_scalarmult_ed25519.h>
#include <sodium/crypto_sign.h>

#include "checkpoints/signed_checkpoints.h"
#include "crypto/crypto.h"
#include "file_io_utils.h"
#include "string_tools.h"

using namespace cryptonote;
typedef signed_checkpoints::verdict verdict;

namespace
{
  // Everybody knows these keys: the seed of the signer with this number is one byte, 32 times.
  typedef std::array<uint8_t, crypto_sign_SECRETKEYBYTES> secret_key;

  std::pair<signer_key, secret_key> make_keys(uint8_t number)
  {
    std::array<uint8_t, crypto_sign_SEEDBYTES> seed;
    seed.fill(number + 1);
    std::pair<signer_key, secret_key> keys;
    crypto_sign_seed_keypair(keys.first.data(), keys.second.data(), seed.data());
    return keys;
  }

  signer_list make_list(uint8_t number = 1, uint64_t first_height = 0, uint8_t first_key = 0)
  {
    signer_list list{number, first_height, 1000u + number, 3, {}};
    for (uint8_t i = 0; i < 5; ++i)
      list.keys.push_back(make_keys(first_key + i).first);
    return list;
  }

  // signers 3 and 4 are from outside. Whoever only reads the signatures does not know what these texts mean.
  signer_list make_list_with_bonds(uint8_t number = 1, uint64_t first_height = 0, uint8_t first_key = 0)
  {
    signer_list list = make_list(number, first_height, first_key);
    list.bond = 5000000 * COIN;
    list.bonds[3] = list.bonds[4] = {"address", "proof"};
    return list;
  }

  crypto::hash make_hash(uint8_t byte)
  {
    crypto::hash hash;
    memset(hash.data, byte, sizeof(hash.data));
    return hash;
  }

  signed_checkpoint make_checkpoint(uint64_t height, uint8_t block = 1, uint8_t list = 1)
  {
    return {list, TESTNET, height, make_hash(block), height - 5, make_hash(0)};
  }

  checkpoint_signature sign(const signed_checkpoint &checkpoint, uint8_t key)
  {
    const std::string message = checkpoint.to_blob();
    checkpoint_signature signature;
    crypto_sign_detached(signature.data(), NULL, reinterpret_cast<const unsigned char*>(message.data()), message.size(), make_keys(key).second.data());
    return signature;
  }

  // The owner of a key can make any number of valid signatures for one message, one for each nonce. He can also add a point of
  // small order to the first half, and then it depends on the version of libsodium whether the signature is valid.
  checkpoint_signature sign_again(const signed_checkpoint &checkpoint, uint8_t key, uint8_t nonce, bool add_small_order = false)
  {
    const auto keys = make_keys(key);
    std::array<uint8_t, 64> secret, challenge;
    crypto_hash_sha512(secret.data(), keys.second.data(), 32);
    secret[0] &= 248;
    secret[31] = (secret[31] & 127) | 64;

    std::array<uint8_t, 32> r{{nonce}}, k, s;
    checkpoint_signature signature;
    crypto_scalarmult_ed25519_base_noclamp(signature.data(), r.data());
    if (add_small_order)
    {
      std::array<uint8_t, 32> minus_one; // (0, -1) has order 2
      minus_one.fill(0xff);
      minus_one[0] = 0xec;
      minus_one[31] = 0x7f;
      EXPECT_EQ(crypto_core_ed25519_add(signature.data(), signature.data(), minus_one.data()), 0);
    }
    std::string message(signature.begin(), signature.begin() + 32);
    message.append(keys.first.begin(), keys.first.end());
    message += checkpoint.to_blob();
    crypto_hash_sha512(challenge.data(), reinterpret_cast<const unsigned char*>(message.data()), message.size());
    crypto_core_ed25519_scalar_reduce(k.data(), challenge.data());
    crypto_core_ed25519_scalar_mul(s.data(), k.data(), secret.data());
    crypto_core_ed25519_scalar_add(signature.data() + 32, r.data(), s.data());
    return signature;
  }

  // Signer i of a list has key i, unless the list was made with another first key
  checkpoint_record make_record(const signed_checkpoint &checkpoint, std::initializer_list<uint8_t> signers, uint8_t first_key = 0)
  {
    checkpoint_record record{checkpoint, {}};
    for (const uint8_t signer : signers)
      record.signatures[signer] = sign(checkpoint, first_key + signer);
    return record;
  }

  checkpoint_record read(const std::string &blob)
  {
    checkpoint_record record;
    EXPECT_TRUE(checkpoint_record::from_blob(blob, record));
    return record;
  }

  std::vector<int> signers_of(const checkpoint_record &record)
  {
    std::vector<int> signers;
    for (const auto &signature : record.signatures)
      signers.push_back(signature.first);
    return signers;
  }

  struct signed_checkpoints_test: public ::testing::Test
  {
    signed_checkpoints points;
    signed_checkpoints::clock::time_point now = signed_checkpoints::clock::time_point() + std::chrono::hours(1);
    uint64_t tip = 1000000;

    void SetUp() override
    {
      ASSERT_TRUE(points.init(TESTNET, {make_list()}));
    }

    signed_checkpoints::outcome add(const checkpoint_record &record)
    {
      return points.add(record.to_blob(), tip, now);
    }

    signed_checkpoints::outcome add(const signed_checkpoint &checkpoint, std::initializer_list<uint8_t> signers)
    {
      return add(make_record(checkpoint, signers));
    }
  };

  struct bonds_test: public signed_checkpoints_test
  {
    void SetUp() override
    {
      ASSERT_TRUE(points.init(TESTNET, {make_list_with_bonds()}));
    }

    //! the heights and the signers of the claims that nobody has judged yet
    std::vector<std::pair<uint64_t, std::vector<int>>> get_claims() const
    {
      std::vector<std::pair<uint64_t, std::vector<int>>> claims;
      for (const checkpoint_record &claim : points.get_claims())
        claims.emplace_back(claim.body.height, signers_of(claim));
      return claims;
    }
  };
  typedef std::vector<std::pair<uint64_t, std::vector<int>>> claims;
}

// Whoever reads or writes records in another language can take this one as an example. Python's cryptography package made it.
TEST(signed_checkpoints, format)
{
  static const char keys[][65] = {
    "8a88e3dd7409f195fd52db2d3cba5d72ca6709bf1d94121bf3748801b40f6f5c",
    "8139770ea87d175f56a35466c34c7ecccb8d8a91b4ee37a25df60f5b8fc9b394",
    "ed4928c628d1c2c6eae90338905995612959273a5c63f93636c14614ac8737d1",
    "ca93ac1705187071d67b83c7ff0efe8108e8ec4530575d7726879333dbdabe7c",
    "6e7a1cdd29b0b78fd13af4c5598feff4ef2a97166e3ca6f2e4fbfccd80505bf1"
  };
  static const char hex[] =
    "4f4d42524e4f54310102ce04000000000000000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1fc904"
    "000000000000202122232425262728292a2b2c2d2e2f303132333435363738393a3b3c3d3e3f0300777be4a35cdf9b069fc6bcd8"
    "c51260fc75cb0040d8d8482fd7913ada7cfba1a2b692e43895510719cb4589f73c9e786982a5180a0c6e0d01f8e4ad93099ee40e"
    "02b89dd8b64b3392cf55d38f667496b3612f865bcc77828bdca5e5a0b188276407dc2a965e97a07a87c1e0fddbd3d6a192e1aed4"
    "8ef5a4d1452c1f8853109b6d0b046c9184ef7cb2ebe201202eb7055e76d82f94c4814ee88bab9bc8681ab0027e611860cd4643ea"
    "aebf712293698a97f032d519857d40f3dd7291bbbba3c20cb505";

  std::string list = "1:0:1001:3:";
  for (const char *key : keys)
    list += std::string(key) + ",";
  list.pop_back();
  signer_list signers;
  ASSERT_TRUE(signer_list::from_string(list, signers));
  EXPECT_EQ(signers.keys, make_list().keys);
  EXPECT_EQ(signers.number, 1);
  EXPECT_EQ(signers.first_height, 0);
  EXPECT_EQ(signers.app_id, 1001);
  EXPECT_EQ(signers.threshold, 3);

  std::string blob;
  ASSERT_TRUE(epee::string_tools::parse_hexstr_to_binbuff(hex, blob));
  const checkpoint_record record = read(blob);
  EXPECT_EQ(record.body.list, 1);
  EXPECT_EQ(record.body.network, 2);
  EXPECT_EQ(record.body.height, 1230);
  EXPECT_EQ(epee::string_tools::pod_to_hex(record.body.hash), "000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f");
  EXPECT_EQ(record.body.prev_height, 1225);
  EXPECT_EQ(epee::string_tools::pod_to_hex(record.body.prev_hash), "202122232425262728292a2b2c2d2e2f303132333435363738393a3b3c3d3e3f");
  EXPECT_EQ(signers_of(record), std::vector<int>({0, 2, 4}));
  EXPECT_EQ(record.body.to_blob(), blob.substr(0, 90));
  EXPECT_EQ(record.to_blob(), blob);
  EXPECT_EQ(make_record(record.body, {0, 2, 4}).to_blob(), blob);

  signed_checkpoints points;
  ASSERT_TRUE(points.init(STAGENET, {signers}));
  EXPECT_EQ(points.add(blob, 0, signed_checkpoints::clock::now()).what, verdict::complete);
}

TEST(signed_checkpoints, wrong_format)
{
  signed_checkpoints points;
  ASSERT_TRUE(points.init(TESTNET, {make_list()}));
  const std::string good = make_record(make_checkpoint(100), {0, 1, 3}).to_blob();
  std::vector<std::string> wrong{"", "OMBRNOT1", good.substr(0, 90), good.substr(0, good.size() - 1), good + '\0', good.substr(0, 91), good.substr(0, 91 + 65)};
  const auto with = [&good](size_t at, char byte) { std::string blob = good; blob[at] = byte; return blob; };
  wrong.push_back(with(7, '2'));            // the magic
  wrong.push_back(with(90, 2));             // the number of signatures
  wrong.push_back(with(90, 4));
  wrong.push_back(with(91 + 65, 0));        // one signer twice
  wrong.push_back(with(91 + 65, 4));        // signers out of order
  wrong.push_back(with(50, 100));           // the one before is at the same height,
  wrong.push_back(with(51, 1));             // or above
  checkpoint_record record;
  for (const std::string &blob : wrong)
  {
    EXPECT_FALSE(checkpoint_record::from_blob(blob, record)) << epee::string_tools::buff_to_hex_nodelimer(blob);
    EXPECT_EQ(points.add(blob, 1000, signed_checkpoints::clock::now()).what, verdict::wrong_format);
  }

  // a signer hands over the contract's decision like this, but no node sends it to another one
  const std::string decision = make_record(make_checkpoint(100), {}).to_blob();
  EXPECT_EQ(decision.size(), 91);
  EXPECT_TRUE(checkpoint_record::from_blob(decision, record));
  EXPECT_EQ(points.add(decision, 1000, signed_checkpoints::clock::now()).what, verdict::wrong_format);
  EXPECT_EQ(points.add(good, 1000, signed_checkpoints::clock::now()).what, verdict::complete);
}

TEST(signed_checkpoints, any_bytes)
{
  // whatever comes in: nothing breaks, and there is only one way to write a record
  const std::string good = make_record(make_checkpoint(100), {0, 1, 2, 3, 4}).to_blob();
  size_t accepted = 0;
  for (size_t i = 0; i < 20000; ++i)
  {
    std::string blob = good.substr(0, crypto::rand<uint32_t>() % 3 ? good.size() : crypto::rand<uint32_t>() % (good.size() + 1));
    for (size_t changes = crypto::rand<uint32_t>() % 4; changes > 0 && !blob.empty(); --changes)
      blob[crypto::rand<uint32_t>() % 2 ? crypto::rand<uint32_t>() % blob.size() : std::min<size_t>(90, blob.size() - 1)] = crypto::rand<char>();
    checkpoint_record record;
    if (checkpoint_record::from_blob(blob, record))
    {
      ++accepted;
      EXPECT_EQ(record.to_blob(), blob);
      EXPECT_LT(record.body.prev_height, record.body.height);
    }
  }
  EXPECT_GT(accepted, 1000);
}

TEST(signed_checkpoints, signer_list_from_text)
{
  const std::string key = "8a88e3dd7409f195fd52db2d3cba5d72ca6709bf1d94121bf3748801b40f6f5c";
  signer_list list;
  EXPECT_TRUE(signer_list::from_string("7:123:456:1:" + key, list));
  EXPECT_EQ(list.number, 7);
  EXPECT_EQ(list.first_height, 123);
  EXPECT_EQ(list.app_id, 456);
  EXPECT_EQ(list.threshold, 1);
  ASSERT_EQ(list.keys.size(), 1);
  EXPECT_EQ(list.keys[0], make_keys(0).first);
  const std::vector<std::string> wrong{"", "::::", "7:123:456:1", "7:123:456:1:", "7:123:456:1:" + key + ",", "7:123:456:1:" + key + ":",
    "7:123:456:1:" + key.substr(2), "7:123:456:1:" + key + "00", "7:123:456:1:zz" + key.substr(2), "256:123:456:1:" + key, "7:123:456:256:" + key,
    "-1:123:456:1:" + key, "7:-1:456:1:" + key, "7:123:x:1:" + key, "7:123:18446744073709551616:1:" + key};
  for (const std::string &text : wrong)
    EXPECT_FALSE(signer_list::from_string(text, list)) << text;
}

TEST(signed_checkpoints, signer_list_with_bonds_from_text)
{
  const std::string a = "8a88e3dd7409f195fd52db2d3cba5d72ca6709bf1d94121bf3748801b40f6f5c", b = "8139770ea87d175f56a35466c34c7ecccb8d8a91b4ee37a25df60f5b8fc9b394";
  signer_list list = make_list_with_bonds();
  ASSERT_TRUE(signer_list::from_string("7:123:456:1:5000000:" + a + "/exempt," + b + "/ADDRESS/PROOF", list));
  EXPECT_EQ(list.number, 7);
  EXPECT_EQ(list.first_height, 123);
  EXPECT_EQ(list.app_id, 456);
  EXPECT_EQ(list.threshold, 1);
  EXPECT_EQ(list.bond, 5000000 * COIN);
  EXPECT_EQ(list.keys, (std::vector<signer_key>{make_keys(0).first, make_keys(1).first}));
  ASSERT_EQ(list.bonds.size(), 1u);
  EXPECT_EQ(list.bonds.at(1).address, "ADDRESS");
  EXPECT_EQ(list.bonds.at(1).proof, "PROOF");
  // all of them may be exempt, and the most is all there is
  EXPECT_TRUE(signer_list::from_string("7:123:456:1:1000000000:" + a + "/exempt," + b + "/exempt", list));
  EXPECT_EQ(list.bond, MONEY_SUPPLY);
  EXPECT_TRUE(list.bonds.empty());
  // a list without bonds leaves nothing of what was there before
  ASSERT_TRUE(signer_list::from_string("7:123:456:1:5:" + b + "/ADDRESS/PROOF", list));
  ASSERT_TRUE(signer_list::from_string("7:123:456:1:" + a, list));
  EXPECT_EQ(list.bond, 0u);
  EXPECT_TRUE(list.bonds.empty());

  const std::vector<std::string> wrong{"7:123:456:1:0:" + a + "/exempt", "7:123:456:1:1000000001:" + a + "/exempt", "7:123:456:1:-5:" + a + "/exempt",
    "7:123:456:1:x:" + a + "/exempt", "7:123:456:1::" + a + "/exempt", "7:123:456:1:1.5:" + a + "/exempt", "7:123:456:1:18446744074:" + a + "/exempt",
    "7:123:456:1:5:" + a, "7:123:456:1:5:" + a + "/", "7:123:456:1:5:" + a + "/ADDRESS", "7:123:456:1:5:" + a + "/exempt/", "7:123:456:1:5:" + a + "/a/b/c",
    "7:123:456:1:5:/exempt", "7:123:456:1:5:", "7:123:456:1:5:" + a + "/exempt,", "7:123:456:1:" + a + "/exempt", "7:123:456:1:" + a + "/ADDRESS/PROOF",
    "7:123:456:1:5:5:" + a + "/exempt"};
  for (const std::string &text : wrong)
  {
    const bool good = signer_list::from_string(text, list);
    // three parts are always somebody from outside, and signer_bonds says what is wrong with him
    EXPECT_EQ(good, text == "7:123:456:1:5:" + a + "/exempt/") << text;
  }
}

TEST(signed_checkpoints, possible_lists_with_bonds)
{
  signed_checkpoints points;
  signer_list list = make_list_with_bonds();
  EXPECT_TRUE(points.init(TESTNET, {list}));
  EXPECT_TRUE(points.init(TESTNET, {make_list(1, 0), make_list_with_bonds(2, 100, 5), make_list(3, 200)}));
  // three exempt signers must be left, so that spent bonds cannot stop the checkpoints
  list.bonds[0] = {"address", "proof"};
  EXPECT_FALSE(points.init(TESTNET, {list}));
  list.threshold = 2;
  EXPECT_TRUE(points.init(TESTNET, {list}));
  // and never fewer than two, because it takes two of them
  list.threshold = 1;
  EXPECT_TRUE(points.init(TESTNET, {list}));
  list.bonds[1] = {"address", "proof"};
  EXPECT_FALSE(points.init(TESTNET, {list}));
  list = make_list_with_bonds();
  list.bond = 0;
  EXPECT_FALSE(points.init(TESTNET, {list}));
  list = make_list_with_bonds();
  list.bonds[5] = list.bonds[4];
  list.bonds.erase(4);
  EXPECT_FALSE(points.init(TESTNET, {list}));
  // a set of signers has to fit into a byte
  list = make_list_with_bonds();
  for (uint8_t i = 5; i < 8; ++i)
    list.keys.push_back(make_keys(i).first);
  EXPECT_TRUE(points.init(TESTNET, {list}));
  list.keys.push_back(make_keys(8).first);
  EXPECT_FALSE(points.init(TESTNET, {list}));
  list.bonds.clear();
  EXPECT_TRUE(points.init(TESTNET, {list}));

  ASSERT_TRUE(points.init(TESTNET, {make_list(1, 50), make_list_with_bonds(2, 100, 5)}));
  EXPECT_FALSE(points.find_list(49));
  ASSERT_TRUE(points.find_list(99) && points.find_list(100));
  EXPECT_TRUE(points.find_list(99)->bonds.empty());
  EXPECT_EQ(points.find_list(100)->bonds.size(), 2u);
}

TEST_F(bonds_test, three_exempt_signers_are_enough)
{
  // as without bonds: nobody has to look at the chain
  EXPECT_FALSE(points.may_follow(make_checkpoint(100)));
  auto outcome = add(make_checkpoint(100), {0, 1, 2});
  EXPECT_EQ(outcome.what, verdict::complete);
  EXPECT_EQ(points.get_last(), 100u);
  EXPECT_TRUE(points.may_follow(make_checkpoint(100)));
  EXPECT_FALSE(points.may_follow(make_checkpoint(100, 2)));
  EXPECT_FALSE(points.may_follow(make_checkpoint(105)));

  // the others may be there, too
  EXPECT_EQ(add(make_checkpoint(105), {0, 1, 2, 3, 4}).what, verdict::complete);
  EXPECT_EQ(add(make_checkpoint(110), {3}).what, verdict::kept);
  EXPECT_EQ(add(make_checkpoint(110), {0}).what, verdict::kept);
  EXPECT_EQ(add(make_checkpoint(110), {1}).what, verdict::claimed);
  outcome = add(make_checkpoint(110), {2});
  EXPECT_EQ(outcome.what, verdict::complete);
  EXPECT_EQ(outcome.relay, make_record(make_checkpoint(110), {0, 1, 2, 3}).to_blob());
  EXPECT_TRUE(get_claims().empty());

  // without bonds, the word of the node's own signer is enough
  signed_checkpoints other;
  ASSERT_TRUE(other.init(TESTNET, {make_list()}));
  EXPECT_TRUE(other.may_follow(make_checkpoint(100)));
}

TEST_F(bonds_test, two_must_be_exempt)
{
  // one stolen key and two signers from outside are three, but they decide nothing, whether these hold their coins or not
  const signer_list list = make_list_with_bonds(), without_bonds = make_list();
  for (int set = 0; set < 32; ++set)
  {
    checkpoint_record record{make_checkpoint(100), {}};
    int all = 0, exempt = 0;
    for (uint8_t i = 0; i < 5; ++i)
    {
      if ((set & 1 << i) == 0)
        continue;
      record.signatures[i] = sign(record.body, i);
      ++all;
      exempt += i < 3;
    }
    const bool enough = all >= 3 && exempt >= 2;
    EXPECT_EQ(list.count_exempt(record.signatures), exempt) << set;
    EXPECT_EQ(list.is_enough(record.signatures), enough) << set;
    EXPECT_EQ(without_bonds.is_enough(record.signatures), all >= 3) << set;

    // at once, and one after the other
    if (set == 0)
      continue;
    signed_checkpoints fresh, slow;
    ASSERT_TRUE(fresh.init(TESTNET, {list}) && slow.init(TESTNET, {list}));
    const verdict expected = exempt >= 3 ? verdict::complete : enough ? verdict::claimed : verdict::kept;
    const auto at_once = fresh.add(record.to_blob(), tip, now);
    EXPECT_EQ(at_once.what, expected) << set;
    EXPECT_EQ(at_once.relay, record.to_blob()) << set;
    verdict last = verdict::ignored;
    for (const auto &signature : record.signatures)
      last = slow.add(checkpoint_record{record.body, {signature}}.to_blob(), tip, now).what;
    // with the third exempt one it has been complete before the others came
    EXPECT_EQ(last, exempt >= 3 && all > 3 ? verdict::kept : expected) << set;
    EXPECT_EQ(slow.get_claims().empty(), expected != verdict::claimed) << set; // four are two sets of signers, and so two claims
    EXPECT_EQ(slow.get_last(), exempt >= 3 ? 100u : 0u) << set;
    EXPECT_EQ(signers_of(slow.find(record.body)), signers_of(record)) << set;
  }
}

TEST_F(bonds_test, three_that_are_not_enough_get_no_privilege)
{
  // Complete checkpoints count whatever their signers have signed before, and wherever this node is. These three do not.
  tip = 200;
  EXPECT_EQ(add(make_checkpoint(205), {0, 3, 4}).reason, "it is above this node's top block");
  EXPECT_EQ(add(make_checkpoint(205), {0, 1, 3}).what, verdict::claimed);
  EXPECT_EQ(add(make_checkpoint(110), {0, 3, 4}).what, verdict::kept);
  EXPECT_EQ(add(make_checkpoint(105), {0, 3, 4}).reason, "its signer has signed a higher one");
  EXPECT_EQ(add(make_checkpoint(105), {0, 1, 4}).what, verdict::claimed);
  // six new ones within a minute, as for a single signature
  for (uint64_t height = 111; height < 116; ++height)
    EXPECT_EQ(add(make_checkpoint(height), {0, 3, 4}).what, verdict::kept) << height;
  EXPECT_EQ(add(make_checkpoint(116), {0, 3, 4}).reason, "its signer signs too many");
  // with one more they have it
  EXPECT_EQ(add(make_checkpoint(115), {2}).what, verdict::claimed);
  EXPECT_EQ(get_claims(), (claims{{205, {0, 1, 3}}, {115, {0, 2, 3, 4}}, {105, {0, 1, 4}}}));
}

TEST_F(bonds_test, one_stolen_key_and_two_silent_signers)
{
  // Both signers from outside keep quiet, and somebody signs for the top block with the key of signer 0. The three exempt ones
  // go on: his own signature is worth something again as soon as the two others are here.
  tip = 109;
  EXPECT_EQ(add(make_checkpoint(109, 9), {0}).what, verdict::kept);
  EXPECT_EQ(add(make_checkpoint(100), {0}).what, verdict::ignored);
  EXPECT_EQ(add(make_checkpoint(100), {1}).what, verdict::kept);
  EXPECT_EQ(add(make_checkpoint(100), {0}).what, verdict::ignored);
  EXPECT_EQ(add(make_checkpoint(100), {2}).what, verdict::kept);
  const auto outcome = add(make_checkpoint(100), {0});
  EXPECT_EQ(outcome.what, verdict::complete);
  EXPECT_EQ(outcome.relay, make_record(make_checkpoint(100), {0, 1, 2}).to_blob());
  // with a signer from outside, it is a claim as ever, and it takes two exempt ones
  tip = 114;
  EXPECT_EQ(add(make_checkpoint(114, 9), {0}).what, verdict::kept);
  EXPECT_EQ(add(make_checkpoint(105), {3}).what, verdict::kept);
  EXPECT_EQ(add(make_checkpoint(105), {4}).what, verdict::kept);
  EXPECT_EQ(add(make_checkpoint(105), {0}).what, verdict::ignored);
  EXPECT_EQ(add(make_checkpoint(105), {1}).what, verdict::kept);
  EXPECT_EQ(add(make_checkpoint(105), {0}).what, verdict::claimed);
  EXPECT_EQ(get_claims(), (claims{{105, {0, 1, 3, 4}}}));
}

TEST_F(bonds_test, more_signatures_for_the_last_complete_one)
{
  // Whoever asks a node that he does not trust can only go by the exempt signers. So the node does not stop at three.
  const std::string path = (boost::filesystem::temp_directory_path() / boost::filesystem::unique_path()).string();
  EXPECT_TRUE(points.load(path).empty());
  const signed_checkpoint checkpoint = make_checkpoint(100);
  EXPECT_EQ(add(make_checkpoint(95), {0, 1, 2}).what, verdict::complete);
  EXPECT_EQ(add(checkpoint, {0, 1, 3}).what, verdict::claimed);
  points.accept(points.get_claims()[0]);

  // one for another block is no signature for this one
  EXPECT_EQ(add(make_checkpoint(100, 2), {4}).what, verdict::ignored);
  EXPECT_EQ(signers_of(points.find(checkpoint)), (std::vector<int>{0, 1, 3}));
  auto outcome = add(checkpoint, {4});
  EXPECT_EQ(outcome.what, verdict::kept);
  EXPECT_EQ(outcome.relay, make_record(checkpoint, {0, 1, 3, 4}).to_blob());
  EXPECT_FALSE(outcome.complete);
  // a wrong one changes nothing, not even with a good one beside it
  checkpoint_record record = make_record(checkpoint, {1, 2});
  record.signatures[2][5] ^= 1;
  EXPECT_EQ(add(record).what, verdict::wrong_signature);
  record = make_record(checkpoint, {2});
  record.signatures[5] = record.signatures[2];
  EXPECT_EQ(add(record).reason, "there is no signer 5");
  EXPECT_EQ(signers_of(points.find(checkpoint)), (std::vector<int>{0, 1, 3, 4}));
  outcome = add(checkpoint, {0, 1, 2});
  EXPECT_EQ(outcome.what, verdict::kept);
  EXPECT_EQ(outcome.relay, make_record(checkpoint, {0, 1, 2, 3, 4}).to_blob());
  std::string last;
  EXPECT_EQ(points.get_last(&last), 100u);
  EXPECT_EQ(last, outcome.relay);

  // then there is nothing new any more, whatever bytes a signer sends
  EXPECT_EQ(add(checkpoint, {0, 1, 2, 3, 4}).what, verdict::ignored);
  record = make_record(checkpoint, {});
  record.signatures[2] = sign_again(checkpoint, 2, 1);
  EXPECT_EQ(add(record).what, verdict::ignored);
  // for the one before, and for another block at this height, it is too late
  EXPECT_EQ(add(make_checkpoint(95), {3}).what, verdict::ignored);
  EXPECT_EQ(add(make_checkpoint(100, 2), {3}).what, verdict::ignored);
  EXPECT_EQ(add(make_checkpoint(100, 2), {0, 1, 2}).what, verdict::ignored);

  // the file gets them, too
  points.settle(checkpoint, boost::none);
  signed_checkpoints next;
  ASSERT_TRUE(next.init(TESTNET, {make_list_with_bonds()}));
  EXPECT_EQ(next.load(path), std::vector<signed_checkpoint>{checkpoint});
  EXPECT_EQ(signers_of(next.find(checkpoint)), (std::vector<int>{0, 1, 2, 3, 4}));

  // one that this node has refused does not come back
  EXPECT_EQ(add(make_checkpoint(105), {0, 1, 2}).what, verdict::complete);
  points.refuse(make_checkpoint(105));
  EXPECT_EQ(add(make_checkpoint(105), {3}).what, verdict::ignored);
  EXPECT_EQ(points.get_last(), 100u);

  // six records within a minute go on, and the rest stays here
  now += std::chrono::minutes(1);
  for (uint64_t height = 200; height < 204; ++height)
  {
    EXPECT_EQ(add(make_checkpoint(height), {0, 1, 2}).what, verdict::complete);
    for (const uint8_t signer : {3, 4})
    {
      outcome = add(make_checkpoint(height), {signer});
      EXPECT_EQ(outcome.what, verdict::kept);
      EXPECT_EQ(outcome.relay.empty(), height == 203) << height;
    }
    EXPECT_EQ(signers_of(points.find(make_checkpoint(height))).size(), 5u);
  }

  // whoever is out is not asked for more, and without bonds three are enough for everybody
  points.set_out(1, {3});
  EXPECT_EQ(add(make_checkpoint(210), {0, 1, 2}).what, verdict::complete);
  EXPECT_EQ(add(make_checkpoint(210), {3}).what, verdict::ignored);
  EXPECT_EQ(add(make_checkpoint(210), {3, 4}).what, verdict::kept);
  EXPECT_EQ(signers_of(points.find(make_checkpoint(210))), (std::vector<int>{0, 1, 2, 4}));
  signed_checkpoints other;
  ASSERT_TRUE(other.init(TESTNET, {make_list()}));
  EXPECT_EQ(other.add(make_record(checkpoint, {0, 1, 3}).to_blob(), tip, now).what, verdict::complete);
  EXPECT_EQ(other.add(make_record(checkpoint, {4}).to_blob(), tip, now).what, verdict::ignored);
  boost::filesystem::remove(path);
}

TEST_F(bonds_test, a_claim_waits_for_its_block)
{
  const signed_checkpoint checkpoint = make_checkpoint(100);
  EXPECT_EQ(add(checkpoint, {0}).what, verdict::kept);
  EXPECT_EQ(add(checkpoint, {3}).what, verdict::kept);
  EXPECT_TRUE(get_claims().empty());
  auto outcome = add(checkpoint, {1});
  EXPECT_EQ(outcome.what, verdict::claimed);
  ASSERT_TRUE(outcome.complete);
  EXPECT_TRUE(*outcome.complete == checkpoint);
  EXPECT_EQ(outcome.relay, make_record(checkpoint, {0, 1, 3}).to_blob());
  EXPECT_EQ(get_claims(), (claims{{100, {0, 1, 3}}}));

  // it is no checkpoint yet, and the other nodes do not hear of it in the handshake
  std::string record = "nothing";
  EXPECT_EQ(points.get_last(&record), 0u);
  EXPECT_FALSE(points.may_follow(checkpoint));
  EXPECT_EQ(signers_of(points.find(checkpoint)), (std::vector<int>{0, 1, 3}));

  // the same one again is nothing new, in one piece or in parts
  for (const auto &again : {make_record(checkpoint, {0, 1, 3}), make_record(checkpoint, {3}), make_record(checkpoint, {0, 1})})
  {
    outcome = add(again);
    EXPECT_EQ(outcome.what, verdict::ignored);
    EXPECT_TRUE(outcome.relay.empty());
    EXPECT_FALSE(outcome.complete);
  }

  // the signatures count
  points.accept(points.get_claims()[0]);
  EXPECT_TRUE(get_claims().empty());
  EXPECT_TRUE(points.may_follow(checkpoint));
  EXPECT_EQ(points.get_last(&record), 100u);
  EXPECT_EQ(record, make_record(checkpoint, {0, 1, 3}).to_blob());
  EXPECT_EQ(add(checkpoint, {1, 3}).what, verdict::ignored);
  EXPECT_EQ(add(make_checkpoint(95), {0, 1, 2}).what, verdict::ignored);
}

TEST_F(bonds_test, a_claim_at_once)
{
  // a new node, which has no blocks yet, gets it with the first handshake
  tip = 0;
  EXPECT_EQ(add(make_checkpoint(1000000), {0, 2, 3, 4}).what, verdict::claimed);
  EXPECT_EQ(get_claims(), (claims{{1000000, {0, 2, 3, 4}}}));
  // a wrong signature in it is a wrong one
  checkpoint_record record = make_record(make_checkpoint(1000005), {0, 1, 4});
  record.signatures[4][5] ^= 1;
  EXPECT_EQ(add(record).what, verdict::wrong_signature);
  EXPECT_EQ(get_claims(), (claims{{1000000, {0, 2, 3, 4}}}));
}

TEST_F(bonds_test, too_few_signatures_count)
{
  const signed_checkpoint checkpoint = make_checkpoint(100);
  EXPECT_EQ(add(checkpoint, {0, 1, 3}).what, verdict::claimed);
  points.dismiss(points.get_claims()[0]);
  EXPECT_TRUE(get_claims().empty());
  EXPECT_FALSE(points.may_follow(checkpoint));
  EXPECT_EQ(points.get_last(), 0u);
  EXPECT_EQ(signers_of(points.find(checkpoint)), (std::vector<int>{0, 1, 3}));
  // the same signatures do not bring it back
  EXPECT_EQ(add(checkpoint, {0, 1, 3}).what, verdict::ignored);
  EXPECT_EQ(add(checkpoint, {3}).what, verdict::ignored);
  checkpoint_record record = make_record(checkpoint, {0, 1});
  record.signatures[3] = sign_again(checkpoint, 3, 1);
  EXPECT_EQ(add(record).what, verdict::ignored);
  EXPECT_TRUE(get_claims().empty());

  // another one does
  auto outcome = add(checkpoint, {4});
  EXPECT_EQ(outcome.what, verdict::claimed);
  EXPECT_EQ(outcome.relay, make_record(checkpoint, {0, 1, 3, 4}).to_blob());
  EXPECT_EQ(get_claims(), (claims{{100, {0, 1, 3, 4}}}));
  points.dismiss(points.get_claims()[0]);
  // and with the third exempt one there is nothing to judge any more
  outcome = add(checkpoint, {2});
  EXPECT_EQ(outcome.what, verdict::complete);
  EXPECT_EQ(outcome.relay, make_record(checkpoint, {0, 1, 2, 3, 4}).to_blob());

  // what others say about it, when it is over, changes nothing
  points.accept(make_record(make_checkpoint(95), {0, 1, 3}));
  points.dismiss(make_record(checkpoint, {0, 1, 3}));
  EXPECT_EQ(points.get_last(), 100u);
  EXPECT_TRUE(points.may_follow(checkpoint));
}

TEST_F(bonds_test, a_place_for_each_set_of_signers)
{
  // Signer 3 has lost his bond, and somebody has the keys of signers 0 and 1. They can sign for blocks that never come.
  tip = 1000;
  EXPECT_EQ(add(make_checkpoint(1000000000, 9), {0, 1, 3}).what, verdict::claimed);
  // that costs the others nothing: neither a claim of others, nor a complete checkpoint
  EXPECT_EQ(add(make_checkpoint(100), {1, 2, 3}).what, verdict::claimed);
  EXPECT_EQ(add(make_checkpoint(105), {1, 2, 4}).what, verdict::claimed);
  EXPECT_EQ(get_claims(), (claims{{1000000000, {0, 1, 3}}, {105, {1, 2, 4}}, {100, {1, 2, 3}}}));
  // the same signers have signed a higher one
  EXPECT_EQ(add(make_checkpoint(999999999, 9), {0, 1, 3}).what, verdict::ignored);
  EXPECT_EQ(add(make_checkpoint(95), {1, 2, 3}).what, verdict::ignored);
  // the next one takes the place of the one before
  EXPECT_EQ(add(make_checkpoint(110), {1, 2, 3}).what, verdict::claimed);
  EXPECT_EQ(get_claims(), (claims{{1000000000, {0, 1, 3}}, {110, {1, 2, 3}}, {105, {1, 2, 4}}}));
  EXPECT_EQ(add(make_checkpoint(115), {0, 1, 2}).what, verdict::complete);
  EXPECT_EQ(points.get_last(), 115u);
  EXPECT_EQ(get_claims(), (claims{{1000000000, {0, 1, 3}}}));

  // they cannot take away the signatures for a block that somebody else signs, too
  EXPECT_EQ(add(make_checkpoint(120), {1}).what, verdict::kept);
  EXPECT_EQ(add(make_checkpoint(120, 2), {0, 1, 3}).what, verdict::ignored);
  EXPECT_EQ(add(make_checkpoint(120), {2}).what, verdict::kept);
  EXPECT_EQ(add(make_checkpoint(120), {0}).what, verdict::complete);
}

TEST_F(bonds_test, accepted_in_any_order)
{
  EXPECT_EQ(add(make_checkpoint(100), {0, 1, 3}).what, verdict::claimed);
  EXPECT_EQ(add(make_checkpoint(105), {0, 1, 4}).what, verdict::claimed);
  EXPECT_EQ(add(make_checkpoint(110), {0, 2, 4}).what, verdict::claimed);
  const std::vector<checkpoint_record> all = points.get_claims();
  ASSERT_EQ(all.size(), 3u);
  // the one at 105 settles the one at 100, and leaves the one at 110
  points.accept(all[1]);
  EXPECT_EQ(points.get_last(), 105u);
  EXPECT_EQ(get_claims(), (claims{{110, {0, 2, 4}}}));
  points.accept(all[2]);
  points.accept(all[0]);
  EXPECT_EQ(points.get_last(), 110u);
  EXPECT_TRUE(get_claims().empty());
}

TEST_F(bonds_test, accepted_claim_keeps_signatures_after_replacement)
{
  const signed_checkpoint first = make_checkpoint(100), next = make_checkpoint(105);
  EXPECT_EQ(add(first, {0, 1, 3}).what, verdict::claimed);
  const std::vector<checkpoint_record> before = points.get_claims();
  ASSERT_EQ(before.size(), 1u);
  // Before accept() runs, the same signers send a higher claim that replaces the slot in m_claims
  EXPECT_EQ(add(next, {0, 1, 3}).what, verdict::claimed);
  points.accept(before[0]);
  EXPECT_EQ(points.get_last(), 100u);
  EXPECT_EQ(signers_of(points.find(first)), (std::vector<int>{0, 1, 3}));
  std::string record;
  EXPECT_EQ(points.get_last(&record), 100u);
  EXPECT_EQ(record, make_record(first, {0, 1, 3}).to_blob());
  EXPECT_EQ(get_claims(), (claims{{105, {0, 1, 3}}}));
}

TEST_F(bonds_test, three_claims_of_the_same_signers_are_passed_on_per_minute)
{
  // Two stolen keys and a spent bond must not use up what the others need: neither those who sign claims, too, nor three
  // exempt signers.
  for (uint64_t height = 200; height < 230; ++height)
  {
    const auto outcome = add(make_checkpoint(height), {0, 1, 3});
    EXPECT_EQ(outcome.what, verdict::claimed);
    EXPECT_EQ(outcome.relay.empty(), height >= 203) << height;
  }
  for (uint64_t height = 100; height < 105; ++height)
    EXPECT_EQ(add(make_checkpoint(height), {1, 2, 3}).relay.empty(), height >= 103) << height;
  EXPECT_FALSE(add(make_checkpoint(105), {1, 2, 4}).relay.empty());
  for (uint64_t height = 106; height < 116; ++height)
    EXPECT_EQ(add(make_checkpoint(height), {0, 1, 2}).relay.empty(), height >= 112) << height;
  EXPECT_EQ(points.get_last(), 115u);
  // the limit stays when the claims are gone
  points.settle(make_checkpoint(300), boost::none);
  EXPECT_TRUE(add(make_checkpoint(301), {0, 1, 3}).relay.empty());
  now += std::chrono::minutes(1);
  EXPECT_FALSE(add(make_checkpoint(302), {0, 1, 3}).relay.empty());
}

TEST_F(bonds_test, stolen_keys_do_not_part_honest_nodes)
{
  // Four stolen keys, two of them with a bond, sign new blocks all the time, each one alone and three or four together. A node
  // cannot be made to pass on more than that. It stays below the number of records that a peer may send within a minute, with
  // room for those of the honest signers and for complete ones. With a fifth key it would not.
  std::vector<signed_checkpoints::clock::time_point> relayed;
  size_t most = 0;
  uint64_t height = 100;
  for (int second = 0; second < 130; ++second)
  {
    now += std::chrono::seconds(1);
    for (const uint8_t set : {1, 2, 4, 8, 7, 11, 13, 14, 15})
    {
      checkpoint_record record{make_checkpoint(height++, crypto::rand<uint8_t>()), {}};
      for (uint8_t i = 0; i < 4; ++i)
        if (set & (1 << i))
          record.signatures[i + (i > 1)] = sign(record.body, i + (i > 1)); // signers 0, 1, 3 and 4
      if (!add(record).relay.empty())
        relayed.push_back(now);
    }
    signed_checkpoints::allow(relayed, now, 0); // forgets what is older than a minute
    most = std::max(most, relayed.size());
  }
  // three of the five sets of signers hold two exempt ones, and the two others count as single signatures
  EXPECT_LE(most, 4 * signed_checkpoints::MOST_PER_SIGNER + 3 * signed_checkpoints::MOST_CLAIMS_RELAYED);
  EXPECT_GE(most, 3 * signed_checkpoints::MOST_CLAIMS_RELAYED + signed_checkpoints::MOST_PER_SIGNER);
  EXPECT_LE(most, 33u);
  EXPECT_EQ(signed_checkpoints::MOST_PER_PEER, 60u);
}

TEST_F(bonds_test, whoever_is_out_does_not_count_any_more)
{
  points.set_out(1, {3});
  EXPECT_EQ(add(make_checkpoint(100), {3}).what, verdict::ignored);
  EXPECT_TRUE(points.find(make_checkpoint(100)).signatures.empty());
  // his signature is not even read
  checkpoint_record record = make_record(make_checkpoint(100), {0, 1, 3});
  record.signatures[3][0] ^= 1;
  auto outcome = add(record);
  EXPECT_EQ(outcome.what, verdict::kept);
  EXPECT_EQ(outcome.relay, make_record(make_checkpoint(100), {0, 1}).to_blob());
  outcome = add(make_checkpoint(100), {3, 4});
  EXPECT_EQ(outcome.what, verdict::claimed);
  EXPECT_EQ(outcome.relay, make_record(make_checkpoint(100), {0, 1, 4}).to_blob());
  outcome = add(make_checkpoint(105), {0, 1, 2, 3});
  EXPECT_EQ(outcome.what, verdict::complete);
  EXPECT_EQ(outcome.relay, make_record(make_checkpoint(105), {0, 1, 2}).to_blob());

  // he is out of this list only
  points.set_out(2, {3});
  EXPECT_EQ(add(make_checkpoint(110), {0, 1, 3}).what, verdict::claimed);
  points.set_out(1, {});
  EXPECT_EQ(add(make_checkpoint(115), {0, 1, 3}).what, verdict::claimed);
}

TEST_F(bonds_test, claims_that_are_over)
{
  const signed_checkpoint a = make_checkpoint(100), b = make_checkpoint(105), c = make_checkpoint(110);
  EXPECT_EQ(add(a, {0, 1, 3}).what, verdict::claimed);
  EXPECT_EQ(add(b, {0, 1, 4}).what, verdict::claimed);
  EXPECT_EQ(add(c, {1, 2, 4}).what, verdict::claimed);
  // what is final settles all up to its height
  points.settle(boost::none, boost::none);
  EXPECT_EQ(get_claims().size(), 3u);
  points.settle(a, boost::none);
  EXPECT_EQ(get_claims(), (claims{{110, {1, 2, 4}}, {105, {0, 1, 4}}}));
  // one that this node does not follow is not judged again, but the next one is
  points.refuse(c);
  EXPECT_EQ(get_claims(), (claims{{105, {0, 1, 4}}}));
  EXPECT_EQ(add(c, {1, 2, 4}).what, verdict::ignored);
  EXPECT_EQ(add(make_checkpoint(115), {1, 2, 4}).what, verdict::claimed);
  EXPECT_EQ(points.get_last(), 0u);
}

TEST_F(bonds_test, the_file_holds_no_claims)
{
  const std::string path = (boost::filesystem::temp_directory_path() / boost::filesystem::unique_path()).string();
  EXPECT_TRUE(points.load(path).empty());
  EXPECT_EQ(add(make_checkpoint(100), {0, 1, 3}).what, verdict::claimed);
  points.settle(boost::none, boost::none);
  signed_checkpoints next;
  ASSERT_TRUE(next.init(TESTNET, {make_list_with_bonds()}));
  EXPECT_TRUE(next.load(path).empty());

  // once accepted, it is a complete checkpoint like any other: the next start does not judge it again
  points.accept(points.get_claims()[0]);
  points.settle(make_checkpoint(100), boost::none);
  signed_checkpoints last;
  ASSERT_TRUE(last.init(TESTNET, {make_list_with_bonds()}));
  EXPECT_EQ(last.load(path), std::vector<signed_checkpoint>{make_checkpoint(100)});
  EXPECT_TRUE(last.may_follow(make_checkpoint(100)));
  EXPECT_EQ(last.get_last(), 100u);

  // three with a single exempt signer among them are none, wherever they come from
  ASSERT_TRUE(epee::file_io_utils::save_string_to_file(path, make_record(make_checkpoint(105), {0, 3, 4}).to_blob()));
  signed_checkpoints careful;
  ASSERT_TRUE(careful.init(TESTNET, {make_list_with_bonds()}));
  EXPECT_TRUE(careful.load(path).empty());
  EXPECT_EQ(careful.get_last(), 0u);
  boost::filesystem::remove(path);
}

TEST_F(bonds_test, a_claim_for_two_blocks_at_one_height)
{
  // As with complete ones, what the signers have signed before does not matter. Both claims are of the same signers, so the
  // first one keeps the place until a higher one comes.
  EXPECT_EQ(add(make_checkpoint(100, 2), {0}).what, verdict::kept);
  EXPECT_EQ(add(make_checkpoint(100), {0, 1, 3}).what, verdict::claimed);
  EXPECT_EQ(add(make_checkpoint(100, 3), {0, 1, 3}).what, verdict::ignored);
  EXPECT_EQ(add(make_checkpoint(100, 3), {0, 1, 4}).what, verdict::claimed);
  EXPECT_EQ(points.get_claims().size(), 2u);
}

TEST(signed_checkpoints, possible_lists)
{
  signed_checkpoints points;
  EXPECT_TRUE(points.init(TESTNET, {}));
  EXPECT_TRUE(points.init(TESTNET, {make_list(1, 0), make_list(2, 1, 5), make_list(4, 100)}));
  EXPECT_FALSE(points.init(TESTNET, {make_list(1, 0), make_list(1, 100)}));
  EXPECT_FALSE(points.init(TESTNET, {make_list(2, 0), make_list(1, 100)}));
  EXPECT_FALSE(points.init(TESTNET, {make_list(1, 100), make_list(2, 100)}));
  EXPECT_FALSE(points.init(TESTNET, {make_list(1, 100), make_list(2, 99)}));
  signer_list list = make_list();
  list.threshold = 0;
  EXPECT_FALSE(points.init(TESTNET, {list}));
  list.threshold = 6;
  EXPECT_FALSE(points.init(TESTNET, {list}));
  list.threshold = 5;
  EXPECT_TRUE(points.init(TESTNET, {list}));
  list.keys[4] = list.keys[1];
  EXPECT_FALSE(points.init(TESTNET, {list}));
  // not a point of the curve, and one of small order
  list.keys[4] = make_keys(4).first;
  list.keys[4][0] ^= 1;
  EXPECT_FALSE(points.init(TESTNET, {list}));
  list.keys[4].fill(0);
  EXPECT_FALSE(points.init(TESTNET, {list}));
  list.keys[4] = make_keys(4).first;
  EXPECT_TRUE(points.init(TESTNET, {list}));

  // the ones that are compiled in
  for (const network_type nettype : {MAINNET, STAGENET, FAKECHAIN})
    EXPECT_TRUE(signed_checkpoints::get_lists(nettype).empty());
  const std::vector<signer_list> lists = signed_checkpoints::get_lists(TESTNET);
  ASSERT_EQ(lists.size(), 1u);
  EXPECT_EQ(lists[0].number, 1);
  EXPECT_EQ(lists[0].threshold, 3); // of five, as the contract has it
  EXPECT_EQ(lists[0].keys.size(), 5u);
  ASSERT_TRUE(points.init(TESTNET, lists));
  EXPECT_EQ(points.get_app_id(0), 782320480);
  EXPECT_EQ(points.get_app_id(1000000), 782320480);
}

TEST(signed_checkpoints, lists_in_force)
{
  const auto now = signed_checkpoints::clock::now();
  signed_checkpoints points;
  EXPECT_EQ(points.add(make_record(make_checkpoint(100), {0, 1, 2}).to_blob(), 1000, now).what, verdict::ignored);
  ASSERT_TRUE(points.init(TESTNET, {}));
  EXPECT_EQ(points.add(make_record(make_checkpoint(100), {0, 1, 2}).to_blob(), 1000, now).what, verdict::ignored);

  // signers 0 to 4 up to height 199, signers 5 to 9 from height 200 on
  ASSERT_TRUE(points.init(TESTNET, {make_list(1, 50), make_list(2, 200, 5)}));
  signed_checkpoint other_network = make_checkpoint(100);
  other_network.network = MAINNET;
  const std::vector<std::pair<signed_checkpoint, bool>> cases{{make_checkpoint(49), false}, {make_checkpoint(50), true}, {make_checkpoint(199), true},
    {make_checkpoint(200), false}, {make_checkpoint(199, 1, 2), false}, {make_checkpoint(200, 1, 2), true}, {make_checkpoint(1000000, 1, 2), true},
    {make_checkpoint(100, 1, 3), false}, {make_checkpoint(100, 1, 0), false}, {other_network, false}};
  for (const auto &c : cases)
  {
    EXPECT_EQ(points.is_in_force(c.first), c.second) << c.first.height << " " << (int)c.first.list;
    signed_checkpoints fresh;
    ASSERT_TRUE(fresh.init(TESTNET, {make_list(1, 50), make_list(2, 200, 5)}));
    // even wrong signatures are no reason to block a peer who has another release, with other lists
    EXPECT_EQ(fresh.add(make_record(c.first, {0, 1, 2}, c.first.list == 2 ? 5 : 0).to_blob(), 1000000, now).what, c.second ? verdict::complete : verdict::ignored);
  }
  EXPECT_EQ(points.get_app_id(49), 0);
  EXPECT_EQ(points.get_app_id(50), 1001);
  EXPECT_EQ(points.get_app_id(199), 1001);
  EXPECT_EQ(points.get_app_id(200), 1002);

  // the old keys are worth nothing in the new list, and its signer 0 is somebody else
  EXPECT_EQ(points.add(make_record(make_checkpoint(200, 1, 2), {0, 1, 2}).to_blob(), 1000, now).what, verdict::wrong_signature);
  EXPECT_EQ(points.add(make_record(make_checkpoint(195), {0}).to_blob(), 1000, now).what, verdict::kept);
  const auto outcome = points.add(make_record(make_checkpoint(200, 1, 2), {0}, 5).to_blob(), 1000, now);
  EXPECT_EQ(outcome.what, verdict::kept);
  EXPECT_EQ(signers_of(read(outcome.relay)), std::vector<int>({0}));
  EXPECT_EQ(signers_of(points.find(make_checkpoint(195))), std::vector<int>({0}));
}

TEST_F(signed_checkpoints_test, one_signature_after_another)
{
  const signed_checkpoint checkpoint = make_checkpoint(100);
  auto outcome = add(checkpoint, {3});
  EXPECT_EQ(outcome.what, verdict::kept);
  EXPECT_FALSE(outcome.complete);
  EXPECT_EQ(outcome.relay, make_record(checkpoint, {3}).to_blob());
  EXPECT_EQ(points.get_last(), 0);

  // the same one again goes no further
  outcome = add(checkpoint, {3});
  EXPECT_EQ(outcome.what, verdict::ignored);
  EXPECT_TRUE(outcome.relay.empty());

  // a second one travels together with the first
  outcome = add(checkpoint, {0});
  EXPECT_EQ(outcome.what, verdict::kept);
  EXPECT_EQ(outcome.relay, make_record(checkpoint, {0, 3}).to_blob());
  EXPECT_EQ(signers_of(points.find(checkpoint)), std::vector<int>({0, 3}));
  EXPECT_TRUE(points.find(make_checkpoint(100, 2)).signatures.empty());

  // the third one makes it complete
  outcome = add(checkpoint, {0, 4});
  EXPECT_EQ(outcome.what, verdict::complete);
  ASSERT_TRUE(outcome.complete);
  EXPECT_TRUE(*outcome.complete == checkpoint);
  EXPECT_EQ(outcome.relay, make_record(checkpoint, {0, 3, 4}).to_blob());
  std::string record;
  EXPECT_EQ(points.get_last(&record), 100);
  EXPECT_EQ(record, outcome.relay);
  EXPECT_EQ(signers_of(points.find(checkpoint)), std::vector<int>({0, 3, 4}));

  // nothing at this height or below counts any more, not even another complete one
  EXPECT_EQ(add(checkpoint, {1}).what, verdict::ignored);
  EXPECT_EQ(add(checkpoint, {0, 1, 2, 3, 4}).what, verdict::ignored);
  EXPECT_EQ(add(make_checkpoint(100, 2), {0, 1, 2}).what, verdict::ignored);
  EXPECT_EQ(add(make_checkpoint(95), {0, 1, 2}).what, verdict::ignored);
  EXPECT_EQ(add(make_checkpoint(105), {1}).what, verdict::kept);
  EXPECT_EQ(points.get_last(), 100);
}

TEST_F(signed_checkpoints_test, complete_at_once)
{
  // a new node, which has no blocks yet, gets a complete checkpoint with the first handshake
  tip = 0;
  const auto outcome = add(make_checkpoint(1000000), {1, 2, 3, 4});
  EXPECT_EQ(outcome.what, verdict::complete);
  EXPECT_EQ(outcome.relay, make_record(make_checkpoint(1000000), {1, 2, 3, 4}).to_blob());
  EXPECT_EQ(points.get_last(), 1000000);
}

TEST_F(signed_checkpoints_test, complete_with_what_is_known)
{
  // the record has two signatures only, but this node already has another two
  EXPECT_EQ(add(make_checkpoint(100), {0, 1}).what, verdict::kept);
  EXPECT_EQ(add(make_checkpoint(100), {2, 3}).relay, make_record(make_checkpoint(100), {0, 1, 2, 3}).to_blob());
  EXPECT_EQ(points.get_last(), 100);

  // and what it knows goes into a record that was complete before
  EXPECT_EQ(add(make_checkpoint(105), {4}).what, verdict::kept);
  EXPECT_EQ(add(make_checkpoint(105), {0, 1, 2}).relay, make_record(make_checkpoint(105), {0, 1, 2, 4}).to_blob());
}

TEST_F(signed_checkpoints_test, which_signatures_are_ignored)
{
  // above the tip
  tip = 99;
  EXPECT_EQ(add(make_checkpoint(100), {0}).what, verdict::ignored);
  tip = 100;
  EXPECT_EQ(add(make_checkpoint(100), {0}).what, verdict::kept);

  // below the last height of the same signer; the other one still counts
  tip = 200;
  EXPECT_EQ(add(make_checkpoint(105), {0}).what, verdict::kept);
  EXPECT_EQ(add(make_checkpoint(100, 2), {0}).what, verdict::ignored);
  const auto outcome = add(make_checkpoint(100), {0, 1});
  EXPECT_EQ(outcome.what, verdict::kept);
  EXPECT_EQ(signers_of(read(outcome.relay)), std::vector<int>({1}));

  // ignored ones are not even checked
  checkpoint_record record = make_record(make_checkpoint(104), {0});
  record.signatures[0][0] ^= 1;
  EXPECT_EQ(add(record).what, verdict::ignored);
}

TEST_F(signed_checkpoints_test, six_new_ones_per_signer_and_minute)
{
  for (uint64_t height = 100; height < 106; ++height)
  {
    EXPECT_EQ(add(make_checkpoint(height), {0}).what, verdict::kept) << height;
    now += std::chrono::seconds(5);
  }
  EXPECT_EQ(add(make_checkpoint(106), {0}).what, verdict::ignored);
  EXPECT_EQ(add(make_checkpoint(106), {1}).what, verdict::kept);

  // the first one was 30 seconds ago; it takes until it is a minute old
  now += std::chrono::seconds(29);
  EXPECT_EQ(add(make_checkpoint(106), {0}).what, verdict::ignored);
  now += std::chrono::seconds(1);
  EXPECT_EQ(add(make_checkpoint(106), {0}).what, verdict::kept);
  EXPECT_EQ(add(make_checkpoint(107), {0}).what, verdict::ignored);

  // complete ones count for nobody
  EXPECT_EQ(add(make_checkpoint(107), {0, 1, 2}).what, verdict::complete);
}

TEST_F(signed_checkpoints_test, a_thief_does_not_silence_his_victims)
{
  // Signer 4 is away. Somebody has the keys of signers 0 and 1, and with these he signs for the top block, for another block at
  // the same height, or for more blocks than a signer may.
  for (const int trick : {0, 1, 2})
  {
    signed_checkpoints fresh;
    ASSERT_TRUE(fresh.init(TESTNET, {make_list()}));
    const auto take = [&](const signed_checkpoint &checkpoint, std::initializer_list<uint8_t> signers) {
      return fresh.add(make_record(checkpoint, signers).to_blob(), 109, now);
    };
    const signed_checkpoint checkpoint = make_checkpoint(100);
    for (const uint8_t victim : {0, 1})
    {
      if (trick == 2)
        for (uint64_t height = 90; height < 96; ++height)
          EXPECT_EQ(take(make_checkpoint(height, 9), {victim}).what, verdict::kept);
      else
        EXPECT_EQ(take(make_checkpoint(trick ? 100 : 109, 9), {victim}).what, verdict::kept);
    }
    const char *why = trick == 0 ? "its signer has signed a higher one" : trick == 1 ? "its signer has signed two blocks for this height" : "its signer signs too many";

    // their own signatures are not taken in, until one of them is the third for this block
    for (const uint8_t signer : {2, 3})
    {
      for (const uint8_t victim : {0, 1})
      {
        const auto outcome = take(checkpoint, {victim});
        EXPECT_EQ(outcome.what, verdict::ignored) << trick;
        EXPECT_EQ(outcome.reason, why) << trick;
      }
      EXPECT_EQ(take(checkpoint, {signer}).what, verdict::kept) << trick;
    }
    // a wrong one is a wrong one, and nobody can take the place of a signer who does not exist
    checkpoint_record record = make_record(checkpoint, {0});
    record.signatures[0][5] ^= 1;
    EXPECT_EQ(fresh.add(record.to_blob(), 109, now).what, verdict::wrong_signature) << trick;
    record.signatures = {{5, sign(checkpoint, 0)}};
    EXPECT_EQ(fresh.add(record.to_blob(), 109, now).what, verdict::wrong_signature) << trick;
    EXPECT_EQ(fresh.get_last(), 0u);

    const auto outcome = take(checkpoint, {1});
    EXPECT_EQ(outcome.what, verdict::complete) << trick;
    EXPECT_EQ(outcome.relay, make_record(checkpoint, {1, 2, 3}).to_blob()) << trick;
    EXPECT_EQ(fresh.get_last(), 100u) << trick;
  }
}

TEST_F(signed_checkpoints_test, wrong_signatures)
{
  const signed_checkpoint checkpoint = make_checkpoint(100);
  // one byte of the signature, in both halves
  for (const size_t at : {0, 31, 32, 62})
  {
    checkpoint_record record = make_record(checkpoint, {0, 1});
    record.signatures[1][at] ^= 1;
    EXPECT_EQ(add(record).what, verdict::wrong_signature);
    record.signatures = make_record(checkpoint, {0, 1, 2, 3}).signatures;
    record.signatures[2][at] ^= 1;
    EXPECT_EQ(add(record).what, verdict::wrong_signature);
  }
  // S + L is the same number to a careless reader, so everybody could make a second signature out of one
  checkpoint_record record = make_record(checkpoint, {0});
  static const uint8_t order[32] = {0xed, 0xd3, 0xf5, 0x5c, 0x1a, 0x63, 0x12, 0x58, 0xd6, 0x9c, 0xf7, 0xa2, 0xde, 0xf9, 0xde, 0x14,
    0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0x10};
  for (unsigned i = 0, carry = 0; i < 32; ++i)
  {
    carry += record.signatures[0][32 + i] + order[i];
    record.signatures[0][32 + i] = carry;
    carry >>= 8;
  }
  EXPECT_EQ(add(record).what, verdict::wrong_signature);

  // somebody else's signature, one for another block, and a signer who does not exist
  record.signatures = {{0, sign(checkpoint, 1)}};
  EXPECT_EQ(add(record).what, verdict::wrong_signature);
  record.signatures = {{0, sign(make_checkpoint(100, 2), 0)}};
  EXPECT_EQ(add(record).what, verdict::wrong_signature);
  record.signatures = {{5, sign(checkpoint, 5)}};
  EXPECT_EQ(add(record).what, verdict::wrong_signature);
  record.signatures = make_record(checkpoint, {0, 1, 2, 5}).signatures;
  EXPECT_EQ(add(record).what, verdict::wrong_signature);

  // one that libsodium will take some day, but does not take in its releases of today
  record.signatures = {{0, sign_again(checkpoint, 0, 1, true)}};
  EXPECT_EQ(add(record).what, verdict::wrong_signature);

  // none of these records has left anything behind
  EXPECT_TRUE(points.find(checkpoint).signatures.empty());
  EXPECT_EQ(points.get_last(), 0);

  // a known signature with one byte changed is a wrong one, too
  EXPECT_EQ(add(checkpoint, {0, 1}).what, verdict::kept);
  record.signatures = make_record(checkpoint, {0}).signatures;
  record.signatures[0][5] ^= 1;
  EXPECT_EQ(add(record).what, verdict::wrong_signature);
  record.signatures[2] = sign(checkpoint, 2);
  record.signatures[3] = sign(checkpoint, 3);
  EXPECT_EQ(add(record).what, verdict::wrong_signature);
  EXPECT_EQ(add(checkpoint, {2}).relay, make_record(checkpoint, {0, 1, 2}).to_blob());
}

TEST_F(signed_checkpoints_test, many_valid_signatures_of_one_signer)
{
  const signed_checkpoint checkpoint = make_checkpoint(100);
  EXPECT_EQ(add(checkpoint, {0}).what, verdict::kept);
  for (uint8_t nonce = 1; nonce < 20; ++nonce)
  {
    checkpoint_record record{checkpoint, {{0, sign_again(checkpoint, 0, nonce)}}};
    EXPECT_NE(record.signatures[0], sign(checkpoint, 0));
    const auto outcome = add(record);
    EXPECT_EQ(outcome.what, verdict::ignored);
    EXPECT_TRUE(outcome.relay.empty());
  }
  EXPECT_EQ(points.find(checkpoint).signatures[0], sign(checkpoint, 0));

  // but they are valid, and to somebody who does not have the first one, they are as good
  signed_checkpoints other;
  ASSERT_TRUE(other.init(TESTNET, {make_list()}));
  const checkpoint_record record{checkpoint, {{0, sign_again(checkpoint, 0, 1)}}};
  EXPECT_EQ(other.add(record.to_blob(), tip, now).what, verdict::kept);

  // a complete record may hold another one than ours
  checkpoint_record complete = make_record(checkpoint, {1, 2});
  complete.signatures[0] = record.signatures.at(0);
  EXPECT_EQ(add(complete).what, verdict::complete);
}

TEST_F(signed_checkpoints_test, two_blocks_for_one_height)
{
  const signed_checkpoint first = make_checkpoint(100, 1), second = make_checkpoint(100, 2), third = make_checkpoint(100, 3);
  EXPECT_EQ(add(first, {0}).what, verdict::kept);
  EXPECT_EQ(add(second, {0}).what, verdict::ignored);
  EXPECT_EQ(add(third, {0}).what, verdict::ignored);
  EXPECT_EQ(signers_of(points.find(first)), std::vector<int>({0}));
  EXPECT_TRUE(points.find(second).signatures.empty());

  // after the alarm, more of them are not even checked
  checkpoint_record record = make_record(third, {0});
  record.signatures[0][0] ^= 1;
  EXPECT_EQ(add(record).what, verdict::ignored);

  // the honest signers go on: with one of them, nothing is complete yet
  EXPECT_EQ(add(second, {0, 1}).relay, make_record(second, {1}).to_blob());
  EXPECT_EQ(add(second, {2}).relay, make_record(second, {1, 2}).to_blob());
  EXPECT_EQ(points.get_last(), 0);

  // the same body with another block before it is another checkpoint, too
  signed_checkpoint fourth = second;
  fourth.prev_hash = make_hash(9);
  EXPECT_EQ(add(fourth, {1}).what, verdict::ignored);
  EXPECT_EQ(signers_of(points.find(second)), std::vector<int>({1, 2}));
}

TEST_F(signed_checkpoints_test, complete_over_other_blocks)
{
  // Whatever its signers have signed before, a complete checkpoint counts and goes on to the other nodes. Otherwise, one
  // stolen key could keep a node from the checkpoint that all others have.
  const signed_checkpoint good = make_checkpoint(100, 1), bad = make_checkpoint(100, 2);
  EXPECT_EQ(add(bad, {0}).what, verdict::kept);
  auto outcome = add(good, {0, 1, 2});
  EXPECT_EQ(outcome.what, verdict::complete);
  EXPECT_EQ(outcome.relay, make_record(good, {0, 1, 2}).to_blob());
  EXPECT_EQ(points.get_last(), 100);

  // also if the alarm was raised already, or if the signer has signed a higher one, or too many
  EXPECT_EQ(add(make_checkpoint(105, 2), {0}).what, verdict::kept);
  EXPECT_EQ(add(make_checkpoint(105, 3), {0}).what, verdict::ignored);
  EXPECT_EQ(add(make_checkpoint(105), {0, 1, 2}).what, verdict::complete);
  EXPECT_EQ(add(make_checkpoint(120, 2), {0}).what, verdict::kept);
  EXPECT_EQ(add(make_checkpoint(110), {0, 1, 2}).what, verdict::complete);
  for (uint64_t height = 121; height < 130; ++height)
    add(make_checkpoint(height, 2), {1});
  EXPECT_EQ(add(make_checkpoint(115), {0, 1, 2}).what, verdict::complete);
  EXPECT_EQ(points.get_last(), 115);
}

TEST_F(signed_checkpoints_test, six_complete_ones_are_passed_on_per_minute)
{
  // With three stolen keys, somebody can sign as many as he wants. Honest nodes take in all of them, but do not cut
  // each other off for sending them.
  for (uint64_t height = 100; height < 160; ++height)
  {
    const auto outcome = add(make_checkpoint(height), {0, 1, 2});
    EXPECT_EQ(outcome.what, verdict::complete);
    EXPECT_EQ(outcome.relay.empty(), height >= 106) << height;
    EXPECT_EQ(points.get_last(), height);
  }
  now += std::chrono::minutes(1);
  EXPECT_FALSE(add(make_checkpoint(200), {0, 1, 2}).relay.empty());
}

TEST_F(signed_checkpoints_test, own_signer)
{
  // What the own signer sends again is passed on again, because a peer may have been cut off the first time. But a program
  // that does so all the time must not make its node one of those that send too much.
  const std::string record = make_record(make_checkpoint(100), {2}).to_blob();
  EXPECT_EQ(points.add(record, tip, now, true).what, verdict::kept);
  EXPECT_EQ(add(make_checkpoint(100), {4}).what, verdict::kept);
  EXPECT_EQ(points.add(record, tip, now, false).what, verdict::ignored);
  const auto outcome = points.add(record, tip, now, true);
  EXPECT_EQ(outcome.what, verdict::kept);
  EXPECT_EQ(outcome.relay, make_record(make_checkpoint(100), {2, 4}).to_blob());
  EXPECT_EQ(points.add(record, tip, now + std::chrono::seconds(59), true).what, verdict::ignored);
  EXPECT_EQ(points.add(record, tip, now + std::chrono::seconds(60), true).what, verdict::kept);

  // the rules hold for him, too
  EXPECT_EQ(points.add(make_record(make_checkpoint(100, 2), {2}).to_blob(), tip, now, true).what, verdict::ignored);
  EXPECT_EQ(points.add(make_record(make_checkpoint(95), {2}).to_blob(), tip, now, true).what, verdict::ignored);
  EXPECT_EQ(points.add(make_record(make_checkpoint(100), {2}, 1).to_blob(), tip, now, true).what, verdict::wrong_signature);
}

TEST_F(signed_checkpoints_test, all_signatures_of_a_record)
{
  const auto fault = [this](const checkpoint_record &record) {
    std::string reason = "?";
    const bool valid = points.has_valid_signatures(record, reason);
    EXPECT_EQ(valid, reason.empty());
    return reason;
  };
  EXPECT_EQ(fault(make_record(make_checkpoint(100), {})), "");
  EXPECT_EQ(fault(make_record(make_checkpoint(100), {2})), "");
  checkpoint_record record = make_record(make_checkpoint(100), {0, 1, 2, 3, 4});
  EXPECT_EQ(fault(record), "");
  record.signatures[3][40] ^= 1;
  EXPECT_EQ(fault(record), "the signature of signer 3 is wrong");
  record.signatures.erase(3);
  EXPECT_EQ(fault(record), "");
  record.signatures[5] = sign(record.body, 5);
  EXPECT_EQ(fault(record), "there is no signer 5");
  EXPECT_EQ(fault(make_record(make_checkpoint(100, 1, 2), {0, 1, 2})), "its signer list is not in force at its height");

  // it only looks, and keeps nothing
  EXPECT_TRUE(points.find(make_checkpoint(100)).signatures.empty());
  EXPECT_EQ(points.get_last(), 0u);
}

TEST_F(signed_checkpoints_test, final_pending_and_refused)
{
  const signed_checkpoint a = make_checkpoint(100), b = make_checkpoint(105), c = make_checkpoint(110);
  EXPECT_EQ(add(a, {0, 1, 2}).what, verdict::complete);
  points.settle(a, boost::none);
  EXPECT_EQ(points.get_last(), 100);

  // while a newer one is pending, the final one stays
  EXPECT_EQ(add(b, {0, 1, 2}).what, verdict::complete);
  points.settle(a, b);
  EXPECT_EQ(points.get_last(), 105);
  EXPECT_EQ(points.find(a).signatures.size(), 3);

  // one that nobody has judged yet stays as well
  EXPECT_EQ(add(c, {0, 1, 2}).what, verdict::complete);
  points.settle(a, b);
  EXPECT_EQ(points.get_last(), 110);
  EXPECT_EQ(points.find(b).signatures.size(), 3);

  // a refused one is no longer the last, and does not come back; a higher one still counts
  points.refuse(c);
  EXPECT_EQ(points.get_last(), 105);
  EXPECT_EQ(add(c, {0, 1, 2}).what, verdict::ignored);
  EXPECT_EQ(add(make_checkpoint(110, 2), {0, 1, 2}).what, verdict::ignored);
  EXPECT_EQ(points.get_last(), 105);

  // the pending one becomes final, and the one before is not needed any more. The signers' own signatures are not lost
  // with it, because nothing below the last complete one counts.
  points.settle(b, boost::none);
  EXPECT_TRUE(points.find(a).signatures.empty());
  EXPECT_EQ(points.find(b).signatures.size(), 3);
  EXPECT_EQ(add(make_checkpoint(115), {0, 1, 2}).what, verdict::complete);

  // the own signer's decision is ahead of the signatures: the last complete one below it stays for the other nodes
  points.settle(make_checkpoint(120), boost::none);
  EXPECT_EQ(points.get_last(), 115);
  EXPECT_TRUE(points.find(b).signatures.empty());
}

TEST_F(signed_checkpoints_test, file)
{
  const boost::filesystem::path folder = boost::filesystem::temp_directory_path() / boost::filesystem::unique_path();
  ASSERT_TRUE(boost::filesystem::create_directory(folder));
  const std::string path = (folder / "checkpoints.bin").string();
  const signed_checkpoint a = make_checkpoint(100), b = make_checkpoint(105);
  const auto heights_after_restart = [&path](std::vector<signer_list> lists, network_type nettype = TESTNET) {
    signed_checkpoints other;
    EXPECT_TRUE(other.init(nettype, std::move(lists)));
    std::vector<uint64_t> heights;
    for (const signed_checkpoint &checkpoint : other.load(path))
      heights.push_back(checkpoint.height);
    EXPECT_EQ(other.get_last(), heights.empty() ? 0 : heights.back());
    return heights;
  };
  const std::vector<uint64_t> none, both{100, 105};

  // no file yet
  EXPECT_TRUE(points.load(path).empty());
  EXPECT_EQ(heights_after_restart({make_list()}), none);
  add(a, {0, 1, 2});
  points.settle(a, boost::none);
  add(b, {1, 2, 3, 4});
  points.settle(a, b);
  EXPECT_FALSE(boost::filesystem::exists(path + ".new"));
  EXPECT_EQ(heights_after_restart({make_list()}), both);

  // the list may have ended in the meantime, above the first one or below both
  EXPECT_EQ(heights_after_restart({make_list(), make_list(2, 103, 5)}), std::vector<uint64_t>({100}));
  EXPECT_EQ(heights_after_restart({make_list(), make_list(2, 100, 5)}), none);
  EXPECT_EQ(heights_after_restart({make_list(2, 0)}), none);
  EXPECT_EQ(heights_after_restart({make_list()}, STAGENET), none);
  EXPECT_EQ(heights_after_restart({}), none);
  // other keys, or a higher threshold
  EXPECT_EQ(heights_after_restart({make_list(1, 0, 5)}), none);
  signer_list strict = make_list();
  strict.threshold = 4;
  EXPECT_EQ(heights_after_restart({strict}), std::vector<uint64_t>({105}));

  // what comes after a restart must be newer than what was stored
  signed_checkpoints other;
  ASSERT_TRUE(other.init(TESTNET, {make_list()}));
  EXPECT_EQ(other.load(path).size(), 2);
  EXPECT_EQ(other.add(make_record(b, {0, 1, 2}).to_blob(), tip, now).what, verdict::ignored);
  EXPECT_EQ(other.add(make_record(make_checkpoint(110), {0, 1, 2}).to_blob(), tip, now).what, verdict::complete);

  // a damaged file: what is whole in it still counts, the rest does not
  std::string blob;
  ASSERT_TRUE(epee::file_io_utils::load_file_to_string(path, blob));
  EXPECT_EQ(blob, make_record(a, {0, 1, 2}).to_blob() + make_record(b, {1, 2, 3, 4}).to_blob());
  for (const size_t size : {0, 1, 90, 91, 285, 286, 287, 376, 377, 600})
  {
    ASSERT_TRUE(epee::file_io_utils::save_string_to_file(path, blob.substr(0, size)));
    EXPECT_EQ(heights_after_restart({make_list()}), size < 286u ? none : std::vector<uint64_t>({100})) << size;
  }
  std::string changed = blob;
  changed[95] ^= 1;
  ASSERT_TRUE(epee::file_io_utils::save_string_to_file(path, changed));
  EXPECT_EQ(heights_after_restart({make_list()}), std::vector<uint64_t>({105}));
  boost::filesystem::remove_all(folder);
}

TEST(signed_checkpoints, limit)
{
  const auto start = signed_checkpoints::clock::now();
  std::vector<signed_checkpoints::clock::time_point> events;
  for (int i = 0; i < 60; ++i)
  {
    EXPECT_TRUE(signed_checkpoints::allow(events, start + std::chrono::milliseconds(i * 100), 60));
    events.push_back(start + std::chrono::milliseconds(i * 100));
  }
  EXPECT_FALSE(signed_checkpoints::allow(events, start + std::chrono::seconds(6), 60));
  EXPECT_FALSE(signed_checkpoints::allow(events, start + std::chrono::milliseconds(59999), 60));
  EXPECT_TRUE(signed_checkpoints::allow(events, start + std::chrono::seconds(60), 60));
  EXPECT_EQ(events.size(), 59);
  EXPECT_TRUE(signed_checkpoints::allow(events, start + std::chrono::hours(1), 60));
  EXPECT_TRUE(events.empty());
}
