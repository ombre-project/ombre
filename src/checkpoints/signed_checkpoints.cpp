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

#include "signed_checkpoints.h"

#include <algorithm>
#include <limits>
#include <stdexcept>
#include <boost/algorithm/string.hpp>
#include <sodium/core.h>
#include <sodium/crypto_core_ed25519.h>
#include <sodium/crypto_sign.h>

#include "common/util.h"
#include "file_io_utils.h"
#include "misc_log_ex.h"
#include "string_tools.h"
#include "string_tools_lexical.h"

#undef MONERO_DEFAULT_LOG_CATEGORY
#define MONERO_DEFAULT_LOG_CATEGORY "checkpoints"

namespace
{
  const std::string MAGIC = "OMBRNOT1";
  constexpr size_t BODY_SIZE = 90;       // magic, list, network, height, hash, and height and hash of the one before
  constexpr size_t PART_SIZE = 1 + 64;   // number of the signer, signature

  void put(std::string &blob, uint64_t value)
  {
    for (int i = 0; i < 64; i += 8)
      blob += static_cast<char>(value >> i);
  }

  void put(std::string &blob, const crypto::hash &hash)
  {
    blob.append(hash.data, sizeof(hash.data));
  }

  uint64_t get_number(const std::string &blob, size_t at)
  {
    uint64_t value = 0;
    for (int i = 7; i >= 0; --i)
      value = value << 8 | static_cast<uint8_t>(blob[at + i]);
    return value;
  }

  crypto::hash get_hash(const std::string &blob, size_t at)
  {
    crypto::hash hash;
    std::copy_n(blob.data() + at, sizeof(hash.data), hash.data);
    return hash;
  }

  // All nodes must agree on what is valid, because they block a peer that sends anything else. The releases of libsodium do
  // agree, up to 1.0.23. But its development branch also takes signatures whose first half has a part of small order, and the
  // owner of a key can make such ones. So this node refuses them itself: libsodium may change, and the nodes still agree.
  bool is_valid(const cryptonote::checkpoint_signature &signature, const std::string &message, const cryptonote::signer_key &key)
  {
    return crypto_sign_verify_detached(signature.data(), reinterpret_cast<const unsigned char*>(message.data()), message.size(), key.data()) == 0 &&
      crypto_core_ed25519_is_valid_point(signature.data()) == 1;
  }

  //! what is wrong with the signatures in a record, or nothing
  std::string get_fault(const cryptonote::checkpoint_record &record, const cryptonote::signer_list &list)
  {
    const std::string message = record.body.to_blob();
    for (const auto &signature : record.signatures)
    {
      if (signature.first >= list.keys.size())
        return "there is no signer " + std::to_string(signature.first);
      if (!is_valid(signature.second, message, list.keys[signature.first]))
        return "the signature of signer " + std::to_string(signature.first) + " is wrong";
    }
    return {};
  }

  std::string to_hex(const std::string &blob)
  {
    return epee::string_tools::buff_to_hex_nodelimer(blob);
  }

  //! the signers of a claim, one bit for each; signer_list::MOST_WITH_BONDS keeps this in a byte
  uint8_t get_set(const cryptonote::checkpoint_record &claim)
  {
    uint8_t set = 0;
    for (const auto &signature : claim.signatures)
      set |= 1 << signature.first;
    return set;
  }
}

