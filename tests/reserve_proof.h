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
// Reserve proofs as wallet2::get_reserve_proof makes them, for tests that have the keys and the outputs, but no wallet

#pragma once

#include <cstdint>
#include <functional>
#include <sstream>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

#include "common/base58.h"
#include "crypto/crypto.h"
#include "cryptonote_basic/account.h"
#include "cryptonote_basic/cryptonote_format_utils.h"
#include "cryptonote_basic/subaddress_index.h"
#include "device/device.hpp"
#include "ringct/rctOps.h"
#include "serialization/binary_archive.h"
#include "serialization/containers.h"
#include "serialization/crypto.h"
#include "serialization/pair.h"
#include "wallet/wallet2.h"

namespace reserve_proof
{
  typedef tools::wallet2::reserve_proof_entry entry;

  struct output
  {
    crypto::hash txid;
    cryptonote::transaction tx;
    uint64_t index;
  };

  //! which address of the wallet has got the outputs, and whether the proof says so, as the wallet's do
  struct address
  {
    cryptonote::subaddress_index index;
    bool named;
  };
  constexpr address PRIMARY{{0, 0}, true};

  inline crypto::key_image get_key_image(const cryptonote::account_keys &keys, const output &one, const address &to = PRIMARY, cryptonote::keypair *output_key = NULL)
  {
    hw::device &device = hw::get_device("default");
    const std::unordered_map<crypto::public_key, cryptonote::subaddress_index> spend_keys{{device.get_subaddress(keys, to.index).m_spend_public_key, to.index}};
    crypto::public_key key;
    cryptonote::keypair ephemeral;
    crypto::key_image image;
    if (!cryptonote::get_output_public_key(one.tx.vout.at(one.index), key) ||
        !cryptonote::generate_key_image_helper(keys, spend_keys, key, cryptonote::get_tx_pub_key_from_extra(one.tx), cryptonote::get_additional_tx_pub_keys_from_extra(one.tx),
          one.index, ephemeral, image, device))
      throw std::runtime_error("no key image: is this output his?");
    if (output_key)
      *output_key = ephemeral;
    return image;
  }

  /**
   * @param change puts something else into the proof before it is signed: whoever has the keys can sign anything
   */
  inline std::string make(const cryptonote::account_keys &keys, const std::string &message, const std::vector<output> &outputs,
      const std::function<void(std::vector<entry>&)> &change = {}, const address &to = PRIMARY)
  {
    std::vector<entry> entries(outputs.size());
    std::vector<cryptonote::keypair> output_keys(outputs.size());
    for (size_t i = 0; i < outputs.size(); ++i)
    {
      entries[i].txid = outputs[i].txid;
      entries[i].index_in_tx = outputs[i].index;
      entries[i].key_image = get_key_image(keys, outputs[i], to, &output_keys[i]);
    }
    if (change)
      change(entries);

    std::string data = message;
    data.append(reinterpret_cast<const char*>(&keys.m_account_address), sizeof(keys.m_account_address));
    for (const entry &one : entries)
      data.append(reinterpret_cast<const char*>(&one.key_image), sizeof(one.key_image));
    const crypto::hash hash = crypto::cn_fast_hash(data.data(), data.size());

    for (size_t i = 0; i < outputs.size(); ++i)
    {
      const std::vector<crypto::public_key> additional = cryptonote::get_additional_tx_pub_keys_from_extra(outputs[i].tx);
      const crypto::public_key tx_key = crypto::pubkey_clear_torsion(additional.empty() ? cryptonote::get_tx_pub_key_from_extra(outputs[i].tx) : additional.at(outputs[i].index));
      entry &one = entries[i];
      one.shared_secret = rct::rct2pk(rct::scalarmultKey(rct::pk2rct(tx_key), rct::sk2rct(keys.m_view_secret_key)));
      crypto::generate_tx_proof(hash, keys.m_account_address.m_view_public_key, tx_key, boost::none, one.shared_secret, keys.m_view_secret_key, one.shared_secret_sig);
      crypto::generate_ring_signature(hash, get_key_image(keys, outputs[i], to), std::vector<const crypto::public_key*>{&output_keys[i].pub}, output_keys[i].sec, 0, &one.key_image_sig);
    }

    std::vector<std::pair<crypto::public_key, crypto::signature>> spend_keys; // the wallet has a map, which is written in the same way
    const auto sign = [&hash, &spend_keys](const crypto::public_key &key, const crypto::secret_key &secret) {
      spend_keys.push_back({key, {}});
      crypto::generate_signature(hash, key, secret, spend_keys.back().second);
    };
    sign(keys.m_account_address.m_spend_public_key, keys.m_spend_secret_key);
    if (!to.index.is_zero() && to.named)
    {
      const rct::key more = rct::sk2rct(hw::get_device("default").get_subaddress_secret_key(keys.m_view_secret_key, to.index));
      const rct::key spend = rct::sk2rct(keys.m_spend_secret_key);
      rct::key secret;
      sc_add(secret.bytes, more.bytes, spend.bytes);
      sign(rct::rct2pk(rct::scalarmultBase(secret)), rct::rct2sk(secret));
    }

    std::ostringstream stream;
    binary_archive<true> archive(stream);
    if (!::serialization::serialize_noeof(archive, entries) || !::serialization::serialize_noeof(archive, spend_keys))
      throw std::runtime_error("the proof cannot be written");
    return "ReserveProofV2" + tools::base58::encode(stream.str());
  }
}
