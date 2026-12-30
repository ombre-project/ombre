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

#include <algorithm>
#include <map>
#include <set>
#include <boost/filesystem.hpp>

#include "checkpoint_signer/algorand.h"
#include "checkpoint_signer/api.h"
#include "checkpoint_signer/signer.h"
#include "file_io_utils.h"
#include "string_tools.h"

using namespace checkpoint_signer;
using cryptonote::checkpoint_record;
using cryptonote::checkpoint_state;
using cryptonote::signed_checkpoint;
using cryptonote::signer_list;

namespace
{
  // Everybody knows these keys: the seed of the signer with this number is one byte, 32 times.
  signer_key_pair make_key(size_t number)
  {
    signer_key_pair key;
    std::string seed;
    for (int i = 0; i < 32; ++i)
      seed += "0" + std::to_string(number + 1);
    EXPECT_TRUE(signer_key_pair::from_seed(seed, key));
    return key;
  }

  crypto::hash make_hash(uint8_t byte)
  {
    crypto::hash hash;
    memset(hash.data, byte, sizeof(hash.data));
    return hash;
  }

  signer_list make_list(uint8_t number = 1, uint64_t first_height = 0, uint64_t app_id = 5966)
  {
    signer_list list{number, first_height, app_id, 3, {}};
    for (size_t i = 0; i < 5; ++i)
      list.keys.push_back(make_key(i).get_public());
    return list;
  }

  //! signers 3 and 4 are from outside
  signer_list make_list_with_bonds(uint64_t app_id = 9386)
  {
    signer_list list = make_list(1, 0, app_id);
    list.bond = COIN;
    list.bonds[3] = list.bonds[4] = {"address", "proof"};
    return list;
  }

  //! what the tests with Algorand's SDK for Python have used, too: the hash is 00 01 02 ... 1f
  transaction_params make_params(uint64_t last_round = 45000000, uint64_t min_fee = 1000, const std::string &genesis_id = "mainnet-v1.0")
  {
    transaction_params params{genesis_id, {}, last_round, 0, min_fee};
    for (int i = 0; i < 32; ++i)
      params.genesis_hash.data[i] = i;
    return params;
  }

  std::string to_hex(const std::string &blob)
  {
    return epee::string_tools::buff_to_hex_nodelimer(blob);
  }

  std::string replace(std::string text, const std::string &from, const std::string &to)
  {
    const size_t at = text.find(from);
    EXPECT_NE(at, std::string::npos) << from;
    return text.replace(at, from.size(), to);
  }

  // Answers of algod 5.1. The contract started with block 33... Signers 3, 4, 0 and 1 have voted for block aa... at height 5, and
  // the last one of these votes has decided. Since then signer 1 has voted for bb... at height 10, and signer 3 for cc...
  // Signers 3 and 4 have a bond.
  const std::string CONTRACT = R"({"id":9386,"params":{"approval-program":"CjEZFEQxGEEA/DEbgQQSRDYaAIAEY1rt5hJENhoBFYEgEkQ2GgIVgQgSRDYaAxWBIBJEgAZsYXRlc3RkNQA0AFcIIDYaARJ)"
    R"(ENhoCFzQAgQBbDUQ2GgI2GgNQNQGBADUCgQA1A4EwNQSBADUFNAQWVwcBSWRJVwAgMQASQQAUSVchKDQBE0RXACE0AVBKZ4EBNQNJVyEoNAESQQARNAKBAQg1AklXIAEXNAUINQV)"
    R"(ISDQEgQEISTUEgTUMQP+vNANENAKBAwxAADs0BYECDEAAM4AGbGF0ZXN0NAE0AFcAKFBngTA1BDQEFlcHAUlkVwAhgSivUGc0BIEBCEk1BIE1DED/4oEBQzEbgQUSRDYaAIAE85F)"
    R"(BjBJENhoBFYEIEkQ2GgIVgSASRDYaAxWBoAESRDYaBBWBARJEgAZsYXRlc3Q2GgE2GgJQgSivUGeBMDUENAQWVwcBNhoDNASBMAmBIAuBIFg2GgQ0BIEwCVMWVwcBUIEor1BnNAS)"
    R"(BAQhJNQSBNQxA/8uBAUM=","clear-state-program":"CoEBQw==","creator":"RKDV77Y6WOCFCV32ZVNP5ZAFIVSWRXL4RHQJBBR2AVL3Y6XUT4LXWRUCCA","global-s)"
    R"(tate":[{"key":"MA==","value":{"bytes":"iojj3XQJ8ZX9UtstPLpdcspnCb8dlBIb83SIAbQPb1wBAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA==","type":1,"uint":0}},)"
    R"({"key":"MQ==","value":{"bytes":"gTl3Dqh9F19Wo1Rmw0x+zMuNipG07jeiXfYPW4/Js5QBAAAAAAAAAAq7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7uw==","type":1,"uint":0}},)"
    R"({"key":"Mg==","value":{"bytes":"7UkoxijRwsbq6QM4kFmVYSlZJzpcY/k2NsFGFKyHN9EBAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA==","type":1,"uint":0}},)"
    R"({"key":"Mw==","value":{"bytes":"ypOsFwUYcHHWe4PH/w7+gQjo7EUwV113JoeTM9vavnwAAAAAAAAAAArMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzA==","type":1,"uint":0}},)"
    R"({"key":"NA==","value":{"bytes":"bnoc3Smwt4/ROvTFWY/v9O8qlxZuPKby5Pv8zYBQW/EAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA==","type":1,"uint":0}},)"
    R"({"key":"bGF0ZXN0","value":{"bytes":"AAAAAAAAAAWqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqgAAAAAAAAAAMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMz)"
    R"(MzMzMzM=","type":1,"uint":0}}],"global-state-schema":{"num-byte-slice":6,"num-uint":0},"local-state-schema":{"num-byte-slice":0,"num-uin)"
    R"(t":0}}})";
  // The same with version 1, where three votes were enough. Its ID here is that of testnet's contract.
  const std::string FIRST = R"({"id":782320480,"params":{"approval-program":"CjEZFEQxG4EEEkQxGEEA0TYaAIAEY1rt5hJENhoBFYEgEkQ2GgIVgQgSRDYaAxWB)"
    R"(IBJEgAZsYXRlc3RkNQA0AFcIIDYaARJENhoCFzQAgQBbDUQ2GgI2GgNQNQGBADUCgQA1A4EwNQQ0BBZXBwFJZElXACAxABJBAAxXACA0AVBKZ4EBNQNXICg0ARI0)"
    R"(Agg1Akg0BIEBCEk1BIE1DED/yDQDRDQCgQMMQAAzgAZsYXRlc3Q0ATQAVwAoUGeBMDUENAQWVwcBSWRXACCBKK9QZzQEgQEISTUEgTUMQP/igQFDNhoAgAS9pWTz)"
    R"(EkQ2GgEVgQgSRDYaAhWBIBJENhoDFYGgARJEgAZsYXRlc3Q2GgE2GgJQgSivUGeBMDUENAQWVwcBNhoDNASBMAmBIAuBIFiBKK9QZzQEgQEISTUEgTUMQP/ZgQFD)"
    R"(","clear-state-program":"CoEBQw==","creator":"RKDV77Y6WOCFCV32ZVNP5ZAFIVSWRXL4RHQJBBR2AVL3Y6XUT4LXWRUCCA","global-state":[)"
    R"({"key":"MA==","value":{"bytes":"iojj3XQJ8ZX9UtstPLpdcspnCb8dlBIb83SIAbQPb1wAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA","type":1,"uint":0}},)"
    R"({"key":"MQ==","value":{"bytes":"gTl3Dqh9F19Wo1Rmw0x+zMuNipG07jeiXfYPW4/Js5QAAAAAAAAACru7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7u7","type":1,"uint":0}},)"
    R"({"key":"Mg==","value":{"bytes":"7UkoxijRwsbq6QM4kFmVYSlZJzpcY/k2NsFGFKyHN9EAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA","type":1,"uint":0}},)"
    R"({"key":"Mw==","value":{"bytes":"ypOsFwUYcHHWe4PH/w7+gQjo7EUwV113JoeTM9vavnwAAAAAAAAACszMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzM","type":1,"uint":0}},)"
    R"({"key":"NA==","value":{"bytes":"bnoc3Smwt4/ROvTFWY/v9O8qlxZuPKby5Pv8zYBQW/EAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA","type":1,"uint":0}},)"
    R"({"key":"bGF0ZXN0","value":{"bytes":"AAAAAAAAAAWqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqgAAAAAAAAAAMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzM=","type":1,"uint":0}}],)"
    R"("global-state-schema":{"num-byte-slice":6,"num-uint":0},"local-state-schema":{"num-byte-slice":0,"num-uint":0}}})";
  const std::string PARAMS = R"({"consensus-version":"https://github.com/algorandfoundation/specs/tree/73c43b4a9699390884c51e2a9598d49e28373d10","fee":0,)"
    R"("genesis-hash":"BMOVqpCpMWI89Hm6Ts5t3U1Ut4rDMm2o8ME/dKysLvA=","genesis-id":"dev-v1","last-round":4962,"min-fee":1000})";
  const std::string ACCOUNT = R"({"address":"RKDV77Y6WOCFCV32ZVNP5ZAFIVSWRXL4RHQJBBR2AVL3Y6XUT4LXWRUCCA","amount":1998001,"amount-without-pending-rewards":1998000,)"
    R"("apps-total-schema":{"num-byte-slice":12,"num-uint":0},"min-balance":900000,"pending-rewards":1,"round":4962,"status":"Offline"})";

  //! a file that is gone after the test
  struct temporary_file
  {
    const std::string path = (boost::filesystem::temp_directory_path() / boost::filesystem::unique_path()).string();
    ~temporary_file() { boost::filesystem::remove(path); boost::filesystem::remove(path + ".new"); }
  };
}

