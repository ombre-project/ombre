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

#include "signer.h"

#include <algorithm>
#ifndef _WIN32
#include <fcntl.h>
#include <unistd.h>
#endif
#include <boost/algorithm/string/trim.hpp>
#include <boost/filesystem.hpp>

#include "common/util.h"
#include "file_io_utils.h"
#include "misc_log_ex.h"
#include "string_tools.h"

#undef MONERO_DEFAULT_LOG_CATEGORY
#define MONERO_DEFAULT_LOG_CATEGORY "signer"

namespace
{
  std::string to_text(uint64_t height, const crypto::hash &hash)
  {
    return "block " + epee::string_tools::pod_to_hex(hash) + " at height " + std::to_string(height);
  }

#ifndef _WIN32
  bool sync(const std::string &path)
  {
    const int file = ::open(path.c_str(), O_RDONLY | O_CLOEXEC);
    const bool synced = file >= 0 && ::fsync(file) == 0;
    if (file >= 0)
      ::close(file);
    return synced;
  }
#endif

  //! writes a file so that it is on the disk when this returns, and the old one is there until then
  bool store(const std::string &path, const std::string &text)
  {
    const std::string fresh = path + ".new";
    if (!epee::file_io_utils::save_string_to_file(fresh, text))
      return false;
#ifdef _WIN32
    return !tools::replace_file(fresh, path);
#else
    const std::string folder = boost::filesystem::path(path).parent_path().string();
    return sync(fresh) && !tools::replace_file(fresh, path) && sync(folder.empty() ? "." : folder);
#endif
  }
}