namespace cryptonote
{
  //---------------------------------------------------------------------------
  constexpr size_t signer_list::MOST_WITH_BONDS;
  constexpr size_t signer_list::LEAST_EXEMPT;
  //---------------------------------------------------------------------------
  bool signer_list::from_string(const std::string &text, signer_list &list)
  {
    std::vector<std::string> fields, signers;
    boost::split(fields, text, boost::is_any_of(":"));
    const bool with_bonds = fields.size() == 6;
    uint64_t number = 0, threshold = 0, bond = 0;
    if ((fields.size() != 5 && !with_bonds) ||
        !epee::string_tools::get_xtype_from_string(number, fields[0]) || number > std::numeric_limits<uint8_t>::max() ||
        !epee::string_tools::get_xtype_from_string(list.first_height, fields[1]) ||
        !epee::string_tools::get_xtype_from_string(list.app_id, fields[2]) ||
        !epee::string_tools::get_xtype_from_string(threshold, fields[3]) || threshold > std::numeric_limits<uint8_t>::max())
      return false;
    if (with_bonds && (!epee::string_tools::get_xtype_from_string(bond, fields[4]) || bond == 0 || bond > MONEY_SUPPLY / COIN))
      return false;
    list.number = number;
    list.threshold = threshold;
    list.bond = bond * COIN;

    boost::split(signers, fields.back(), boost::is_any_of(","));
    list.keys.clear();
    list.bonds.clear();
    for (const std::string &signer : signers)
    {
      std::vector<std::string> parts;
      boost::split(parts, signer, boost::is_any_of("/"));
      const bool exempt = with_bonds ? parts.size() == 2 && parts[1] == "exempt" : parts.size() == 1;
      if (!exempt && !(with_bonds && parts.size() == 3))
        return false;
      if (!exempt)
        list.bonds[static_cast<uint8_t>(list.keys.size())] = {parts[1], parts[2]};
      list.keys.emplace_back();
      if (!epee::string_tools::hex_to_pod(parts[0], list.keys.back()) || list.keys.size() > std::numeric_limits<uint8_t>::max())
        return false;
    }
    return true;
  }
  //---------------------------------------------------------------------------
  size_t signer_list::count_exempt(const std::map<uint8_t, checkpoint_signature> &signatures) const
  {
    return std::count_if(signatures.begin(), signatures.end(),
      [this](const std::pair<const uint8_t, checkpoint_signature> &signature) { return bonds.count(signature.first) == 0; });
  }
  //---------------------------------------------------------------------------
  bool signer_list::is_enough(const std::map<uint8_t, checkpoint_signature> &signatures) const
  {
    return signatures.size() >= threshold && (bonds.empty() || count_exempt(signatures) >= LEAST_EXEMPT);
  }
  //---------------------------------------------------------------------------
  std::string signed_checkpoint::to_blob() const
  {
    std::string blob = MAGIC;
    blob += static_cast<char>(list);
    blob += static_cast<char>(network);
    put(blob, height);
    put(blob, hash);
    put(blob, prev_height);
    put(blob, prev_hash);
    return blob;
  }
  //---------------------------------------------------------------------------
  bool signed_checkpoint::operator==(const signed_checkpoint &other) const
  {
    return list == other.list && network == other.network && height == other.height && hash == other.hash &&
      prev_height == other.prev_height && prev_hash == other.prev_hash;
  }
  //---------------------------------------------------------------------------
  std::string checkpoint_record::to_blob() const
  {
    std::string blob = body.to_blob();
    blob += static_cast<char>(signatures.size());
    for (const auto &signature : signatures)
    {
      blob += static_cast<char>(signature.first);
      blob.append(signature.second.begin(), signature.second.end());
    }
    return blob;
  }
  //---------------------------------------------------------------------------
  bool checkpoint_record::from_blob(const std::string &blob, checkpoint_record &record)
  {
    if (blob.size() <= BODY_SIZE || blob.compare(0, MAGIC.size(), MAGIC) != 0)
      return false;
    const size_t count = static_cast<uint8_t>(blob[BODY_SIZE]);
    if (blob.size() != BODY_SIZE + 1 + count * PART_SIZE)
      return false;

    record.body.list = blob[8];
    record.body.network = blob[9];
    record.body.height = get_number(blob, 10);
    record.body.hash = get_hash(blob, 18);
    record.body.prev_height = get_number(blob, 50);
    record.body.prev_hash = get_hash(blob, 58);
    if (record.body.prev_height >= record.body.height)
      return false;

    record.signatures.clear();
    for (size_t at = BODY_SIZE + 1; at < blob.size(); at += PART_SIZE)
    {
      const uint8_t signer = blob[at];
      if (!record.signatures.empty() && signer <= record.signatures.rbegin()->first)
        return false; // ascending, so that there is one way only to write a record
      std::copy_n(blob.data() + at + 1, PART_SIZE - 1, record.signatures[signer].begin());
    }
    return true;
  }
  //---------------------------------------------------------------------------
  const char *to_string(checkpoint_state state)
  {
    switch (state)
    {
      case checkpoint_state::final: return "final";
      case checkpoint_state::pending: return "pending";
      case checkpoint_state::refused: return "refused";
    }
    return "unknown";
  }
  //---------------------------------------------------------------------------
  constexpr size_t signed_checkpoints::MOST_PER_PEER;
  constexpr size_t signed_checkpoints::MOST_PER_SIGNER;
  constexpr size_t signed_checkpoints::MOST_RELAYED;
  constexpr size_t signed_checkpoints::MOST_CLAIMS_RELAYED;
  //---------------------------------------------------------------------------
  signed_checkpoints::signed_checkpoints(): m_network(UNDEFINED), m_seen(0)
  {
  }
  //---------------------------------------------------------------------------
  // Where there is no list yet, signed checkpoints do nothing. A release that brings a list changes only this function. The
  // lists stay here when newer ones follow: the old list ends where the new one begins.
  std::vector<signer_list> signed_checkpoints::get_lists(network_type nettype)
  {
    std::vector<std::string> texts; // as `ombre-checkpoint-signer create-contract` prints them
    if (nettype == TESTNET)
      texts = {"1:0:782320480:3:"
          "6293bb2d26f8c2578ea6c28da86370112400f9a610b6fc3d4ace9c52021859e0,"
          "f5dba4107818526723a32b52e0186f23847c13ab7f8ddcb8b87ed0d03f9df29d,"
          "3b1ef6db6ab525e81205eb58b41fcca1ac40168ba4b23de562eeeda648fda38f,"
          "94a1915cf80170e47b33c86a1178cf47e54db6d8091c8003d8cacf1f79960bdc,"
          "a23519252359c5e06748227223bbb40fc981ddf43b0a6a060c5f1522bc8149c2"};

    std::vector<signer_list> lists(texts.size());
    for (size_t i = 0; i < texts.size(); ++i)
      if (!signer_list::from_string(texts[i], lists[i]))
        throw std::logic_error("Wrong format of a signer list: " + texts[i]);
    return lists;
  }
  //---------------------------------------------------------------------------
  bool signed_checkpoints::init(network_type nettype, std::vector<signer_list> lists)
  {
    if (sodium_init() < 0)
      return false;
    for (size_t i = 0; i < lists.size(); ++i)
    {
      const signer_list &list = lists[i];
      if (list.threshold == 0 || list.keys.size() < list.threshold || list.keys.size() > std::numeric_limits<uint8_t>::max())
        return false;
      for (size_t j = 0; j < list.keys.size(); ++j)
        if (crypto_core_ed25519_is_valid_point(list.keys[j].data()) != 1 || // no key at all, for example because of a typo
            std::find(list.keys.begin(), list.keys.begin() + j, list.keys[j]) != list.keys.begin() + j) // it would count twice
          return false;
      // The exempt signers alone must be enough. Otherwise spent bonds could stop the checkpoints.
      if (!list.bonds.empty() && (list.bond == 0 || list.keys.size() > signer_list::MOST_WITH_BONDS || list.bonds.rbegin()->first >= list.keys.size() ||
          list.keys.size() < list.bonds.size() + std::max<size_t>(list.threshold, signer_list::LEAST_EXEMPT)))
        return false;
      if (i > 0 && (list.number <= lists[i - 1].number || list.first_height <= lists[i - 1].first_height))
        return false;
    }

    const std::lock_guard<std::mutex> lock(m_mutex);
    m_network = static_cast<uint8_t>(nettype);
    m_lists = std::move(lists);
    return true;
  }
  //---------------------------------------------------------------------------
  const signer_list *signed_checkpoints::get_list(uint64_t height) const
  {
    const signer_list *in_force = NULL;
    for (const signer_list &list : m_lists)
      if (list.first_height <= height)
        in_force = &list;
    return in_force;
  }
  //---------------------------------------------------------------------------
  const signer_list *signed_checkpoints::get_list(const signed_checkpoint &checkpoint) const
  {
    const signer_list *list = checkpoint.network == m_network ? get_list(checkpoint.height) : NULL;
    return list && list->number == checkpoint.list ? list : NULL;
  }
  //---------------------------------------------------------------------------
  bool signed_checkpoints::is_in_force(const signed_checkpoint &checkpoint) const
  {
    const std::lock_guard<std::mutex> lock(m_mutex);
    return get_list(checkpoint) != NULL;
  }
  //---------------------------------------------------------------------------
  bool signed_checkpoints::has_valid_signatures(const checkpoint_record &record, std::string &reason) const
  {
    const std::lock_guard<std::mutex> lock(m_mutex);
    const signer_list *list = get_list(record.body);
    reason = list ? get_fault(record, *list) : "its signer list is not in force at its height";
    return reason.empty();
  }
  //---------------------------------------------------------------------------
  uint64_t signed_checkpoints::get_app_id(uint64_t height) const
  {
    const std::lock_guard<std::mutex> lock(m_mutex);
    const signer_list *list = get_list(height);
    return list ? list->app_id : 0;
  }
  //---------------------------------------------------------------------------
  boost::optional<signer_list> signed_checkpoints::find_list(uint64_t height) const
  {
    const std::lock_guard<std::mutex> lock(m_mutex);
    const signer_list *list = get_list(height);
    return list ? *list : boost::optional<signer_list>();
  }
  //---------------------------------------------------------------------------
  bool signed_checkpoints::may_follow(const signed_checkpoint &checkpoint) const
  {
    const std::lock_guard<std::mutex> lock(m_mutex);
    const signer_list *list = get_list(checkpoint);
    if (!list || list->bonds.empty())
      return true;
    const auto complete = m_complete.find(checkpoint.height);
    return complete != m_complete.end() && complete->second.body == checkpoint;
  }
  //---------------------------------------------------------------------------
  bool signed_checkpoints::allow(std::vector<clock::time_point> &events, clock::time_point now, size_t most)
  {
    events.erase(events.begin(), std::find_if(events.begin(), events.end(), [now](clock::time_point event) {
      return now - event < std::chrono::minutes(1);
    }));
    return events.size() < most;
  }
  //---------------------------------------------------------------------------
  signed_checkpoints::outcome signed_checkpoints::add(const std::string &blob, uint64_t tip, clock::time_point now, bool own)
  {
    // rule 1; that a peer sends too many is up to the caller
    checkpoint_record record;
    if (!checkpoint_record::from_blob(blob, record) || record.signatures.empty())
      return {verdict::wrong_format, "wrong format", {}, {}};
    const signed_checkpoint &body = record.body;

    const std::lock_guard<std::mutex> lock(m_mutex);

    // rule 2
    const signer_list *list = get_list(body);
    if (!list)
      return {verdict::ignored, "its signer list is not in force at its height", {}, {}};
    const auto last_one = m_complete.find(body.height);
    const bool more = !list->bonds.empty() && body.height == m_seen && last_one != m_complete.end() && last_one->second.body == body;
    if (body.height <= m_seen && !more)
      return {verdict::ignored, "it is not above the last complete checkpoint", {}, {}};

    for (const auto &out : m_out)
      if (out.first == list->number)
        record.signatures.erase(out.second);
    if (record.signatures.empty())
      return {verdict::ignored, "its signers have lost their bonds", {}, {}};
    if (more)
      return add_more(last_one->second, record, *list, now);

    // A complete checkpoint counts, whatever its signers have signed before: only its signatures must be valid. The ones that
    // are here already belong to it. Otherwise somebody with a stolen key could sign for the top block all the time, and the
    // real signer, for a block further down, would never be heard again.
    checkpoint_record known{body, get_known(body)};
    std::map<uint8_t, checkpoint_signature> all = known.signatures;
    all.insert(record.signatures.begin(), record.signatures.end());
    const bool enough = list->is_enough(all);
    const std::string message = body.to_blob();
    std::map<uint8_t, checkpoint_signature> fresh;
    bool again = false;
    std::string reason = "it brings nothing new";
    for (const auto &signature : record.signatures)
    {
      if (signature.first >= list->keys.size())
        return {verdict::wrong_signature, "there is no signer " + std::to_string(signature.first), {}, {}};
      signer_state &signer = m_signers[{list->number, signature.first}];
      const uint64_t last_height = signer.last ? signer.last->height : 0;
      const auto before = known.signatures.find(signature.first);
      const bool stored = before != known.signatures.end();
      if (stored && before->second == signature.second)
      {
        again = true;
        continue;
      }

      // rule 3
      if (!enough && !stored)
      {
        const char *why =
          body.height > tip ? "it is above this node's top block" :
          body.height < last_height ? "its signer has signed a higher one" :
          body.height == last_height && signer.alarmed == body.height ? "its signer has signed two blocks for this height" :
          body.height > last_height && !allow(signer.times, now, MOST_PER_SIGNER) ? "its signer signs too many" : NULL;
        if (why)
        {
          reason = why;
          if (own && body.height < last_height)
            MCLOG_RED(el::Level::Error, "global", "CHECKPOINT ALARM: this node's signer has signed block " << body.hash << " at height " << body.height
                << ", but signer " << std::to_string(signature.first) << " of list " << std::to_string(list->number) << " has signed block " << signer.last->hash
                << " at height " << last_height << " before. Somebody else may have this key.");
          continue;
        }
      }

      // rule 4
      if (!is_valid(signature.second, message, list->keys[signature.first]))
        return {verdict::wrong_signature, "the signature of signer " + std::to_string(signature.first) + " is wrong", {}, {}};
      if (stored)
        continue; // the owner of a key can make many valid signatures for one message; one is enough

      // rule 6
      if (signer.last && body.height == last_height)
      {
        if (signer.alarmed != body.height)
        {
          signer.alarmed = body.height;
          const checkpoint_record first{*signer.last, {{signature.first, signer.signature}}}, second{body, {signature}};
          MCLOG_RED(el::Level::Error, "global", "CHECKPOINT ALARM: signer " << std::to_string(signature.first) << " of list "
              << std::to_string(list->number) << " has signed two different checkpoints for height " << body.height << ", blocks "
              << signer.last->hash << " and " << body.hash << ". Somebody else may have this key.");
          MWARNING("The two signatures are " << to_hex(first.to_blob()) << " and " << to_hex(second.to_blob()));
        }
        reason = "its signer has signed two blocks for this height";
        if (!enough)
          continue;
      }
      fresh.insert(signature);
    }

    if (fresh.empty())
    {
      if (!own || !again || !allow(m_repeated, now, 1))
        return {verdict::ignored, reason, {}, {}};
      m_repeated.push_back(now);
      return {verdict::kept, {}, known.to_blob(), {}};
    }

    // rule 5: only what this node has verified itself goes on, but all of it
    if (!enough)
    {
      for (const auto &signature : fresh)
      {
        signer_state &signer = m_signers[{list->number, signature.first}];
        signer.last = body;
        signer.signature = signature.second;
        signer.times.push_back(now);
      }
    }
    known.signatures.insert(fresh.begin(), fresh.end());
    if (!list->is_enough(known.signatures))
      return {verdict::kept, {}, known.to_blob(), {}};

    const bool certain = list->count_exempt(known.signatures) >= list->threshold;
    if (certain)
      complete(known);
    else
    {
      // Nobody can judge a claim before its block is there. So each set of signers has a place of its own: one that has lost
      // its bonds cannot take the place of another one.
      claim &last = m_claims[{list->number, get_set(known)}];
      if (last.record.body.height >= body.height)
        return {verdict::ignored, "the same signers have signed a higher one", {}, {}};
      last = {known, false};
    }

    // Three stolen keys could make any number of complete checkpoints. All nodes that pass them on would cut each other
    // off (rule 1), so the rest waits for the 60-second sync, which sends the last one only. The claims of one set of signers
    // must not hold up those of another one, so each set has its own limit.
    std::vector<clock::time_point> &relayed = certain ? m_relayed : m_claims_relayed[{list->number, get_set(known)}];
    const bool relay = allow(relayed, now, certain ? MOST_RELAYED : MOST_CLAIMS_RELAYED);
    if (relay)
      relayed.push_back(now);
    return {certain ? verdict::complete : verdict::claimed, {}, relay ? known.to_blob() : std::string(), body};
  }
  //---------------------------------------------------------------------------
  // Three signatures are enough for this node, but not for somebody who asks it and does not trust it: without a chain of his
  // own, he cannot see whether a bond is spent. So he goes by the exempt signers, and theirs may be the fourth and the fifth.
  signed_checkpoints::outcome signed_checkpoints::add_more(checkpoint_record &last, const checkpoint_record &record, const signer_list &list, clock::time_point now)
  {
    const std::string message = record.body.to_blob();
    std::map<uint8_t, checkpoint_signature> fresh;
    for (const auto &signature : record.signatures)
    {
      if (signature.first >= list.keys.size())
        return {verdict::wrong_signature, "there is no signer " + std::to_string(signature.first), {}, {}};
      if (last.signatures.count(signature.first))
        continue;
      if (!is_valid(signature.second, message, list.keys[signature.first]))
        return {verdict::wrong_signature, "the signature of signer " + std::to_string(signature.first) + " is wrong", {}, {}};
      fresh.insert(signature);
    }
    if (fresh.empty())
      return {verdict::ignored, "it brings nothing new", {}, {}};
    last.signatures.insert(fresh.begin(), fresh.end());
    const bool relay = allow(m_more_relayed, now, MOST_RELAYED);
    if (relay)
      m_more_relayed.push_back(now);
    return {verdict::kept, {}, relay ? last.to_blob() : std::string(), {}};
  }
  //---------------------------------------------------------------------------
  std::map<uint8_t, checkpoint_signature> signed_checkpoints::get_known(const signed_checkpoint &checkpoint) const
  {
    std::map<uint8_t, checkpoint_signature> known;
    for (const auto &signer : m_signers)
      if (signer.first.first == checkpoint.list && signer.second.last && *signer.second.last == checkpoint)
        known[signer.first.second] = signer.second.signature;
    for (const auto &one : m_claims)
      if (one.second.record.body == checkpoint)
        known.insert(one.second.record.signatures.begin(), one.second.record.signatures.end());
    return known;
  }
  //---------------------------------------------------------------------------
  void signed_checkpoints::complete(const checkpoint_record &record)
  {
    m_seen = record.body.height;
    m_complete[m_seen] = record;
    for (auto it = m_claims.begin(); it != m_claims.end(); )
      it = it->second.record.body.height <= m_seen ? m_claims.erase(it) : std::next(it);
  }
  //---------------------------------------------------------------------------
  std::vector<checkpoint_record> signed_checkpoints::get_claims() const
  {
    const std::lock_guard<std::mutex> lock(m_mutex);
    std::vector<checkpoint_record> claims;
    for (const auto &one : m_claims)
      if (!one.second.dismissed)
        claims.push_back(one.second.record);
    std::sort(claims.begin(), claims.end(), [](const checkpoint_record &a, const checkpoint_record &b) { return a.body.height > b.body.height; });
    return claims;
  }
  //---------------------------------------------------------------------------
  void signed_checkpoints::accept(const checkpoint_record &claim)
  {
    const std::lock_guard<std::mutex> lock(m_mutex);
    if (claim.body.height <= m_seen) // otherwise another one has been faster
      return;
    // Keep verified signatures from `claim` even if a higher claim from the same signers replaced its slot meanwhile.
    checkpoint_record accepted = claim;
    const auto known = get_known(claim.body);
    accepted.signatures.insert(known.begin(), known.end());
    complete(accepted);
  }
  //---------------------------------------------------------------------------
  void signed_checkpoints::dismiss(const checkpoint_record &claim)
  {
    const std::lock_guard<std::mutex> lock(m_mutex);
    const auto it = m_claims.find({claim.body.list, get_set(claim)});
    if (it != m_claims.end() && it->second.record.body == claim.body)
      it->second.dismissed = true;
  }
  //---------------------------------------------------------------------------
  void signed_checkpoints::set_out(uint8_t list, std::set<uint8_t> signers)
  {
    const std::lock_guard<std::mutex> lock(m_mutex);
    m_out.clear();
    for (const uint8_t signer : signers)
      m_out.insert({list, signer});
  }
  //---------------------------------------------------------------------------
  uint64_t signed_checkpoints::get_last(std::string *record) const
  {
    const std::lock_guard<std::mutex> lock(m_mutex);
    if (m_complete.empty())
      return 0;
    if (record)
      *record = m_complete.rbegin()->second.to_blob();
    return m_complete.rbegin()->first;
  }
  //---------------------------------------------------------------------------
  checkpoint_record signed_checkpoints::find(const signed_checkpoint &checkpoint) const
  {
    const std::lock_guard<std::mutex> lock(m_mutex);
    const auto complete = m_complete.find(checkpoint.height);
    if (complete != m_complete.end() && complete->second.body == checkpoint)
      return complete->second;
    return {checkpoint, get_known(checkpoint)};
  }
  //---------------------------------------------------------------------------
  void signed_checkpoints::settle(const boost::optional<signed_checkpoint> &last_final, const boost::optional<signed_checkpoint> &pending)
  {
    const std::lock_guard<std::mutex> lock(m_mutex);
    // the last one at or under the final height stays, for the other nodes and for the next start
    uint64_t keep = 0;
    for (const auto &complete : m_complete)
      if (last_final && complete.first <= last_final->height)
        keep = complete.first;
    for (auto it = m_complete.begin(); it != m_complete.end(); )
    {
      // one above both may have come this moment, and nobody has judged it yet
      const bool replaced = it->first < keep || (it->first > keep && pending && it->first < pending->height);
      it = replaced ? m_complete.erase(it) : std::next(it);
    }
    for (auto it = m_claims.begin(); it != m_claims.end(); )
      it = last_final && it->second.record.body.height <= last_final->height ? m_claims.erase(it) : std::next(it);
    store();
  }
  //---------------------------------------------------------------------------
  void signed_checkpoints::refuse(const signed_checkpoint &checkpoint)
  {
    const std::lock_guard<std::mutex> lock(m_mutex);
    const auto it = m_complete.find(checkpoint.height);
    if (it != m_complete.end() && it->second.body == checkpoint)
      m_complete.erase(it);
    for (auto &one : m_claims)
      if (one.second.record.body == checkpoint)
        one.second.dismissed = true;
    store();
  }
  //---------------------------------------------------------------------------
  void signed_checkpoints::store()
  {
    std::string blob;
    for (const auto &complete : m_complete)
      blob += complete.second.to_blob();
    if (m_path.empty() || blob == m_stored)
      return;

    // the old file stays until the new one is whole
    const std::string path = m_path + ".new";
    std::error_code error;
    if (!epee::file_io_utils::save_string_to_file(path, blob))
      MERROR("Failed to write " << path);
    else if ((error = tools::replace_file(path, m_path)))
      MERROR("Failed to replace " << m_path << ": " << error.message());
    else
      m_stored = blob;
  }
  //---------------------------------------------------------------------------
  std::vector<signed_checkpoint> signed_checkpoints::load(const std::string &path)
  {
    const std::lock_guard<std::mutex> lock(m_mutex);
    m_path = path;
    std::string blob;
    if (!epee::file_io_utils::load_file_to_string(path, blob, 1024 * 1024))
      blob.clear();
    m_stored = blob;

    for (size_t at = 0; at < blob.size(); )
    {
      const size_t size = BODY_SIZE + 1 + (blob.size() - at > BODY_SIZE ? static_cast<uint8_t>(blob[at + BODY_SIZE]) * PART_SIZE : 0);
      checkpoint_record record;
      if (!checkpoint_record::from_blob(blob.substr(at, size), record))
      {
        MWARNING("The file " << path << " is damaged. The other nodes will send the last checkpoint again.");
        break;
      }
      at += size;

      const signer_list *list = get_list(record.body);
      if (!list)
      {
        MGINFO("The stored checkpoint at height " << record.body.height << " does not count any more: signer list "
            << std::to_string(record.body.list) << " is not in force there");
        continue;
      }
      if (!list->is_enough(record.signatures) || !get_fault(record, *list).empty())
      {
        MWARNING("The stored checkpoint at height " << record.body.height << " does not have enough valid signatures");
        continue;
      }
      m_complete[record.body.height] = record;
      m_seen = std::max(m_seen, record.body.height);
    }

    std::vector<signed_checkpoint> checkpoints;
    for (const auto &complete : m_complete)
      checkpoints.push_back(complete.second.body);
    return checkpoints;
  }
}