TEST(checkpoint_signer, keys_and_addresses)
{
  const signer_key_pair key = make_key(0);
  EXPECT_EQ(epee::string_tools::pod_to_hex(key.get_public()), "8a88e3dd7409f195fd52db2d3cba5d72ca6709bf1d94121bf3748801b40f6f5c");
  EXPECT_EQ(get_address(key.get_public()), "RKEOHXLUBHYZL7KS3MWTZOS5OLFGOCN7DWKBEG7TOSEADNAPN5OOTUNSLE");
  EXPECT_EQ(get_address(make_key(5).get_public()), "RKDV77Y6WOCFCV32ZVNP5ZAFIVSWRXL4RHQJBBR2AVL3Y6XUT4LXWRUCCA");

  const signer_key_pair fresh = signer_key_pair::generate();
  signer_key_pair again;
  ASSERT_TRUE(signer_key_pair::from_seed(fresh.get_seed(), again));
  EXPECT_EQ(again.get_public(), fresh.get_public());
  EXPECT_NE(fresh.get_public(), signer_key_pair::generate().get_public());
  for (const char *text : {"", "0101", "zz01010101010101010101010101010101010101010101010101010101010101", "010101010101010101010101010101010101010101010101010101010101010101"})
    EXPECT_FALSE(signer_key_pair::from_seed(std::string(text), again)) << text;
}

TEST(checkpoint_signer, versions_of_the_contract)
{
  EXPECT_EQ(get_contract_version(FIRST_CONTRACT), 1u);
  EXPECT_EQ(get_contract_version(FIRST_CONTRACT + 1), 2u);
  EXPECT_EQ(get_contract_version(1), 2u);
  EXPECT_EQ(get_contract_program(1).size(), 327u);
  EXPECT_EQ(get_contract_program(2).size(), 392u);
  EXPECT_EQ(to_hex(get_clear_program()), "0a810143"); // version 10; pushint 1; return
  // testnet's first list has the first contract, and no other list may have one of version 1
  for (const cryptonote::network_type nettype : {cryptonote::MAINNET, cryptonote::TESTNET, cryptonote::STAGENET})
    for (const signer_list &list : cryptonote::signed_checkpoints::get_lists(nettype))
      EXPECT_EQ(get_contract_version(list.app_id), nettype == cryptonote::TESTNET && list.number == 1 ? 1u : 2u);
}

// The expected bytes and IDs in these two tests come from Algorand's SDK for Python, version 2.12.0
TEST(checkpoint_signer, votes_are_transactions_of_algorand)
{
  const signer_key_pair key = make_key(0);
  const transaction vote = make_vote(key, make_params(), 1234567890, make_hash(0x11), {1205, make_hash(0x22)});
  EXPECT_EQ(vote.id, "GWHS5X3H4NCMXRIHRY3WBWVMPGKXY2NPH4IDGLHXDC3ALTBDUDLQ");
  EXPECT_EQ(to_hex(vote.blob),
      "82a3736967c44041423f9747e6c30af840983732f0218da91dfbbc6d538cdaf62ebde81972e8849793338c7238b2e3ef00afd28ace60731321c9cff4bd3b728568e5eeeef0c00f"
      "a374786e89a46170616194c404635aede6c4201111111111111111111111111111111111111111111111111111111111111111c40800000000000004b5c420222222222222222222"
      "2222222222222222222222222222222222222222222222a461706964ce499602d2a3666565cd03e8a26676ce02aea536a367656eac6d61696e6e65742d76312e30a26768c4200001"
      "02030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1fa26c76ce02aea54fa3736e64c4208a88e3dd7409f195fd52db2d3cba5d72ca6709bf1d94121bf3748801"
      "b40f6f5ca474797065a46170706c");

  // the numbers where MessagePack changes from one length to the next
  const struct { uint64_t app_id, last_round, fee, height; const char *genesis_id, *id; } cases[] = {
    {127ull, 11ull, 1000, 5ull, "mainnet-v1.0", "JABMTQTVGSPJGXRQNHMS37ZCDRD3VVFG5ME6C3AWEUJZAR7ZEDNQ"},
    {128ull, 10ull, 1000, 5ull, "mainnet-v1.0", "ZVUVBAK5LUJ5TCGTR4K7NRP4D2WZFTO4M33UBJT22AKEGMONWU7Q"},
    {255ull, 138ull, 127, 5ull, "mainnet-v1.0", "RHNP6GDMOFY4CVZLHBNK6TWPB7ZDQKNCKSEJ7ADHMUNEY6V4E4GA"},
    {256ull, 265ull, 128, 5ull, "mainnet-v1.0", "5BFJEVEHMUQR6BDVWPD2CQ7G26W46RGYVIX6XATKLBRYZT3RHFMQ"},
    {65535ull, 65520ull, 255, 5ull, "mainnet-v1.0", "JY4HQC2TGRR7SQTPF7FHBPQ6EB2LGO5GSAYC54C7F3ITQMDVFVQA"},
    {65536ull, 65521ull, 256, 5ull, "mainnet-v1.0", "HEFCZ3Q2W2YLFL6G6IE52OHW4CPPXTE5OBYUK7NBBANA3AGFFUMQ"},
    {4294967295ull, 4294967280ull, 1000, 5ull, "mainnet-v1.0", "XH35X56BB2ZX2C2AGMPB3GIMMVIINDIE4LUFXQ6NTVNHYCAV65SA"},
    {4294967296ull, 4294967281ull, 10000, 18446744073709551615ull, "mainnet-v1.0", "OGOZO6L7H5QJ2BJFQVBUM3BBHPVQ5XP6H6JK7VSSZQQSURKRSFTA"},
    {9223372036854775808ull, 5000000000ull, 1000, 5ull, "xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx", "DKFZGDPNJULPCMAYF65CFYFSFORL2Q7653Q453EZGUKQXLTLON4A"},
    {1ull, 5000000000ull, 1000, 5ull, "xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx", "D774EK22S7I65JGKEH7PDNKWFVCAL5V7H2FW4SWZQ54OEUXCKK6A"},
  };
  for (const auto &c : cases)
    EXPECT_EQ(make_vote(key, make_params(c.last_round, c.fee, c.genesis_id), c.app_id, make_hash(0x11), {c.height, make_hash(0x22)}).id, c.id) << c.app_id;
}

TEST(checkpoint_signer, the_contract_is_a_transaction_of_algorand)
{
  const transaction creation = make_contract(make_key(0), make_params(100), {0, make_hash(0x33)}, make_list());
  EXPECT_EQ(creation.id, "LGNV2ATCNXFPDTCEWIUHOUVT4DMUJJP6VOJKKGESDJHK2436IG6Q");
  EXPECT_EQ(creation.blob.size(), 836u);
  // it depends on who is exempt, and on nothing else in the list
  const transaction with_bonds = make_contract(make_key(0), make_params(100), {0, make_hash(0x33)}, make_list_with_bonds());
  EXPECT_EQ(with_bonds.id, "5MPJ6LSGSHWCS64VQOW3DFGGOBCYWJPDOVM6MBQE34XHE34BD2XQ");
  signer_list list = make_list(7, 100, 0);
  EXPECT_EQ(make_contract(make_key(0), make_params(100), {0, make_hash(0x33)}, list).id, creation.id);
  list.keys.pop_back();
  EXPECT_THROW(make_contract(make_key(0), make_params(), {0, make_hash(0x33)}, list), std::runtime_error);
}

TEST(checkpoint_signer, fees)
{
  const auto fee_of = [](uint64_t fee_per_byte, uint64_t min_fee) {
    transaction_params params = make_params(45000000, min_fee);
    params.fee_per_byte = fee_per_byte;
    // the same transaction with a fee that is written down
    for (const uint64_t fee : {uint64_t(1000), uint64_t(3500), MOST_FEE})
      if (make_vote(make_key(0), params, 1, make_hash(1), {5, make_hash(2)}).id == make_vote(make_key(0), make_params(45000000, fee), 1, make_hash(1), {5, make_hash(2)}).id)
        return fee;
    return uint64_t(0);
  };
  EXPECT_EQ(fee_of(0, 1000), 1000u);
  EXPECT_EQ(fee_of(1, 1000), 1000u);
  EXPECT_EQ(fee_of(10, 1000), 3500u);           // the network is busy: 350 bytes at most
  EXPECT_EQ(fee_of(1000, 1000), MOST_FEE);      // nobody gets more out of a signer, whatever he says
  EXPECT_EQ(fee_of(std::numeric_limits<uint64_t>::max(), 1000), MOST_FEE);
  EXPECT_EQ(fee_of(0, std::numeric_limits<uint64_t>::max()), MOST_FEE);
}

