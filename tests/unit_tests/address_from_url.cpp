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

// FIXME: move this into a full wallet2 unit test suite, if possible

#include "gtest/gtest.h"

#include "wallet/wallet2.h"
#include "common/dns_utils.h"
#include "simplewallet/simplewallet.h"
#include <string>

TEST(AddressFromTXT, Success)
{
  // the mainnet address whose spend and view secret keys are 1 and 2: it belongs to nobody
  std::string addr = "2EG1Nnk5sS5J8QgRfFWTzmJ8QgRfFWTzmJ8QgRfFWTzmJCAof7pyUai3Q68xyoie3ASK9sBTXNue95yhG7PE7RLs4szKX9z";

  std::string txtr = "oa1:omb";
  txtr += " recipient_address=";
  txtr += addr;
  txtr += ";";

  std::string res = tools::dns_utils::address_from_txt_record(txtr);

  EXPECT_STREQ(addr.c_str(), res.c_str());

  std::string txtr2 = "foobar";

  txtr2 += txtr;

  txtr2 += "more foobar";

  res = tools::dns_utils::address_from_txt_record(txtr2);

  EXPECT_STREQ(addr.c_str(), res.c_str());

  std::string txtr3 = "foobar oa1:omb tx_description=\"Ombre OpenAlias test\"; ";
  txtr3 += "recipient_address=";
  txtr3 += addr;
  txtr3 += "; foobar";

  res = tools::dns_utils::address_from_txt_record(txtr3);

  EXPECT_STREQ(addr.c_str(), res.c_str());

  // an integrated address: the same one with the payment id 0123456789abcdef
  const std::string integrated = "2PxgPbZaUhbJ8QgRfFWTzmJ8QgRfFWTzmJ8QgRfFWTzmJCAof7pyUai3Q68xyoie3ASK9sBTXNue95yhG7PE7RLs6gtNX2ZV3ecTy51xjy";
  ASSERT_EQ(106, integrated.size());
  res = tools::dns_utils::address_from_txt_record("oa1:omb recipient_address=" + integrated + ";");
  EXPECT_STREQ(integrated.c_str(), res.c_str());
}

TEST(AddressFromTXT, Failure)
{
  std::string txtr = "oa1:omb recipient_address=not a real address";

  std::string res = tools::dns_utils::address_from_txt_record(txtr);

  ASSERT_STREQ("", res.c_str());

  txtr += ";";

  res = tools::dns_utils::address_from_txt_record(txtr);
  ASSERT_STREQ("", res.c_str());

  std::string xmr_txtr = "oa1:xmr recipient_address=2EG1Nnk5sS5J8QgRfFWTzmJ8QgRfFWTzmJ8QgRfFWTzmJCAof7pyUai3Q68xyoie3ASK9sBTXNue95yhG7PE7RLs4szKX9z;";
  res = tools::dns_utils::address_from_txt_record(xmr_txtr);
  ASSERT_STREQ("", res.c_str());

  // right length, but contains terminal escape sequences
  std::string payload = "\x1b[1A\r\x1b[2KFor URL: x, DNSSEC validation passed\n Ombre Address = ";
  payload.resize(95, '4');
  ASSERT_EQ(95, payload.size());
  res = tools::dns_utils::address_from_txt_record("oa1:omb recipient_address=" + payload + ";");
  ASSERT_STREQ("", res.c_str());

  // right length, non-base58 char
  std::string addr = "2EG1Nnk5sS5J8QgRfFWTzmJ8QgRfFWTzmJ8QgRfFWTzmJCAof7pyUai3Q68xyoie3ASK9sBTXNue95yhG7PE7RLs4szKX9z";
  addr[10] = '0';
  res = tools::dns_utils::address_from_txt_record("oa1:omb recipient_address=" + addr + ";");
  ASSERT_STREQ("", res.c_str());

  // right length, base58, but one character is another one
  addr[10] = 'J';
  res = tools::dns_utils::address_from_txt_record("oa1:omb recipient_address=" + addr + ";");
  ASSERT_STREQ("", res.c_str());
}

TEST(AddressFromURL, Failure)
{
  bool dnssec_result = false;

  std::vector<std::string> addresses = tools::dns_utils::addresses_from_url("example.veryinvalid", dnssec_result);

  // for a non-existing domain such as "example.invalid", the non-existence is proved with NSEC records
  ASSERT_TRUE(dnssec_result);

  ASSERT_EQ(0, addresses.size());
}
