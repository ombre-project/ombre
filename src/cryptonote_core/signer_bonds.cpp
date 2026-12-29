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

#include "signer_bonds.h"

#include <algorithm>
#include <set>
#include <unordered_set>

#include "blockchain_db/blockchain_db.h"
#include "common/base58.h"
#include "cryptonote_basic/cryptonote_basic_impl.h"
#include "cryptonote_basic/cryptonote_format_utils.h"
#include "device/device.hpp"
#include "misc_log_ex.h"
#include "ringct/rctOps.h"
#include "ringct/rctSigs.h"
#include "serialization/binary_archive.h"
#include "serialization/containers.h"
#include "serialization/crypto.h"
#include "serialization/pair.h"
#include "string_tools.h"

#undef MONERO_DEFAULT_LOG_CATEGORY
#define MONERO_DEFAULT_LOG_CATEGORY "checkpoints"

namespace
{
  constexpr size_t MOST_KNOWN = 10000;

  // the amounts are hidden in every transaction but a block reward
  uint64_t get_amount(const cryptonote::transaction &tx, uint64_t index, const crypto::key_derivation &derivation)
  {
    if (tx.vout[index].amount != 0)
      return tx.vout[index].amount;
    try
    {
      crypto::secret_key scalar;
      crypto::derivation_to_scalar(derivation, index, scalar);
      return rct::decodeRctSimple(tx.rct_signatures, rct::sk2rct(scalar), index, hw::get_device("default"));
    }
    catch (const std::exception&)
    {
      return 0;
    }
  }

  template<typename F>
  void for_each_key_image(const cryptonote::transaction &tx, F f)
  {
    for (const cryptonote::txin_v &in : tx.vin)
      if (in.type() == typeid(cryptonote::txin_to_key))
        f(boost::get<cryptonote::txin_to_key>(in).k_image);
  }
}