TEST(checkpoint_signer, reads_the_contract)
{
  contract_state state;
  std::string error;
  for (const bool first : {true, false})
  {
    state = {};
    ASSERT_TRUE(read_contract(first ? FIRST : CONTRACT, first ? make_list(1, 0, FIRST_CONTRACT) : make_list_with_bonds(), state, error)) << error;
    EXPECT_TRUE(state.has_decision());
    EXPECT_TRUE(state.latest == (block_ref{5, make_hash(0xaa)}));
    EXPECT_TRUE(state.before == (block_ref{0, make_hash(0x33)}));
    ASSERT_EQ(state.votes.size(), 5u);
    EXPECT_TRUE(state.votes[1] == (block_ref{10, make_hash(0xbb)}));
    EXPECT_TRUE(state.votes[3] == (block_ref{10, make_hash(0xcc)}));
    for (const size_t i : {0, 2, 4})
      EXPECT_EQ(state.votes[i].height, 0u);
  }

  // a contract without a decision: the one before is zero
  const std::string start = replace(CONTRACT, "AAAAAAAAAAWqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqgAAAAAAAAAAMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzM=",
      "AAAAAAAAAAWqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqgAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=");
  ASSERT_TRUE(read_contract(start, make_list_with_bonds(), state, error)) << error;
  EXPECT_FALSE(state.has_decision());

  // everything that an operator may get wrong, or do on purpose
  const signer_list list = make_list_with_bonds(), without_bonds = make_list(1, 0, 9386), first = make_list(1, 0, FIRST_CONTRACT);
  signer_list other_signer = list, other_threshold = list, four = list, one_bond = list;
  std::swap(other_signer.keys[2], other_signer.keys[3]);
  other_threshold.threshold = 2;
  four.keys.pop_back();
  one_bond.bonds.erase(4);
  std::string deep = R"({"id":9386,"params":)";
  for (int i = 0; i < 400000; ++i)
    deep += '[';
  const struct { std::string json; signer_list list; const char *error; } cases[] = {
    {CONTRACT, make_list_with_bonds(9387), "not contract"},
    {replace(CONTRACT, "9386", "\"9386\""), list, "not contract"},
    {replace(CONTRACT, "9386", "-1"), list, "not contract"},
    {replace(CONTRACT, "CjEZ", "CjEa"), list, "another program"},
    {replace(CONTRACT, "CoEBQw==", "CoEAQw=="), list, "another program"},
    {replace(CONTRACT, "approval-program", "approval"), list, "another program"},
    {CONTRACT, other_signer, "another signer 2"},
    {CONTRACT, other_threshold, "three of five"},
    {CONTRACT, four, "three of five"},
    {replace(CONTRACT, "MA==", "MB=="), list, "damaged"},
    {replace(CONTRACT, "\"bGF0ZXN0\"", "\"bGF0ZXN1\""), list, "damaged"},
    {replace(CONTRACT, "MzMzMzM=", "MzMz"), list, "damaged"},
    {replace(CONTRACT, "\"global-state\":[", "\"global-state\":{\"a\":["), list, "not contract"},
    {replace(CONTRACT, "global-state", "local-state"), list, "damaged"},
    {CONTRACT.substr(0, CONTRACT.size() - 1), list, "not contract"},
    {CONTRACT + "x", list, "not contract"},
    {deep, list, "not contract"},
    {"", list, "not contract"},
    {"[]", list, "not contract"},
    {"<html>busy</html>", list, "not contract"},
    {R"({"id":9386,"params":[]})", list, "another program"},
    // the contract must agree with the list on who is exempt
    {CONTRACT, without_bonds, "for contract 9386, signer 3 has a bond, but not in signer list 1"},
    {CONTRACT, one_bond, "for contract 9386, signer 4 has a bond, but not in signer list 1"},
    {replace(CONTRACT, "zYBQW/EA", "zYBQW/EB"), list, "for contract 9386, signer 4 is exempt from a bond, but not in signer list 1"},
    {replace(CONTRACT, "zYBQW/EA", "zYBQW/EC"), one_bond, "signer 4 has a bond"},
    // testnet's contract is of version 1, and no other one may be
    {FIRST, without_bonds, "not contract"},
    {replace(FIRST, "782320480", "9386"), without_bonds, "contract 9386 has another program"},
    {replace(CONTRACT, "9386", "782320480"), first, "contract 782320480 has another program"},
    {replace(FIRST, "AbQPb1wAAAAA", "AbQPb1wAAAAAAAAA"), first, "damaged"},
    {replace(FIRST, "bGF0ZXN0", "bGF0ZXN1"), first, "damaged"},
  };
  const contract_state before = state;
  for (const auto &c : cases)
  {
    EXPECT_FALSE(read_contract(c.json, c.list, state, error)) << c.json.substr(0, 100);
    EXPECT_NE(error.find(c.error), std::string::npos) << error << ", for " << c.json.substr(0, 100);
    EXPECT_TRUE(state.latest == before.latest && state.votes == before.votes);
  }
}

TEST(checkpoint_signer, what_two_operators_show)
{
  const block_ref none{0, crypto::null_hash}, vote{10, make_hash(0xbb)}, other{10, make_hash(0xcc)};
  const contract_state real{{5, make_hash(0xaa)}, {0, make_hash(0x33)}, {none, vote, none, vote, none}};
  contract_state lie = real, older = real, forged = real, state;
  lie.votes = {vote, none, other, other, vote};
  older.latest = real.before;
  older.before = none;
  forged.before.hash = make_hash(0xee);
  const auto is = [&state](const contract_state &expected) { return state.latest == expected.latest && state.before == expected.before && state.votes == expected.votes; };

  EXPECT_FALSE(get_common_state({}, state));
  EXPECT_FALSE(get_common_state({real}, state));
  EXPECT_FALSE(get_common_state({real, older}, state));
  EXPECT_FALSE(get_common_state({real, forged}, state));
  EXPECT_FALSE(get_common_state({forged, older, real}, state));
  ASSERT_TRUE(get_common_state({real, real}, state));
  EXPECT_TRUE(is(real));
  ASSERT_TRUE(get_common_state({real, real, real}, state));
  EXPECT_TRUE(is(real));

  // with two others he can neither show votes that are not there, nor hide any, wherever he stands
  for (const std::vector<contract_state> &shown : {std::vector<contract_state>{lie, real, real}, {real, lie, real}, {real, real, lie}})
  {
    ASSERT_TRUE(get_common_state(shown, state));
    EXPECT_TRUE(is(real));
  }
  // with only one other, just those votes count that both show; his own then goes out again, and that is all
  contract_state both = real;
  both.votes.assign(5, none);
  for (const std::vector<contract_state> &shown : {std::vector<contract_state>{lie, real}, {real, lie}, {lie, older, real}, {real, older, lie}})
  {
    ASSERT_TRUE(get_common_state(shown, state));
    EXPECT_TRUE(is(both));
  }
  // one who has not seen the last decision has no say in the votes
  older.votes = lie.votes;
  for (const std::vector<contract_state> &shown : {std::vector<contract_state>{older, real, real}, {real, older, real}, {real, real, older}})
  {
    ASSERT_TRUE(get_common_state(shown, state));
    EXPECT_TRUE(is(real));
  }
  // three with three different votes of the same signer
  contract_state third = real;
  third.votes[1] = {5, make_hash(0xdd)};
  ASSERT_TRUE(get_common_state({real, lie, third}, state));
  EXPECT_TRUE(state.votes[1] == none);
  EXPECT_TRUE(state.votes[3] == vote);
}

