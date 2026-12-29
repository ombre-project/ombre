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

#include "chain_watch.h"

#include <algorithm>

#include "common/util.h"
#include "cryptonote_config.h"
#include "file_io_utils.h"
#include "misc_log_ex.h"

#undef MONERO_DEFAULT_LOG_CATEGORY
#define MONERO_DEFAULT_LOG_CATEGORY "blockchain"

namespace
{
  const std::string MAGIC = "OMBRWAT1";
  constexpr size_t NUMBER_SIZE = 8;
  constexpr size_t HASH_SIZE = sizeof(crypto::hash);
  constexpr size_t HEAD_SIZE = 8 + 4 * NUMBER_SIZE + HASH_SIZE;          // magic, count, followed since, top, firm block
  constexpr size_t MARK_SIZE = 2 * NUMBER_SIZE + HASH_SIZE;              // height, hash, since

  // The idle loop comes every second. After a longer time the machine was asleep, or the node had no time for its peers.
  constexpr std::chrono::milliseconds LONGEST_TICK{10000};

  // With ten hours, these are a minute and ten minutes. With the few seconds that tests take, it looks at every tick.
  constexpr uint64_t LOOKS = 600;  // within the time for which it must have had a block
  constexpr uint64_t WINDOW = 10;  // looks from one file to the next, and over which the blocks that come "at once" are counted

  constexpr uint64_t JUMP = 6;     // part of the limit: no node gets 100 blocks within ten minutes, unless it has to catch up

  void put(std::string &blob, uint64_t value)
  {
    for (int i = 0; i < 64; i += 8)
      blob += static_cast<char>(value >> i);
  }

  uint64_t get_number(const std::string &blob, size_t &at)
  {
    uint64_t value = 0;
    for (int i = 7; i >= 0; --i)
      value = value << 8 | static_cast<uint8_t>(blob[at + i]);
    at += NUMBER_SIZE;
    return value;
  }

  crypto::hash get_hash(const std::string &blob, size_t &at)
  {
    crypto::hash hash;
    std::copy_n(blob.data() + at, HASH_SIZE, hash.data);
    at += HASH_SIZE;
    return hash;
  }
}