namespace cryptonote
{
  //---------------------------------------------------------------------------
  constexpr uint64_t signer_bonds::AGE;
  constexpr uint64_t signer_bonds::DEEPEST;
  constexpr size_t signer_bonds::MOST_OUTPUTS;
  //---------------------------------------------------------------------------
  const char *to_string(signer_bonds::state state)
  {
    switch (state)
    {
      case signer_bonds::state::good: return "good";
      case signer_bonds::state::missing: return "an output is not there, or less than 600 blocks old";
      case signer_bonds::state::spent: return "an output is spent";
      case signer_bonds::state::wrong: return "the proof is wrong, or the outputs hold too little";
      case signer_bonds::state::deep: return "an output is spent, and this block is too deep to see whether that was later";
      case signer_bonds::state::unknown: return "a transaction is missing";
    }
    return "unknown";
  }
  //---------------------------------------------------------------------------
  std::string signer_bonds::get_message(network_type nettype, uint8_t list, const signer_key &key)
  {
    const std::string network = nettype == MAINNET ? "mainnet" : nettype == TESTNET ? "testnet" : nettype == STAGENET ? "stagenet" : "fakechain";
    return "ombre-signer-bond:1:" + network + ":" + std::to_string(list) + ":" + epee::string_tools::pod_to_hex(key);
  }
  //---------------------------------------------------------------------------
  void signer_bonds::set_limits(uint64_t age, uint64_t deepest)
  {
    m_age = age;
    m_deepest = deepest;
  }
  //---------------------------------------------------------------------------
  bool signer_bonds::read(const signer_bond &text, network_type nettype, const std::string &message, bond &one, std::string &error)
  {
    static const std::string HEADER = "ReserveProofV2";
    address_parse_info info;
    if (!get_account_address_from_str(info, nettype, text.address) || info.is_subaddress || info.has_payment_id)
    {
      error = "it takes a primary address of this network";
      return false;
    }
    one.address = info.address;

    std::string blob;
    serializable_unordered_map<crypto::public_key, crypto::signature> spend_keys;
    if (text.proof.compare(0, HEADER.size(), HEADER) != 0 || !tools::base58::decode(text.proof.substr(HEADER.size()), blob))
    {
      error = "this is no " + HEADER;
      return false;
    }
    try
    {
      binary_archive<false> archive{epee::strspan<std::uint8_t>(blob)};
      if (!serialization::serialize_noeof(archive, one.outputs) || !serialization::serialize_noeof(archive, spend_keys) || !serialization::check_stream_state(archive))
        one.outputs.clear();
    }
    catch (const std::exception&)
    {
      one.outputs.clear();
    }
    if (one.outputs.empty() || one.outputs.size() > MOST_OUTPUTS)
    {
      error = "the proof must be for one to " + std::to_string(MOST_OUTPUTS) + " outputs";
      return false;
    }

    std::string signed_data = message;
    signed_data.append(reinterpret_cast<const char*>(&one.address), sizeof(one.address));
    for (const output &out : one.outputs)
    {
      const rct::key image = rct::ki2rct(out.key_image);
      if (image == rct::identity() || !rct::isInMainSubgroup(image))
      {
        error = "a key image is not valid";
        return false;
      }
      signed_data.append(reinterpret_cast<const char*>(&out.key_image), sizeof(out.key_image));
    }
    one.prefix_hash = crypto::cn_fast_hash(signed_data.data(), signed_data.size());
    if (spend_keys.size() != 1 || spend_keys.begin()->first != one.address.m_spend_public_key ||
        !crypto::check_signature(one.prefix_hash, one.address.m_spend_public_key, spend_keys.begin()->second))
    {
      error = "the proof is not for this address alone, or not for the message " + message;
      return false;
    }
    return true;
  }
  //---------------------------------------------------------------------------
  bool signer_bonds::init(network_type nettype, const std::vector<signer_list> &lists, std::string &error)
  {
    m_bonds.clear();
    m_known.clear();
    m_places.clear();
    for (const signer_list &list : lists)
    {
      std::set<std::pair<crypto::hash, uint64_t>> outputs;
      std::unordered_set<crypto::key_image> images;
      for (const auto &text : list.bonds)
      {
        bond one{list.bond, {}, {}, {}, false, false};
        std::string reason;
        if (text.first >= list.keys.size() || !read(text.second, nettype, get_message(nettype, list.number, list.keys[text.first]), one, reason))
        {
          error = "signer " + std::to_string(text.first) + " of list " + std::to_string(list.number) + ": " + reason;
          return false;
        }
        // the same coins make a good proof for each signer who has them
        for (const output &out : one.outputs)
        {
          if (!outputs.insert({out.txid, out.index}).second || !images.insert(out.key_image).second)
          {
            error = "signer " + std::to_string(text.first) + " of list " + std::to_string(list.number) + ": an output is there twice";
            return false;
          }
        }
        m_bonds.emplace(std::make_pair(list.number, text.first), std::move(one));
      }
    }
    return true;
  }
  //---------------------------------------------------------------------------
  // What wallet2::check_reserve_proof does, but only for outputs of the address itself.
  bool signer_bonds::check(const bond &one, const std::vector<transaction> &txs)
  {
    uint64_t sum = 0;
    for (size_t i = 0; i < one.outputs.size(); ++i)
    {
      const output &out = one.outputs[i];
      const transaction &tx = txs[i];
      crypto::public_key key;
      if (out.index >= tx.vout.size() || !get_output_public_key(tx.vout[out.index], key))
        return false;

      // the owner's view key and one of the transaction's keys make this secret
      std::vector<tx_extra_field> fields;
      parse_tx_extra(tx.extra, fields);
      std::vector<crypto::public_key> tx_keys;
      tx_extra_pub_key field;
      for (size_t n = 0; find_tx_extra_field_by_type(fields, field, n); ++n)
        tx_keys.push_back(field.pub_key);
      const std::vector<crypto::public_key> additional = get_additional_tx_pub_keys_from_extra(tx);
      if (out.index < additional.size())
        tx_keys.push_back(additional[out.index]);
      const bool shared = std::any_of(tx_keys.begin(), tx_keys.end(), [&one, &out](const crypto::public_key &tx_key) {
        return crypto::check_tx_proof(one.prefix_hash, one.address.m_view_public_key, crypto::pubkey_clear_torsion(tx_key), boost::none, out.shared_secret, out.shared_secret_sig, 2);
      });

      // with it, the output belongs to the address
      crypto::key_derivation derivation;
      crypto::public_key spend_key;
      const std::vector<const crypto::public_key*> ring{&key};
      if (!shared || !crypto::generate_key_derivation(out.shared_secret, rct::rct2sk(rct::I), derivation) ||
          !crypto::derive_subaddress_public_key(key, derivation, out.index, spend_key) || spend_key != one.address.m_spend_public_key ||
          !crypto::check_ring_signature(one.prefix_hash, out.key_image, ring, &out.key_image_sig))
        return false;
      sum += get_amount(tx, out.index, derivation);
    }
    return sum >= one.least;
  }
  //---------------------------------------------------------------------------
  signer_bonds::state signer_bonds::get_state(uint8_t list, uint8_t signer, const chain &end, const BlockchainDB &db, crypto::hash *incomplete)
  {
    const auto one = m_bonds.find({list, signer});
    if (one == m_bonds.end())
      return state::good;
    const auto known = m_known.find({end.id, signer});
    if (known != m_known.end())
      return known->second;
    const state found = look(one->second, end, db, incomplete);
    if (found == state::unknown || found == state::deep)
      return found; // the transactions may come yet, and the main chain may change
    if (m_known.size() >= MOST_KNOWN)
      m_known.clear();
    m_known[{end.id, signer}] = found;
    return found;
  }
  //---------------------------------------------------------------------------
  signer_bonds::state signer_bonds::look(bond &one, const chain &end, const BlockchainDB &db, crypto::hash *incomplete)
  {
    const uint64_t common = end.height - end.branch.size(); // the last block of this chain that is on the main chain
    const auto is_unknown = [incomplete](const block &b) {
      if (incomplete)
        *incomplete = get_block_hash(b);
      return state::unknown;
    };

    std::vector<transaction> txs(one.outputs.size());
    for (size_t i = 0; i < one.outputs.size(); ++i)
    {
      const crypto::hash &txid = one.outputs[i].txid;
      uint64_t tx_id = 0, height = 0;
      if (db.tx_exists(txid, tx_id) && (height = db.get_tx_block_height(txid)) <= common)
      {
        if (height + m_age > end.height)
          return state::missing;
        if (!one.checked)
          txs[i] = db.get_pruned_tx(txid);
        continue;
      }
      bool found = false;
      for (size_t n = 0; !found && common + 1 + n + m_age <= end.height; ++n)
      {
        const block &b = *end.branch[n];
        if (get_transaction_hash(b.miner_tx) == txid)
          txs[i] = b.miner_tx;
        else if (std::find(b.tx_hashes.begin(), b.tx_hashes.end(), txid) == b.tx_hashes.end())
          continue;
        else if (!one.checked && !end.get_transaction(txid, txs[i]))
          return is_unknown(b);
        found = true;
      }
      if (!found)
        return state::missing;
    }

    // a transaction with this ID is always the same one, so this is good for any chain
    if (!one.checked)
    {
      one.good = check(one, txs);
      one.checked = true;
    }
    if (!one.good)
      return state::wrong;

    std::vector<crypto::key_image> spent;
    for (const output &out : one.outputs)
      if (db.has_key_image(out.key_image))
        spent.push_back(out.key_image);
    if (!spent.empty() && db.height() - 1 - common > m_deepest)
      return state::deep;
    if (!spent.empty() && !are_spent_above(common, spent, db))
      return state::spent;

    for (const block *b : end.branch)
    {
      for (const crypto::hash &txid : b->tx_hashes)
      {
        transaction tx;
        if (!end.get_transaction(txid, tx))
          return is_unknown(*b);
        bool spends = false;
        for_each_key_image(tx, [&one, &spends](const crypto::key_image &image) {
          spends = spends || std::any_of(one.outputs.begin(), one.outputs.end(), [&image](const output &out) { return out.key_image == image; });
        });
        if (spends)
          return state::spent;
      }
    }
    return state::good;
  }
  //---------------------------------------------------------------------------
  // The database says whether the main chain has spent a key image, but not where. So this reads the blocks from the top down to
  // this height, and remembers what it has found.
  bool signer_bonds::are_spent_above(uint64_t height, const std::vector<crypto::key_image> &images, const BlockchainDB &db)
  {
    const uint64_t top = db.height() - 1;
    std::unordered_map<crypto::key_image, place*> wanted;
    uint64_t from = height;
    for (const crypto::key_image &image : images)
    {
      const auto known = m_places.find(image);
      if (known == m_places.end() || known->second.height > top || db.get_block_hash_from_height(known->second.height) != known->second.id)
        m_places[image] = {false, top, db.get_block_hash_from_height(top)};
      place &one = m_places[image];
      if (one.height <= height)
        return false;
      if (one.exact)
        continue;
      wanted[image] = &one;
      from = std::max(from, one.height);
    }
    for (uint64_t at = from; at > height && !wanted.empty(); --at)
    {
      const block b = db.get_block_from_height(at);
      for (const crypto::hash &txid : b.tx_hashes)
      {
        for_each_key_image(db.get_pruned_tx(txid), [&wanted, at, &b](const crypto::key_image &image) {
          const auto found = wanted.find(image);
          if (found == wanted.end())
            return;
          *found->second = {true, at, get_block_hash(b)};
          wanted.erase(found);
        });
      }
    }
    for (const auto &one : wanted)
      *one.second = {false, height, db.get_block_hash_from_height(height)};
    return wanted.empty();
  }
}