TEST(checkpoint_signer, reads_other_answers)
{
  transaction_params params;
  ASSERT_TRUE(read_params(PARAMS, params));
  EXPECT_EQ(params.genesis_id, "dev-v1");
  EXPECT_EQ(epee::string_tools::pod_to_hex(params.genesis_hash), "04c395aa90a931623cf479ba4ece6ddd4d54b78ac3326da8f0c13f74acac2ef0");
  EXPECT_EQ(params.last_round, 4962u);
  EXPECT_EQ(params.min_fee, 1000u);
  EXPECT_EQ(params.fee_per_byte, 0u);
  EXPECT_FALSE(read_params(replace(PARAMS, "4962", "4962.5"), params));
  EXPECT_FALSE(read_params(replace(PARAMS, "last-round", "round"), params));
  EXPECT_FALSE(read_params(replace(PARAMS, "BMOV", ""), params));
  EXPECT_FALSE(read_params(replace(PARAMS, "\"dev-v1\"", "\"\""), params));
  EXPECT_FALSE(read_params(replace(PARAMS, "dev-v1", "\\u001b[31mdev"), params));
  EXPECT_FALSE(read_params("null", params));

  account_state account;
  ASSERT_TRUE(read_account(ACCOUNT, account));
  EXPECT_EQ(account.amount, 1998001u);
  EXPECT_EQ(account.min_balance, 900000u);
  EXPECT_FALSE(account.rekeyed);
  ASSERT_TRUE(read_account(replace(ACCOUNT, "{", "{\"auth-addr\":\"ZKJ2YFYFDBYHDVT3QPD76DX6QEEOR3CFGBLV25ZGQ6JTHW62XZ6D3JEISQ\","), account));
  EXPECT_TRUE(account.rekeyed);
  EXPECT_FALSE(read_account(replace(ACCOUNT, "min-balance", "x"), account));

  uint64_t app_id = 1;
  std::string error;
  EXPECT_TRUE(read_created(R"({"application-index": 5966, "confirmed-round": 4962, "pool-error": "", "txn": {}})", app_id, error));
  EXPECT_EQ(app_id, 5966u);
  for (const char *on_its_way : {R"({"pool-error": "", "txn": {}})", R"({"application-index": 5966, "confirmed-round": 0, "pool-error": ""})"})
  {
    EXPECT_TRUE(read_created(on_its_way, app_id, error));
    EXPECT_EQ(app_id, 0u);
  }
  EXPECT_FALSE(read_created(R"({"pool-error": "overspend", "txn": {}})", app_id, error));
  EXPECT_EQ(error, "overspend");
  EXPECT_FALSE(read_created("busy", app_id, error));

  EXPECT_EQ(read_message(R"({"message":"assert failed pc=71"})"), "assert failed pc=71");
  EXPECT_EQ(read_message("{\"message\":\"\\u001b[31mred\\n\\u00e9\"}"), "?[31mred???");
  EXPECT_EQ(read_message(R"({"message":")" + std::string(1000, 'x') + "\"}").size(), 300u);
  EXPECT_EQ(read_message(R"({"message":5})"), "");
  EXPECT_EQ(read_message("busy"), "");
}

TEST(checkpoint_signer, api_operators)
{
  std::string error;
  for (const char *text : {"https://mainnet-api.4160.nodely.dev", "https://svc.example.com/algorand/mainnet/native/ Authorization: Bearer abc", "https://host:8443 x-api-key: 1:2",
      "http://127.0.0.1:8080 X-Algo-API-Token: 00", "http://localhost", "http://[::1]:4001/"})
    EXPECT_TRUE(api_operator::from_string(text, error)) << text << ": " << error;
  EXPECT_EQ(api_operator::from_string("https://svc.example.com/algorand/mainnet", error)->get_name(), "svc.example.com");
  EXPECT_EQ(api_operator::from_string("http://127.0.0.1:8080", error)->get_name(), "127.0.0.1:8080");

  const struct { const char *text, *error; } cases[] = {
    {"", "https://"}, {"mainnet-api.4160.nodely.dev", "https://"}, {"ftp://host", "https://"}, {"https://", "https://"}, {"https://host/?a=b", "https://"},
    {"http://mainnet-api.4160.nodely.dev", "this machine only"}, {"http://127.0.0.1.example.com", "this machine only"},
    {"https://host key", "header"}, {"https://host : value", "header"}, {"https://host a b: c", "header"}, {"https://host a: b\r\nc: d", "header"},
  };
  for (const auto &c : cases)
  {
    EXPECT_FALSE(api_operator::from_string(c.text, error)) << c.text;
    EXPECT_NE(error.find(c.error), std::string::npos) << error << ", for " << c.text;
  }

  // Nobody listens on these ports. An operator who fails gets a pause, but only as long as two others are left.
  std::vector<std::unique_ptr<api_operator>> nobody;
  for (const char *text : {"http://127.0.0.1:1", "http://127.0.0.1:2", "http://127.0.0.1:3"})
    nobody.push_back(api_operator::from_string(text, error));
  for (int i = 0; i < 2; ++i)
  {
    const std::vector<api_operator::answer> answers = api_operator::ask(nobody, "GET", "/v2/transactions/params");
    ASSERT_EQ(answers.size(), 3u);
    for (const api_operator::answer &answer : answers)
      EXPECT_EQ(answer.code, api_operator::NO_ANSWER);
  }
}

TEST(checkpoint_signer, rounds_and_turns)
{
  const uint64_t rounds[] = {0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 5, 5, 5, 5, 5, 10, 10, 10, 10, 10, 15};
  for (uint64_t top = 0; top <= 20; ++top)
    EXPECT_EQ(signer::get_round(top), rounds[top]) << top;
  EXPECT_EQ(signer::get_round(1000003), 999995u);

  // everybody has another turn, and he who votes first at one height votes last at the next one
  for (uint64_t height = 5; height <= 50; height += 5)
  {
    std::set<unsigned> turns;
    for (size_t number = 0; number < 5; ++number)
    {
      EXPECT_EQ(signer::get_turn(number, height), (number + height / 5) % 5);
      turns.insert(signer::get_turn(number, height));
    }
    EXPECT_EQ(turns, (std::set<unsigned>{0, 1, 2, 3, 4}));
  }
}

TEST(checkpoint_signer, never_signs_two_blocks_for_one_height)
{
  const signer_key_pair key = make_key(2);
  const auto checkpoint = [](uint64_t height, uint8_t block, uint8_t list = 1) {
    return signed_checkpoint{list, cryptonote::TESTNET, height, make_hash(block), height - 5, make_hash(9)};
  };
  temporary_file path;
  std::string error;
  signed_file file(path.path);
  ASSERT_TRUE(file.load(key)); // there is none yet
  EXPECT_FALSE(file.get_last());

  const auto first = file.sign(key, 2, checkpoint(100, 1), error);
  ASSERT_TRUE(first);
  EXPECT_TRUE(first->body == checkpoint(100, 1));
  ASSERT_EQ(first->signatures.size(), 1u);
  EXPECT_EQ(first->signatures.at(2), key.sign(checkpoint(100, 1).to_blob()));
  cryptonote::signed_checkpoints node; // to which it must look right
  ASSERT_TRUE(node.init(cryptonote::TESTNET, {make_list()}));
  EXPECT_TRUE(node.has_valid_signatures(*first, error)) << error;

  EXPECT_FALSE(file.sign(key, 2, checkpoint(100, 2), error));
  EXPECT_NE(error.find("he has signed block 0101"), std::string::npos) << error;
  EXPECT_FALSE(file.sign(key, 2, checkpoint(95, 1), error));
  signed_checkpoint other_before = checkpoint(100, 1);
  other_before.prev_height = 90;
  EXPECT_FALSE(file.sign(key, 2, other_before, error));
  const auto again = file.sign(key, 2, checkpoint(100, 1), error);
  ASSERT_TRUE(again);
  EXPECT_EQ(again->to_blob(), first->to_blob());

  // the file remembers it for the next start
  signed_file next(path.path);
  ASSERT_TRUE(next.load(key));
  ASSERT_TRUE(next.get_last());
  EXPECT_EQ(next.get_last()->to_blob(), first->to_blob());
  EXPECT_FALSE(next.sign(key, 2, checkpoint(100, 2), error));
  EXPECT_TRUE(next.sign(key, 2, checkpoint(105, 2), error)) << error;
  // a new list may begin lower down, after a theft for example, but the old one does not come back
  EXPECT_TRUE(next.sign(key, 1, checkpoint(50, 3, 2), error)) << error;
  EXPECT_FALSE(next.sign(key, 2, checkpoint(110, 4, 1), error));

  EXPECT_FALSE(signed_file(path.path).load(make_key(3))); // somebody else's
  std::string text;
  ASSERT_TRUE(epee::file_io_utils::load_file_to_string(path.path, text));
  ASSERT_TRUE(epee::file_io_utils::save_string_to_file(path.path, text.substr(2)));
  EXPECT_FALSE(signed_file(path.path).load(key));
  ASSERT_TRUE(epee::file_io_utils::save_string_to_file(path.path, ""));
  EXPECT_FALSE(signed_file(path.path).load(key));
  EXPECT_FALSE(signed_file("/nobody/has/this/folder").sign(key, 2, checkpoint(100, 1), error));
  EXPECT_NE(error.find("cannot be written"), std::string::npos) << error;
}

namespace
{
  const std::chrono::seconds SECOND{1};

  // Algorand in the tests: the contracts, as contract.teal has them, and votes that take four seconds
  struct ledger
  {
    struct sent
    {
      clock::time_point due;
      uint64_t app_id;
      size_t number;
      crypto::hash prev_hash;
      block_ref block;
    };
    std::map<uint64_t, contract_state> contracts;
    std::map<uint64_t, signer_list> lists;
    std::vector<sent> on_their_way;
    std::map<size_t, int> votes;       // that were taken in, by signer
    std::vector<uint64_t> decisions;
    int refused = 0;
    bool loses_votes = false;