namespace cryptonote
{
  //---------------------------------------------------------------------------
  chain_watch::chain_watch():
    m_blocks(OMBRE_REORG_LIMIT_BLOCKS),
    m_seconds(OMBRE_REORG_LIMIT_SECONDS),
    m_count(0),
    m_in_touch(false),
    m_firm_height(0),
    m_firm_hash(crypto::null_hash),
    m_top(0),
    m_looked(0),
    m_written(0),
    m_followed_since(0)
  {
  }
  //---------------------------------------------------------------------------
  void chain_watch::set_limit(uint64_t blocks, uint64_t seconds)
  {
    const std::lock_guard<std::mutex> lock(m_mutex);
    m_blocks = blocks;
    m_seconds = seconds;
  }
  //---------------------------------------------------------------------------
  uint64_t chain_watch::get_time() const
  {
    return std::chrono::duration_cast<std::chrono::seconds>(m_count).count();
  }
  //---------------------------------------------------------------------------
  uint64_t chain_watch::get_interval() const
  {
    return m_seconds / LOOKS;
  }
  //---------------------------------------------------------------------------
  bool chain_watch::tick(clock::time_point now, bool in_touch)
  {
    const std::lock_guard<std::mutex> lock(m_mutex);
    const bool back = in_touch && !m_in_touch;
    if (in_touch && !back && now > m_last_tick)
      m_count += std::min(std::chrono::duration_cast<std::chrono::milliseconds>(now - m_last_tick), LONGEST_TICK);
    m_in_touch = in_touch;
    m_last_tick = now;
    return back || (in_touch && get_time() >= m_looked + get_interval());
  }
  //---------------------------------------------------------------------------
  void chain_watch::look(uint64_t top, const main_chain &get_hash)
  {
    const std::lock_guard<std::mutex> lock(m_mutex);
    const uint64_t now = get_time();

    if (has_jumped(top))
      m_followed_since = now;
    if (m_marks.empty() || top > m_marks.back().height)
      m_marks.push_back({top, get_hash(top), now});

    // what is under a mark that is old enough is not needed any more
    const auto is_new = [this, now](const mark &one) { return one.since + m_seconds > now; };
    const auto first_new = std::find_if(m_marks.begin(), m_marks.end(), is_new);
    if (first_new - m_marks.begin() > 1)
      m_marks.erase(m_marks.begin(), first_new - 1);

    m_firm_height = find_firm(top, get_hash);
    m_firm_hash = get_hash(m_firm_height);
    m_top = top;
    m_looked = now;
    if (m_written == 0 || now >= m_written + WINDOW * get_interval())
      write();
  }
  //---------------------------------------------------------------------------
  void chain_watch::forget_from(uint64_t height, const main_chain &get_hash)
  {
    const std::lock_guard<std::mutex> lock(m_mutex);
    if (height == 0)
      return;
    const uint64_t last = height - 1; // the last block that stays
    const auto above = std::find_if(m_marks.begin(), m_marks.end(), [last](const mark &one) { return one.height >= last; });
    if (above != m_marks.end())
    {
      *above = {last, get_hash(last), above->since};
      m_marks.erase(above + 1, m_marks.end());
    }
    if (m_firm_height > last)
    {
      m_firm_height = last;
      m_firm_hash = get_hash(last);
    }
    write();
  }
  //---------------------------------------------------------------------------
  uint64_t chain_watch::get_firm_height(uint64_t top, const main_chain &get_hash) const
  {
    const std::lock_guard<std::mutex> lock(m_mutex);
    return find_firm(top, get_hash);
  }
  //---------------------------------------------------------------------------
  uint64_t chain_watch::find_firm(uint64_t top, const main_chain &get_hash) const
  {
    uint64_t firm = get_hash(m_firm_height) == m_firm_hash ? m_firm_height : 0;
    for (const mark &one : m_marks)
      if (one.since + m_seconds <= get_time() && get_hash(one.height) == one.hash)
        firm = std::max(firm, std::min(one.height, top - std::min(top, m_blocks)));
    return firm;
  }
  //---------------------------------------------------------------------------
  // Blocks that have gone are counted since the last look, but those that have come over ten minutes: a slow machine takes a
  // while to catch up.
  bool chain_watch::has_jumped(uint64_t top) const
  {
    const uint64_t jump = m_blocks / JUMP;
    if (m_marks.empty() || m_top > m_marks.back().height + jump)
      return true;
    auto before = m_marks.rbegin();
    while (before + 1 != m_marks.rend() && before->since + WINDOW * get_interval() > get_time())
      ++before;
    return top > before->height + jump;
  }
  //---------------------------------------------------------------------------
  uint64_t chain_watch::get_followed_time(uint64_t top, const main_chain &get_hash) const
  {
    const std::lock_guard<std::mutex> lock(m_mutex);
    if (has_jumped(top) || get_hash(m_marks.back().height) != m_marks.back().hash)
      return 0;
    return get_time() - m_followed_since;
  }
  //---------------------------------------------------------------------------
  void chain_watch::load(const std::string &path, const main_chain &get_hash)
  {
    const std::lock_guard<std::mutex> lock(m_mutex);
    m_path = path;
    m_count = std::chrono::milliseconds(0);
    m_in_touch = false;
    m_marks.clear();
    m_firm_height = m_top = m_looked = m_written = m_followed_since = 0;

    std::string blob;
    if (!epee::file_io_utils::load_file_to_string(path, blob, 1024 * 1024))
      return; // there is none yet
    size_t at = blob.size() - HASH_SIZE;
    if (blob.size() < HEAD_SIZE + HASH_SIZE || (blob.size() - HEAD_SIZE - HASH_SIZE) % MARK_SIZE != 0 || blob.compare(0, MAGIC.size(), MAGIC) != 0 ||
        crypto::cn_fast_hash(blob.data(), blob.size() - HASH_SIZE) != ::get_hash(blob, at))
    {
      MWARNING("The file " << path << " is damaged, so this node begins again to count how long it has had its blocks");
      return;
    }
    at = MAGIC.size();
    m_looked = m_written = get_number(blob, at);
    m_count = std::chrono::seconds(m_looked);
    m_followed_since = get_number(blob, at);
    m_top = get_number(blob, at);
    m_firm_height = get_number(blob, at);
    m_firm_hash = ::get_hash(blob, at);
    while (at + HASH_SIZE < blob.size())
    {
      m_marks.emplace_back();
      m_marks.back().height = get_number(blob, at);
      m_marks.back().hash = ::get_hash(blob, at);
      m_marks.back().since = get_number(blob, at);
    }

    // Another program may have changed the database while the node was off. This has to come out now: when blocks leave the main
    // chain, forget_from() gives the last one that stays the time of the marks above it.
    while (!m_marks.empty() && get_hash(m_marks.back().height) != m_marks.back().hash)
      m_marks.pop_back();
    if (get_hash(m_firm_height) != m_firm_hash)
    {
      m_firm_height = 0;
      m_firm_hash = get_hash(0);
    }
  }
  //---------------------------------------------------------------------------
  void chain_watch::store()
  {
    const std::lock_guard<std::mutex> lock(m_mutex);
    write();
  }
  //---------------------------------------------------------------------------
  void chain_watch::write()
  {
    m_written = get_time();
    if (m_path.empty() || m_marks.empty())
      return;
    std::string blob = MAGIC;
    put(blob, get_time());
    put(blob, m_followed_since);
    put(blob, m_top);
    put(blob, m_firm_height);
    blob.append(m_firm_hash.data, HASH_SIZE);
    for (const mark &one : m_marks)
    {
      put(blob, one.height);
      blob.append(one.hash.data, HASH_SIZE);
      put(blob, one.since);
    }
    const crypto::hash sum = crypto::cn_fast_hash(blob.data(), blob.size());
    blob.append(sum.data, HASH_SIZE);

    // the old file stays until the new one is whole
    const std::string path = m_path + ".new";
    std::error_code error;
    if (!epee::file_io_utils::save_string_to_file(path, blob))
      MERROR("Failed to write " << path);
    else if ((error = tools::replace_file(path, m_path)))
      MERROR("Failed to replace " << m_path << ": " << error.message());
  }
}