namespace checkpoint_signer
{
  using cryptonote::checkpoint_record;
  using cryptonote::checkpoint_state;
  using cryptonote::signed_checkpoint;
  using cryptonote::signer_list;
  //---------------------------------------------------------------------------
  constexpr std::chrono::minutes troubles::AGAIN;
  constexpr uint64_t signer::BLOCKS;
  constexpr std::chrono::seconds signer::TURN;
  //---------------------------------------------------------------------------
  void troubles::set(const std::string &subject, const std::string &text, clock::time_point now)
  {
    const auto known = m_troubles.find(subject);
    if (known != m_troubles.end() && known->second.text == text && now - known->second.logged < AGAIN)
      return;
    m_troubles[subject] = {text, now};
    MCWARNING("global", text);
  }
  //---------------------------------------------------------------------------
  void troubles::clear(const std::string &subject)
  {
    const auto known = m_troubles.find(subject);
    if (known == m_troubles.end())
      return;
    MGINFO("This is over: " << known->second.text);
    m_troubles.erase(known);
  }
  //---------------------------------------------------------------------------
  bool signed_file::load(const signer_key_pair &key)
  {
    boost::system::error_code error;
    if (!boost::filesystem::exists(m_path, error))
      return !error || error == boost::system::errc::no_such_file_or_directory;
    std::string text, blob;
    checkpoint_record record;
    if (!epee::file_io_utils::load_file_to_string(m_path, text, 4096))
      return false;
    boost::trim(text);
    if (!epee::string_tools::parse_hexstr_to_binbuff(text, blob) || !checkpoint_record::from_blob(blob, record) ||
        record.signatures.size() != 1 || record.signatures.begin()->second != key.sign(record.body.to_blob()))
      return false;
    m_last = record;
    return true;
  }
  //---------------------------------------------------------------------------
  boost::optional<checkpoint_record> signed_file::sign(const signer_key_pair &key, uint8_t number, const signed_checkpoint &checkpoint, std::string &error)
  {
    // A new list may begin below what he has signed under the old one, and there the new one counts
    if (m_last && m_last->body != checkpoint && (checkpoint.list < m_last->body.list ||
        (checkpoint.list == m_last->body.list && checkpoint.height <= m_last->body.height)))
    {
      error = "he has signed " + to_text(m_last->body.height, m_last->body.hash) + " already";
      return boost::none;
    }
    const checkpoint_record record{checkpoint, {{number, key.sign(checkpoint.to_blob())}}};
    if (!store(m_path, epee::string_tools::buff_to_hex_nodelimer(record.to_blob()) + "\n"))
    {
      error = "the file " + m_path + " cannot be written";
      return boost::none;
    }
    m_last = record;
    return record;
  }
  //---------------------------------------------------------------------------
  uint64_t signer::get_round(uint64_t top)
  {
    return top < BLOCKS ? 0 : (top - BLOCKS) / BLOCKS * BLOCKS;
  }
  //---------------------------------------------------------------------------
  unsigned signer::get_turn(size_t number, uint64_t height)
  {
    return (number + height / BLOCKS) % CONTRACT_SIGNERS;
  }
  //---------------------------------------------------------------------------
  signer::signer(node &ombred, contract &algorand, troubles &complaints, signed_file &file, const signer_key_pair &key,
      cryptonote::network_type nettype, std::vector<signer_list> lists, clock::duration turn):
    m_node(ombred),
    m_contract(algorand),
    m_troubles(complaints),
    m_file(file),
    m_key(key),
    m_network(static_cast<uint8_t>(nettype)),
    m_lists(std::move(lists)),
    m_turn(turn),
    m_round(0),
    m_complete(false)
  {
  }
  //---------------------------------------------------------------------------
  const signer_list *signer::get_list(uint64_t height) const
  {
    const signer_list *in_force = NULL;
    for (const signer_list &list : m_lists)
      if (list.first_height <= height)
        in_force = &list;
    return in_force;
  }
  //---------------------------------------------------------------------------
  size_t signer::get_number(const signer_list &list) const
  {
    return std::find(list.keys.begin(), list.keys.end(), m_key.get_public()) - list.keys.begin();
  }
  //---------------------------------------------------------------------------
  boost::optional<signed_checkpoint> signer::get_decision(const signer_list &list, const contract_state &state) const
  {
    if (!state.has_decision() || get_list(state.latest.height) != &list)
      return boost::none;
    return signed_checkpoint{list.number, m_network, state.latest.height, state.latest.hash, state.before.height, state.before.hash};
  }
  //---------------------------------------------------------------------------
  void signer::check_progress(const signer_list &list, const contract_state &state, uint64_t round, clock::time_point now) const
  {
    // One height may be left out when blocks come very fast. The contract of a new list may be older than the list.
    if (round >= 3 * BLOCKS && std::max(state.latest.height, list.first_height) <= round - 3 * BLOCKS)
      m_troubles.set("progress", "The signers have not decided on any block since height " + std::to_string(state.latest.height) +
          ". It takes three of them who vote for the same one" + (list.bonds.empty() ? "." : ", and two of these without a bond."), now);
    else
      m_troubles.clear("progress");
  }
  //---------------------------------------------------------------------------
  void signer::set_pause(const pause_limit &limit, const boost::optional<block_ref> &confirmed)
  {
    m_pause = limit;
    m_confirmed = confirmed;
  }
  //---------------------------------------------------------------------------
  bool signer::is_long_pause(const contract_state &state, const node::info &info) const
  {
    return info.top > std::max(state.latest.height, info.final_height) + m_pause.blocks;
  }
  //---------------------------------------------------------------------------
  bool signer::check_pause(const contract_state &state, const node::info &info, clock::time_point now) const
  {
    if (!is_long_pause(state, info))
    {
      m_troubles.clear("pause");
      return true;
    }

    const uint64_t decided = std::max(state.latest.height, info.final_height);
    const bool old = m_confirmed && m_confirmed->height + m_pause.blocks < info.top; // so is every block up to the last decision
    if (m_confirmed && !old)
    {
      if (is_on_main_chain(m_confirmed->height, m_confirmed->hash))
      {
        m_troubles.clear("pause");
        return true;
      }
      m_troubles.set("pause", "After the long pause since height " + std::to_string(decided) + ", this signer does not vote: ombred does not have the confirmed " +
          to_text(m_confirmed->height, m_confirmed->hash) + " on its main chain.", now);
      return false;
    }
    if (info.followed_time >= m_pause.seconds)
    {
      m_troubles.clear("pause");
      return true;
    }
    m_troubles.set("pause", "After the long pause since height " + std::to_string(decided) + ", this signer does not vote yet: ombred has not followed its chain block "
        "by block for long enough. " + (old ? "The confirmed block is too old. " : "") + "It takes another " + std::to_string((m_pause.seconds - info.followed_time + 3599) / 3600) +
        " h, or --confirm-block, see docs/CHECKPOINT_SIGNER.md.", now);
    return false;
  }
  //---------------------------------------------------------------------------
  bool signer::is_on_main_chain(uint64_t height, const crypto::hash &hash) const
  {
    crypto::hash found;
    return m_node.get_block_hash(height, found) && found == hash;
  }
  //---------------------------------------------------------------------------
  void signer::look(clock::time_point now)
  {
    node::info info;
    if (!m_node.get_info(info))
      return;

    const uint64_t round = get_round(info.top);
    const signer_list *list = get_list(round);
    const size_t number = list ? get_number(*list) : 0;
    if (!list || number >= list->keys.size())
    {
      m_troubles.set("list", list ? "This key is not in signer list " + std::to_string(list->number) + ", which is in force now" :
          std::string("No signer list is in force yet"), now);
      return;
    }
    m_troubles.clear("list");

    if (!m_list || *m_list != list->number)
    {
      // another list has another contract
      m_list = list->number;
      m_state = boost::none;
      m_voted = boost::none;
      m_next_read = now;
    }
    if (info.synchronized && round != m_round)
    {
      m_round = round;
      m_round_began = now;
      m_my_turn = now + m_turn * get_turn(number, round);
      m_next_read = std::min(m_next_read, m_my_turn);
    }

    const bool fresh = now >= m_next_read;
    if (fresh)
      read_contract(*list, now);
    if (!m_state)
      return;

    const boost::optional<signed_checkpoint> decision = get_decision(*list, *m_state);
    if (decision)
      follow(*list, number, *decision, info, now);

    if (!info.synchronized)
      m_troubles.set("sync", "ombred is not synchronized, so this signer does not vote", now);
    else
      m_troubles.clear("sync");
    if (info.refused_height)
      m_troubles.set("refused", "ombred refuses a chain with more work, up to height " + std::to_string(info.refused_height) + ". Compare your chain with the other signers.", now);
    else
      m_troubles.clear("refused");
    if (!is_long_pause(*m_state, info))
      m_troubles.clear("pause");

    // The state must be of this turn: three others may have settled it already, and then this vote is not needed
    if (fresh && m_read >= m_my_turn && m_state->latest.height < round && info.synchronized)
      vote(*list, number, info, now);
  }
  //---------------------------------------------------------------------------
  void signer::read_contract(const signer_list &list, clock::time_point now)
  {
    contract_state state;
    m_next_read = now + m_turn;
    if (!m_contract.read(list, state))
      return;
    // The contract never goes back, but the operators may lag behind what they have shown before
    if (m_state && state.latest.height < m_state->latest.height)
      return;
    m_state = state;
    m_read = now;
    check_progress(list, state, m_round, now);

    if (state.latest.height >= m_round)
      m_next_read = now + m_turn * 30;            // settled. This is for an ombred that gets no blocks any more.
    else if (now < m_my_turn)
      m_next_read = m_my_turn;
    else if (now >= m_round_began + m_turn * 12)  // there are not enough votes, so nothing is urgent
      m_next_read = now + m_turn * 3;
  }
  //---------------------------------------------------------------------------
  void signer::follow(const signer_list &list, size_t number, const signed_checkpoint &decision, const node::info &info, clock::time_point now)
  {
    if (!m_decision || *m_decision != decision)
    {
      m_decision = decision;
      m_decided = now;
      m_complete = false;
      m_next_submit = now;
    }
    // ombred keeps complete checkpoints only; and it may have lost its data
    const bool known = info.final_height >= decision.height || info.pending_height == decision.height;
    if (m_complete && !known)
    {
      m_complete = false;
      m_next_submit = now;
    }
    if (m_complete || now < m_next_submit)
      return;

    const std::string block = to_text(decision.height, decision.hash);
    const bool signed_before = m_file.get_last() && m_file.get_last()->body == decision;
    checkpoint_state state = checkpoint_state::pending;
    uint64_t signatures = 0;
    m_next_submit = now + m_turn;
    if (!m_node.submit(signed_before ? *m_file.get_last() : checkpoint_record{decision, {}}, state, signatures))
      return;

    // With bonds, ombred does not take the contract's word, which says nothing about whose votes have decided. It follows
    // signatures that count, so they have to come first: for a block that ombred has, or one that this signer has voted for,
    // even if ombred has left it meanwhile.
    const bool with_bonds = !list.bonds.empty();
    const bool voted = with_bonds && m_voted && *m_voted == block_ref{decision.height, decision.hash};
    const bool ready = !signed_before && (state == checkpoint_state::final || (with_bonds && state == checkpoint_state::pending));
    const bool here = ready && is_on_main_chain(decision.height, decision.hash) && is_on_main_chain(decision.prev_height, decision.prev_hash);
    if (ready && !here && state == checkpoint_state::final)
      return;
    if (ready && (here || voted))
    {
      std::string error;
      const boost::optional<checkpoint_record> record = m_file.sign(m_key, static_cast<uint8_t>(number), decision, error);
      if (!record)
      {
        m_troubles.set("signature", "This signer does not sign " + block + ": " + error, now);
        m_next_submit = now + m_turn * 6;
        return;
      }
      m_troubles.clear("signature");
      if (!m_node.submit(*record, state, signatures))
        return;
      MGINFO("Signed " << block << ", " << signatures << (signatures == 1 ? " signature" : " signatures") << " so far");
    }

    switch (state)
    {
      case checkpoint_state::final:
        m_troubles.clear("decision");
        m_complete = signatures >= list.threshold;
        m_next_submit = now + m_turn * 6;         // then ombred passes the signature on again
        break;
      case checkpoint_state::pending:
        if (!with_bonds || (!signed_before && !here && !voted))
          m_troubles.set("decision", "The signers have decided on " + block + ", which ombred does not have on its main chain yet", now);
        else if (now >= m_decided + m_turn * 12)
          m_troubles.set("decision", "The signers have decided on " + block + ", but ombred still has too few signatures that count for it", now);
        break;
      case checkpoint_state::refused:
        m_troubles.set("decision", "ombred refuses the signers' decision on " + block + ": its log says why. "
            "Either ombred follows a wrong chain, or somebody else has keys of three signers.", now);
        m_next_submit = now + m_turn * 6;
        break;
    }
  }
  //---------------------------------------------------------------------------
  void signer::vote(const signer_list &list, size_t number, const node::info &info, clock::time_point now)
  {
    if (!check_pause(*m_state, info, now))
      return;
    if (list.bonds.count(number))
    {
      bool counts = false;
      std::string reason;
      const bool known = m_node.get_bond(m_round, m_key.get_public(), counts, reason);
      if (!known || !counts)
      {
        m_troubles.set("bond", "This signer's bond does not count, so he does not vote: " + (known ? reason : "ombred does not know him"), now);
        return;
      }
      m_troubles.clear("bond");
    }
    block_ref block{m_round, {}};
    if (!m_node.get_block_hash(m_round, block.hash))
      return;
    if (!is_on_main_chain(m_state->latest.height, m_state->latest.hash))
    {
      m_troubles.set("vote", "ombred does not have " + to_text(m_state->latest.height, m_state->latest.hash) +
          " on its main chain, on which the signers have decided, so this signer does not vote", now);
      return;
    }
    m_troubles.clear("vote");
    if (m_state->votes[number] == block || (m_voted && *m_voted == block && now < m_vote_void))
      return;

    std::string id;
    if (!m_contract.vote(list, m_state->latest.hash, block, id))
      return;
    MGINFO("Voted for " << to_text(block.height, block.hash) << ", transaction " << id);
    m_voted = block;
    m_vote_void = now + m_turn * 9;
    // It takes Algorand some seconds, and nothing is settled before the third signer's turn
    m_next_read = std::max(now + m_turn / 2, m_round_began + m_turn * 5 / 2);
  }
}