    void create(const signer_list &list, const block_ref &start)
    {
      contracts[list.app_id] = {start, {0, crypto::null_hash}, std::vector<block_ref>(5, {0, crypto::null_hash})};
      lists[list.app_id] = list;
    }

    bool takes(const sent &vote) const
    {
      const contract_state &state = contracts.at(vote.app_id);
      const bool same = state.votes[vote.number] == vote.block;
      return vote.prev_hash == state.latest.hash && vote.block.height > state.latest.height && (!same || get_contract_version(vote.app_id) == 1);
    }

    bool decides(const sent &vote) const
    {
      const signer_list &list = lists.at(vote.app_id);
      const std::vector<block_ref> &all = contracts.at(vote.app_id).votes;
      size_t equal = 0, exempt = 0;
      for (size_t i = 0; i < all.size(); ++i)
      {
        if (all[i] != vote.block)
          continue;
        ++equal;
        exempt += list.bonds.count(i) == 0;
      }
      return equal >= 3 && (exempt >= 2 || get_contract_version(vote.app_id) == 1);
    }

    void go_on(clock::time_point now)
    {
      for (const sent &vote : on_their_way)
      {
        if (vote.due > now)
          continue;
        if (!takes(vote))
        {
          ++refused;
          continue;
        }
        contract_state &state = contracts.at(vote.app_id);
        ++votes[vote.number];
        state.votes[vote.number] = vote.block;
        if (!decides(vote))
          continue;
        decisions.push_back(vote.block.height);
        state.before = state.latest;
        state.latest = vote.block;
        state.votes.assign(5, {0, crypto::null_hash});
      }
      on_their_way.erase(std::remove_if(on_their_way.begin(), on_their_way.end(), [now](const sent &vote) { return vote.due <= now; }), on_their_way.end());
    }

    int count_votes() const
    {
      int count = 0;
      for (const auto &one : votes)
        count += one.second;
      return count;
    }
  };

  // Ombre's network under a list with bonds: who has signed what, and whose bonds are spent
  struct signatures
  {
    std::map<std::string, std::set<size_t>> signers; // by body
    std::set<size_t> spent;
  };

  // One signer with his ombred and his view of Algorand
  struct member: public node, public contract
  {
    member(ledger &algorand, size_t number, std::vector<signer_list> lists = {make_list()}, signatures *shared = NULL):
      m_ledger(algorand), m_shared(shared), m_number(number), m_key(make_key(number)), m_file(m_path.path),
      m_signer(*this, *this, m_troubles, m_file, m_key, cryptonote::TESTNET, std::move(lists))
    {
    }

    bool get_info(info &result) override
    {
      result = {m_chain.size() - 1, m_synchronized, m_final, m_pending, m_refused, m_followed};
      return m_runs;
    }

    bool get_block_hash(uint64_t height, crypto::hash &hash) override
    {
      if (height >= m_chain.size())
        return false;
      hash = m_chain[height];
      return true;
    }

    bool holds(uint64_t height, const crypto::hash &hash) const
    {
      return height < m_chain.size() && m_chain[height] == hash;
    }

    bool submit(const checkpoint_record &record, checkpoint_state &state, uint64_t &signatures) override
    {
      ++m_submitted;
      EXPECT_LE(record.signatures.size(), 1u);
      const bool there = holds(record.body.height, record.body.hash);
      if (m_shared)
      {
        // it goes by the signatures that count, and by nothing else
        std::set<size_t> &signers = m_shared->signers[record.body.to_blob()];
        if (!record.signatures.empty())
        {
          signers.insert(m_number);
          m_signed.push_back(record.body);
        }
        signatures = signers.size();
        const auto counts = [this](size_t signer) { return m_shared->spent.count(signer) == 0; };
        const auto is_exempt = [](size_t signer) { return signer < 3; };
        const bool complete = std::count_if(signers.begin(), signers.end(), counts) >= 3 && std::count_if(signers.begin(), signers.end(), is_exempt) >= 2;
        state = complete ? checkpoint_state::final : there && !holds(record.body.prev_height, record.body.prev_hash) ? checkpoint_state::refused : checkpoint_state::pending;
        if (complete)
        {
          m_final = std::max(m_final, record.body.height);
          m_chain[record.body.height] = record.body.hash; // it has switched to this block
        }
        return true;
      }
      state = m_says_final ? checkpoint_state::final : !there ? checkpoint_state::pending :
          holds(record.body.prev_height, record.body.prev_hash) ? checkpoint_state::final : checkpoint_state::refused;
      if (state == checkpoint_state::pending)
        m_pending = record.body.height;
      else if (state == checkpoint_state::final)
      {
        m_final = std::max(m_final, record.body.height);
        m_pending = 0;
        if (!record.signatures.empty())
        {
          m_heights.insert(record.body.height);
          m_signed.push_back(record.body);
        }
      }
      signatures = m_heights.count(record.body.height) + m_from_others;
      return true;
    }

    bool get_bond(uint64_t height, const cryptonote::signer_key &key, bool &counts, std::string &reason) override
    {
      ++m_asked_for_bond;
      EXPECT_EQ(height, signer::get_round(m_chain.size() - 1));
      EXPECT_EQ(key, m_key.get_public());
      counts = m_bond.empty();
      reason = m_bond;
      return m_knows_bond;
    }

    bool read(const signer_list &list, contract_state &state) override
    {
      ++m_reads;
      if (m_offline)
        return false;
      state = m_old_state ? *m_old_state : m_ledger.contracts.at(list.app_id);
      return true;
    }

    bool vote(const signer_list &list, const crypto::hash &prev_hash, const block_ref &block, std::string &id) override
    {
      ++m_votes;
      m_last_vote = block;
      if (m_takes_no_vote)
        return false;
      const ledger::sent vote{m_now + 4 * SECOND, list.app_id, m_number, prev_hash, block};
      if (!m_ledger.takes(vote)) // a node of Algorand tries it before it passes it on
      {
        ++m_ledger.refused;
        return false;
      }
      if (!m_ledger.loses_votes)
        m_ledger.on_their_way.push_back(vote);
      id = "test";
      return true;
    }

    void look(clock::time_point now)
    {
      m_now = now;
      m_signer.look(now);
    }

    ledger &m_ledger;
    signatures *const m_shared;
    const size_t m_number;
    const signer_key_pair m_key;
    temporary_file m_path;
    signed_file m_file;
    troubles m_troubles;
    signer m_signer;

    clock::time_point m_now;
    std::vector<crypto::hash> m_chain{make_hash(0x33)};
    bool m_runs = true, m_synchronized = true, m_offline = false, m_takes_no_vote = false, m_says_final = false;
    uint64_t m_final = 0, m_pending = 0, m_refused = 0, m_followed = 0, m_from_others = 2;
    int m_submitted = 0, m_reads = 0, m_votes = 0, m_asked_for_bond = 0;
    std::string m_bond;                         // what is wrong with it
    bool m_knows_bond = true;
    block_ref m_last_vote;
    std::set<uint64_t> m_heights;               // with this signer's signature
    std::vector<signed_checkpoint> m_signed;    // every time that he has handed it over
    boost::optional<contract_state> m_old_state;
  };

  crypto::hash make_block(uint64_t height, uint8_t branch = 0)
  {
    crypto::hash hash = make_hash(branch);
    memcpy(hash.data, &height, sizeof(height));
    return hash;
  }

  // Five signers whose nodes have the same chain, or fewer of them
  struct network
  {
    ledger algorand;
    signatures shared;
    std::vector<std::unique_ptr<member>> members;
    clock::time_point now = clock::time_point(std::chrono::hours(1));

    explicit network(size_t signers = 5, const std::vector<signer_list> &lists = {make_list()})
    {
      for (const signer_list &list : lists)
        algorand.create(list, {0, make_hash(0x33)});
      for (size_t i = 0; i < signers; ++i)
        members.emplace_back(new member(algorand, i, lists, lists.back().bonds.empty() ? NULL : &shared));
    }

    void mine(uint64_t blocks, uint8_t branch = 0)
    {
      for (; blocks > 0; --blocks)
        for (const auto &one : members)
          one->m_chain.push_back(make_block(one->m_chain.size(), branch));
    }

    void wait(int seconds)
    {
      for (; seconds > 0; --seconds)
      {
        now += SECOND;
        algorand.go_on(now);
        for (const auto &one : members)
          one->look(now);
      }
    }
  };
}

TEST(checkpoint_signer, three_votes_settle_a_height)
{
  // with both versions of the contract
  for (const uint64_t app_id : {uint64_t(5966), FIRST_CONTRACT})
  {
    network net(5, {make_list(1, 0, app_id)});
    for (int block = 1; block <= 110; ++block)
    {
      net.mine(1);
      net.wait(60);
    }
    // heights 5 to 105, and three votes for each; everybody votes equally often
    ASSERT_EQ(net.algorand.decisions.size(), 21u);
    for (size_t i = 0; i < 21; ++i)
      EXPECT_EQ(net.algorand.decisions[i], 5 * (i + 1));
    EXPECT_EQ(net.algorand.count_votes(), 63);
    EXPECT_EQ(net.algorand.refused, 0);
    for (const auto &one : net.members)
    {
      EXPECT_GE(one->m_votes, 12);
      EXPECT_LE(one->m_votes, 13);
      ASSERT_EQ(one->m_signed.size(), 21u); // each height once
      for (size_t i = 0; i < 21; ++i)
      {
        EXPECT_TRUE(one->m_signed[i] == (signed_checkpoint{1, cryptonote::TESTNET, 5 * (i + 1), make_block(5 * (i + 1)), 5 * i, i ? make_block(5 * i) : make_hash(0x33)}));
      }
      // the operators count what they are asked: about three times for each height, and every five minutes while nothing happens
      EXPECT_LE(one->m_reads, 21 * 5);
      EXPECT_TRUE(one->m_troubles.empty());
    }
  }
}

TEST(checkpoint_signer, a_hidden_vote_costs_nothing)
{
  // Two operators never show him his vote, so he casts it again when it should be void. Version 1 of the contract takes it,
  // and he pays for it each time.
  for (const uint64_t app_id : {FIRST_CONTRACT, uint64_t(5966)})
  {
    network net(1, {make_list(1, 0, app_id)});
    member &one = *net.members[0];
    one.m_old_state = net.algorand.contracts.at(app_id);
    net.mine(10);
    net.wait(600);
    while (!net.algorand.on_their_way.empty())
      net.wait(1);
    EXPECT_GE(one.m_votes, 5);
    EXPECT_EQ(net.algorand.votes[0], app_id == FIRST_CONTRACT ? one.m_votes : 1);
    EXPECT_EQ(net.algorand.refused, app_id == FIRST_CONTRACT ? 0 : one.m_votes - 1);
    // it stays in its place, and counts for the next one
    EXPECT_TRUE(net.algorand.contracts.at(app_id).votes[0] == (block_ref{5, make_block(5)}));
  }
}

TEST(checkpoint_signer, it_takes_three_signers)
{
  network three(3), two(2);
  for (int block = 1; block <= 30; ++block)
  {
    three.mine(1);
    three.wait(60);
    two.mine(1);
    two.wait(60);
  }
  EXPECT_EQ(three.algorand.decisions, (std::vector<uint64_t>{5, 10, 15, 20, 25}));
  EXPECT_EQ(three.algorand.count_votes(), 15);
  EXPECT_TRUE(two.algorand.decisions.empty());
  EXPECT_EQ(two.algorand.count_votes(), 10); // one for each height, as they go on
  EXPECT_TRUE(two.members[0]->m_signed.empty());
  EXPECT_EQ(two.members[0]->m_submitted, 0);
}

TEST(checkpoint_signer, says_that_nothing_is_decided)
{
  network net(2);
  net.mine(19);
  net.wait(100);
  EXPECT_TRUE(net.members[0]->m_troubles.empty()); // height 10 is to be settled, and only height 5 has been left out
  net.mine(1);
  net.wait(100);
  EXPECT_FALSE(net.members[0]->m_troubles.empty());
  EXPECT_FALSE(net.members[1]->m_troubles.empty());
  // with a third signer everything goes on
  net.members.emplace_back(new member(net.algorand, 2));
  net.members[2]->m_chain = net.members[0]->m_chain;
  net.wait(100);
  EXPECT_EQ(net.algorand.decisions, (std::vector<uint64_t>{15}));
  for (const auto &one : net.members)
    EXPECT_TRUE(one->m_troubles.empty());

  // the contract of a new list has been waiting for its first height, and that is no trouble
  network list(5, {make_list(), make_list(2, 100, 6000)});
  list.mine(104);
  list.wait(100);
  list.mine(1);
  list.wait(2);
  EXPECT_EQ(list.algorand.contracts.at(6000).latest.height, 0u);
  for (const auto &one : list.members)
    EXPECT_TRUE(one->m_troubles.empty());
  list.wait(100);
  EXPECT_EQ(list.algorand.contracts.at(6000).latest.height, 100u);
}

TEST(checkpoint_signer, votes_only_when_it_makes_sense)
{
  network net(1);
  member &one = *net.members[0];
  net.mine(9);
  net.wait(100);
  EXPECT_EQ(one.m_votes, 0); // four blocks on top of height 5 are not enough
  one.m_synchronized = false;
  net.mine(1);
  net.wait(700);
  EXPECT_EQ(one.m_votes, 0);
  EXPECT_FALSE(one.m_troubles.empty());
  one.m_synchronized = true;
  net.wait(9);
  EXPECT_EQ(one.m_votes, 0); // signer 0 has the second turn at height 5
  net.wait(3);
  EXPECT_EQ(one.m_votes, 1);
  EXPECT_TRUE(one.m_last_vote == (block_ref{5, make_block(5)}));
  EXPECT_TRUE(one.m_troubles.empty());
  net.wait(600);
  EXPECT_EQ(one.m_votes, 1); // it is there, and once is enough

  // the operators do not answer, or show what has been before
  one.m_offline = true;
  net.mine(5);
  net.wait(100);
  EXPECT_EQ(one.m_votes, 1);
  one.m_offline = false;
  net.wait(12);
  EXPECT_EQ(one.m_votes, 2);

  // a vote gets lost: after a minute and a half it is void, and he votes again
  net.algorand.loses_votes = true;
  net.mine(5);
  net.wait(95);
  EXPECT_EQ(one.m_votes, 3);
  net.algorand.loses_votes = false;
  net.wait(65);
  EXPECT_EQ(one.m_votes, 4);
  net.wait(600);
  EXPECT_EQ(one.m_votes, 4);

  // his chain has changed, so he votes for another block at the same height
  one.m_chain.resize(14);
  net.mine(7, 1);
  net.wait(100);
  EXPECT_EQ(one.m_votes, 5);
  EXPECT_TRUE(one.m_last_vote == (block_ref{15, make_block(15, 1)}));
}

TEST(checkpoint_signer, goes_on_after_a_long_pause)
{
  // Algorand is away until the block after the last decision has 599 blocks on top, and until it has 600
  for (const uint64_t blocks : {595, 596})
  {
    network net;
    net.mine(10);
    net.wait(100);
    ASSERT_EQ(net.algorand.decisions, (std::vector<uint64_t>{5}));
    for (const auto &one : net.members)
      one->m_offline = true;
    net.mine(blocks);
    net.wait(100);
    for (const auto &one : net.members)
      one->m_offline = false;
    net.wait(300);
    if (blocks == 595)
    {
      EXPECT_EQ(net.algorand.decisions, (std::vector<uint64_t>{5, 600}));
      continue;
    }
    EXPECT_EQ(net.algorand.decisions.size(), 1u);
    for (const auto &one : net.members)
      EXPECT_FALSE(one->m_troubles.empty());

    // two have followed their chain for ten hours, and one for a second less
    net.members[0]->m_followed = net.members[3]->m_followed = 36000;
    net.members[4]->m_followed = 35999;
    net.wait(600);
    EXPECT_EQ(net.algorand.decisions.size(), 1u);
    EXPECT_EQ(net.members[4]->m_votes, 1); // the one for height 5
    net.members[4]->m_followed = 36000;
    net.wait(600);
    EXPECT_EQ(net.algorand.decisions, (std::vector<uint64_t>{5, 600}));

    // then it is over for the others, too
    net.mine(5);
    net.wait(100);
    EXPECT_EQ(net.algorand.decisions, (std::vector<uint64_t>{5, 600, 605}));
    for (const auto &one : net.members)
    {
      EXPECT_TRUE(one->m_troubles.empty());
      EXPECT_EQ(one->m_signed.size(), 3u); // whoever does not vote signs all the same
    }
  }
}

TEST(checkpoint_signer, the_operator_names_a_block)
{
  const auto votes = [](const boost::optional<block_ref> &confirmed, uint64_t followed) {
    network net(1);
    member &one = *net.members[0];
    one.m_final = 100;
    one.m_followed = followed;
    one.m_signer.set_pause({}, confirmed);
    net.mine(2010);
    net.wait(100);
    EXPECT_EQ(one.m_votes == 0, !one.m_troubles.empty() && one.m_votes == 0);
    return one.m_votes;
  };
  // height 2005 is to be settled
  EXPECT_EQ(votes(boost::none, 0), 0);
  EXPECT_EQ(votes(boost::none, 36000), 1);
  EXPECT_EQ(votes(block_ref{2005, make_block(2005)}, 0), 1);
  EXPECT_EQ(votes(block_ref{2010, make_block(2010)}, 0), 1);
  EXPECT_EQ(votes(block_ref{1410, make_block(1410)}, 0), 1);
  // with more than 600 blocks on top, it says nothing: there may be firm ones above it
  EXPECT_EQ(votes(block_ref{1409, make_block(1409)}, 0), 0);
  EXPECT_EQ(votes(block_ref{1409, make_block(1409)}, 36000), 1);
  EXPECT_EQ(votes(block_ref{100, make_block(100)}, 0), 0);
  // the signers are to go on with another chain, or with a block that this ombred does not have yet
  EXPECT_EQ(votes(block_ref{2005, make_block(2005, 1)}, 0), 0);
  EXPECT_EQ(votes(block_ref{2005, make_block(2005, 1)}, 36000), 0);
  EXPECT_EQ(votes(block_ref{2011, make_block(2011)}, 36000), 0);

  // without a long pause it does not matter
  network net(1);
  member &one = *net.members[0];
  one.m_signer.set_pause({}, block_ref{3, make_block(3, 1)});
  net.mine(600);
  net.wait(100);
  EXPECT_EQ(one.m_votes, 1);
}

TEST(checkpoint_signer, a_new_list_is_no_long_pause)
{
  // the contract of list 2 was made long before its first height, and the old list has decided until then
  network net(1, {make_list(), make_list(2, 1000, 6000)});
  member &one = *net.members[0];
  one.m_final = 995;
  net.mine(1005);
  net.wait(100);
  EXPECT_EQ(net.algorand.contracts.at(6000).latest.height, 0u);
  EXPECT_EQ(one.m_votes, 1);
  EXPECT_TRUE(one.m_last_vote == (block_ref{1000, make_block(1000)}));
}

TEST(checkpoint_signer, says_that_ombred_refuses_a_chain)
{
  network net(1);
  member &one = *net.members[0];
  net.mine(10);
  one.m_refused = 700;
  net.wait(100);
  EXPECT_EQ(one.m_votes, 1); // he votes for his chain
  EXPECT_FALSE(one.m_troubles.empty());
  one.m_refused = 0;
  net.wait(1);
  EXPECT_TRUE(one.m_troubles.empty());
}

TEST(checkpoint_signer, does_not_ask_all_the_time)
{
  // signer 3 has the last turn at height 5: he looks at the start, and then when it is his turn
  network four(4);
  const member &last = *four.members[3];
  four.mine(10);
  four.wait(39);
  EXPECT_EQ(last.m_reads, 1);
  four.wait(5);
  EXPECT_EQ(last.m_reads, 2);
  EXPECT_EQ(last.m_votes, 0);

  // two settle nothing, so they look every ten seconds for two minutes, and then every thirty
  network two(2);
  two.mine(10);
  two.wait(3600);
  EXPECT_GE(two.members[0]->m_reads, 120);
  EXPECT_LE(two.members[0]->m_reads, 135);

  // nobody takes his vote: he tries again when he looks, and not every second
  network alone(1);
  alone.members[0]->m_takes_no_vote = true;
  alone.mine(10);
  alone.wait(600);
  EXPECT_GE(alone.members[0]->m_votes, 20);
  EXPECT_LE(alone.members[0]->m_votes, 30);
}

TEST(checkpoint_signer, others_were_faster)
{
  network net(1);
  member &one = *net.members[0];
  contract_state &state = net.algorand.contracts.at(5966);
  net.mine(15);
  net.wait(5); // signer 0 votes last at height 20, for example, and here 20 s after the block
  state.before = state.latest;
  state.latest = {10, make_block(10)};
  net.wait(60);
  EXPECT_EQ(one.m_votes, 0);
  ASSERT_EQ(one.m_signed.size(), 1u);
  EXPECT_EQ(one.m_signed[0].height, 10u);
}

TEST(checkpoint_signer, follows_decisions)
{
  network net(1);
  member &one = *net.members[0];
  contract_state &state = net.algorand.contracts.at(5966);
  net.mine(20);
  net.wait(60);
  EXPECT_EQ(one.m_votes, 1);

  // the others have decided on a block that this node does not have: it gets the decision at once, but no signature
  state.before = state.latest;
  state.latest = {15, make_block(15, 1)};
  one.m_from_others = 0;
  net.wait(31);
  EXPECT_EQ(one.m_pending, 15u);
  EXPECT_TRUE(one.m_signed.empty());
  EXPECT_FALSE(one.m_troubles.empty());
  net.mine(5);
  net.wait(100);
  EXPECT_EQ(one.m_votes, 1); // nor does he vote as long as the last decision is not on his chain

  // the node switches to that chain
  one.m_chain.resize(11);
  net.mine(20, 1);
  net.wait(11);
  ASSERT_EQ(one.m_signed.size(), 1u);
  EXPECT_TRUE(one.m_signed[0] == (signed_checkpoint{1, cryptonote::TESTNET, 15, make_block(15, 1), 0, make_hash(0x33)}));
  EXPECT_TRUE(one.m_troubles.empty());

  // he sends his signature again every minute, until there are three of them
  net.wait(200);
  EXPECT_GE(one.m_signed.size(), 4u);
  EXPECT_LE(one.m_signed.size(), 5u);
  one.m_from_others = 2;
  net.wait(100);
  const int submitted = one.m_submitted;
  net.wait(1000);
  EXPECT_EQ(one.m_submitted, submitted);

  // ombred has lost its data, and gets the decision again
  one.m_final = 0;
  net.wait(2);
  EXPECT_EQ(one.m_submitted, submitted + 1);
  EXPECT_EQ(one.m_final, 15u);

  // the operators lag behind: what has been decided stays so
  one.m_old_state = contract_state{{0, make_hash(0x33)}, {0, crypto::null_hash}, std::vector<block_ref>(5, {0, crypto::null_hash})};
  const int votes = one.m_votes;
  net.mine(5, 1);
  net.wait(400);
  EXPECT_EQ(one.m_votes, votes);

  // ombred does not run
  one.m_runs = false;
  const int reads = one.m_reads;
  net.wait(100);
  EXPECT_EQ(one.m_reads, reads);
}

TEST(checkpoint_signer, does_not_sign_what_ombred_refuses)
{
  network net(1);
  member &one = *net.members[0];
  contract_state &state = net.algorand.contracts.at(5966);
  net.mine(20);
  state.before = {5, make_block(5, 1)}; // on another chain
  state.latest = {15, make_block(15)};
  net.wait(300);
  EXPECT_TRUE(one.m_signed.empty());
  EXPECT_FALSE(one.m_troubles.empty());
  EXPECT_LE(one.m_submitted, 6);

  // he looks at the main chain himself, too, whatever ombred says
  one.m_says_final = true;
  net.wait(100);
  EXPECT_TRUE(one.m_signed.empty());
}

TEST(checkpoint_signer, with_bonds_two_votes_must_be_exempt)
{
  // signers 0, 3 and 4 agree, and that decides nothing
  network net(5, {make_list_with_bonds()});
  net.members[1]->m_runs = net.members[2]->m_runs = false;
  for (int block = 1; block <= 30; ++block)
  {
    net.mine(1);
    net.wait(60);
  }
  const block_ref last{25, make_block(25)};
  const std::vector<block_ref> &votes = net.algorand.contracts.at(9386).votes;
  for (const size_t number : {0, 3, 4})
  {
    EXPECT_TRUE(votes[number] == last);
    EXPECT_EQ(net.members[number]->m_votes, 5);
    EXPECT_FALSE(net.members[number]->m_troubles.empty());
    EXPECT_TRUE(net.members[number]->m_signed.empty());
  }
  EXPECT_TRUE(net.algorand.decisions.empty());
  EXPECT_EQ(net.algorand.refused, 0);

  // the second exempt one has the last word
  net.members[2]->m_runs = true;
  net.wait(100);
  EXPECT_EQ(net.algorand.decisions, (std::vector<uint64_t>{25}));
  for (const size_t number : {0, 2, 3, 4})
  {
    EXPECT_EQ(net.members[number]->m_final, 25u);
    EXPECT_TRUE(net.members[number]->m_troubles.empty());
  }
  // without the signers from outside, the three others go on
  net.members[1]->m_runs = true;
  net.members[3]->m_runs = net.members[4]->m_runs = false;
  net.mine(5);
  net.wait(100);
  EXPECT_EQ(net.algorand.decisions, (std::vector<uint64_t>{25, 30}));
}

TEST(checkpoint_signer, with_bonds_the_signatures_come_first)
{
  network net(5, {make_list_with_bonds()});
  for (int block = 1; block <= 60; ++block)
  {
    net.mine(1);
    net.wait(60);
  }
  ASSERT_EQ(net.algorand.decisions.size(), 11u);
  EXPECT_EQ(net.algorand.decisions.back(), 55u);
  // in two of five rounds, both signers from outside are among the first three, and then it takes a fourth vote
  EXPECT_EQ(net.algorand.count_votes(), 33 + 4);
  EXPECT_EQ(net.algorand.refused, 0);
  for (const auto &one : net.members)
  {
    EXPECT_TRUE(one->m_troubles.empty());
    EXPECT_EQ(one->m_final, 55u);
    std::set<uint64_t> heights;
    for (const signed_checkpoint &body : one->m_signed)
      heights.insert(body.height);
    EXPECT_EQ(heights.size(), 11u);
    EXPECT_LE(one->m_submitted, 3 * 11);
    // who is from outside looks after his bond before he votes, and as long as nothing is decided. Nobody else does.
    if (one->m_number < 3)
      EXPECT_EQ(one->m_asked_for_bond, 0);
    else
      EXPECT_GE(one->m_asked_for_bond, one->m_votes);
  }
}

TEST(checkpoint_signer, does_not_vote_while_his_bond_does_not_count)
{
  network net(4, {make_list_with_bonds()});
  net.members[2]->m_runs = false; // so it takes signer 3
  member &outsider = *net.members[3];
  outsider.m_bond = "an output is not there, or less than 600 blocks old";
  net.mine(10);
  net.wait(300);
  EXPECT_EQ(outsider.m_votes, 0);
  EXPECT_FALSE(outsider.m_troubles.empty());
  EXPECT_TRUE(net.algorand.decisions.empty());

  // ombred does not answer
  outsider.m_bond.clear();
  outsider.m_knows_bond = false;
  net.mine(5);
  net.wait(300);
  EXPECT_EQ(outsider.m_votes, 0);

  outsider.m_knows_bond = true;
  net.mine(5);
  net.wait(300);
  EXPECT_EQ(outsider.m_votes, 1);
  EXPECT_TRUE(outsider.m_troubles.empty());
  EXPECT_EQ(net.algorand.decisions, (std::vector<uint64_t>{15}));

  // his bond is spent
  outsider.m_bond = "an output is spent";
  net.mine(5);
  net.wait(300);
  EXPECT_EQ(outsider.m_votes, 1);
  EXPECT_FALSE(outsider.m_troubles.empty());
  EXPECT_EQ(net.algorand.decisions.size(), 1u);
}

TEST(checkpoint_signer, with_bonds_the_contract_alone_moves_nobody)
{
  // The bond of signer 3 is spent, and somebody has the keys of signers 0 and 1, too. Together they decide on a block of their
  // own chain. The contract cannot know that one of these votes does not count.
  network net(5, {make_list_with_bonds()});
  net.shared.spent = {3};
  for (const size_t thief : {0, 1, 3})
    net.members[thief]->m_runs = false;
  net.mine(9);
  const signed_checkpoint theirs{1, cryptonote::TESTNET, 5, make_block(5, 1), 0, make_hash(0x33)};
  contract_state &state = net.algorand.contracts.at(9386);
  state.before = state.latest;
  state.latest = {5, theirs.hash};
  net.shared.signers[theirs.to_blob()] = {0, 1, 3};
  for (int block = 0; block < 20; ++block)
  {
    net.mine(1);
    net.wait(60);
  }
  for (const size_t honest : {2, 4})
  {
    const member &one = *net.members[honest];
    EXPECT_GT(one.m_submitted, 0);
    EXPECT_TRUE(one.m_signed.empty());
    EXPECT_EQ(one.m_final, 0u);
    EXPECT_EQ(one.m_votes, 0);
    EXPECT_FALSE(one.m_troubles.empty());
  }
  // a block of the honest chain is another matter: whoever decides on it does no harm
  net.members[2]->m_chain[5] = net.members[4]->m_chain[5] = theirs.hash;
  net.wait(60);
  EXPECT_EQ(net.members[2]->m_final, 5u);
  EXPECT_EQ(net.members[4]->m_final, 5u);
}

TEST(checkpoint_signer, with_bonds_he_signs_what_he_has_voted_for)
{
  // ombred has left the block between the vote and the decision, and it takes this signature
  for (const bool restarted : {false, true})
  {
    network net(3, {make_list_with_bonds()});
    net.mine(10);
    net.wait(32); // the votes of signers 0 and 1 are in, and the one of signer 2 is on its way
    EXPECT_EQ(net.algorand.count_votes(), 2);
    EXPECT_EQ(net.members[2]->m_votes, 1);
    if (restarted)
    {
      const std::vector<crypto::hash> chain = net.members[0]->m_chain;
      net.members[0].reset(new member(net.algorand, 0, {make_list_with_bonds()}, &net.shared));
      net.members[0]->m_chain = chain;
    }
    member &one = *net.members[0];
    one.m_chain.resize(5);
    while (one.m_chain.size() < 11)
      one.m_chain.push_back(make_block(one.m_chain.size(), 1));
    net.wait(60);
    EXPECT_EQ(net.algorand.decisions, (std::vector<uint64_t>{5}));
    EXPECT_EQ(one.m_signed.empty(), restarted);
    EXPECT_EQ(one.m_troubles.empty(), !restarted);
    EXPECT_EQ(one.m_final, restarted ? 0u : 5u);
    if (!restarted)
      continue;

    // he does not know any more that he has voted. His operator can bring ombred back to the block.
    one.m_chain[5] = make_block(5);
    net.wait(20);
    ASSERT_FALSE(one.m_signed.empty());
    EXPECT_TRUE(one.m_signed[0] == (signed_checkpoint{1, cryptonote::TESTNET, 5, make_block(5), 0, make_hash(0x33)}));
    for (const auto &each : net.members)
      EXPECT_EQ(each->m_final, 5u);
    EXPECT_TRUE(one.m_troubles.empty());
  }
}

TEST(checkpoint_signer, says_that_too_few_signatures_count)
{
  // signer 3 votes although his bond is spent, and two others are away
  network net(4, {make_list_with_bonds()});
  net.shared.spent = {3};
  net.members[2]->m_runs = false;
  net.mine(10);
  net.wait(120);
  EXPECT_EQ(net.algorand.decisions, (std::vector<uint64_t>{5}));
  for (const size_t number : {0, 1, 3})
  {
    EXPECT_FALSE(net.members[number]->m_signed.empty());
    EXPECT_EQ(net.members[number]->m_final, 0u);
    EXPECT_TRUE(net.members[number]->m_troubles.empty()); // it may take a while
  }
  net.wait(60);
  for (const size_t number : {0, 1, 3})
    EXPECT_FALSE(net.members[number]->m_troubles.empty());

  net.members[2]->m_runs = true;
  net.wait(60);
  for (const auto &one : net.members)
  {
    EXPECT_EQ(one->m_final, 5u);
    EXPECT_TRUE(one->m_troubles.empty());
  }
}

TEST(checkpoint_signer, signer_lists)
{
  // from height 50 on there is another list with another contract, which starts at the last checkpoint of the old one
  std::vector<signer_list> lists{make_list(), make_list(2, 50, 6000)};
  std::rotate(lists[1].keys.begin(), lists[1].keys.begin() + 2, lists[1].keys.end());
  network net(5, lists);
  for (int block = 1; block <= 49; ++block)
  {
    net.mine(1);
    net.wait(60);
  }
  EXPECT_EQ(net.algorand.decisions.back(), 40u);
  net.algorand.create(lists[1], {40, make_block(40)});
  for (int block = 50; block <= 65; ++block)
  {
    net.mine(1);
    net.wait(60);
  }
  EXPECT_EQ(net.algorand.contracts.at(5966).latest.height, 45u);
  EXPECT_EQ(net.algorand.contracts.at(6000).latest.height, 60u);
  EXPECT_EQ(net.algorand.contracts.at(6000).before.height, 55u);
  for (const auto &one : net.members)
  {
    const size_t signed_ones = one->m_signed.size();
    ASSERT_GE(signed_ones, 12u);
    EXPECT_EQ(one->m_signed[signed_ones - 1].list, 2);
    EXPECT_EQ(one->m_signed[signed_ones - 3].list, 2);
    EXPECT_TRUE(one->m_signed[signed_ones - 3] == (signed_checkpoint{2, cryptonote::TESTNET, 50, make_block(50), 40, make_block(40)}));
    EXPECT_EQ(one->m_signed[signed_ones - 4].list, 1);
    EXPECT_EQ(one->m_signed[signed_ones - 4].height, 45u);
  }

  // a decision of the new contract below the list's first height means nothing to the nodes, but the votes go on from there
  network odd(1, {make_list(), make_list(2, 50, 6000)});
  odd.mine(59);
  odd.algorand.contracts.at(6000).latest = {45, make_block(45)};
  odd.algorand.contracts.at(6000).before = {40, make_block(40)};
  odd.wait(60);
  EXPECT_EQ(odd.members[0]->m_submitted, 0);
  EXPECT_EQ(odd.members[0]->m_votes, 1);

  // a key that is in no list, or in one that is not in force yet, does nothing
  std::vector<signer_list> later{make_list(1, 1000)};
  network early(1, later);
  early.mine(20);
  early.wait(100);
  EXPECT_EQ(early.members[0]->m_reads, 0);
  EXPECT_FALSE(early.members[0]->m_troubles.empty());
  member stranger(net.algorand, 6);
  stranger.look(net.now);
  EXPECT_EQ(stranger.m_reads, 0);
  EXPECT_FALSE(stranger.m_troubles.empty());
}
