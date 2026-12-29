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

// How long a node has had its main chain, by a count of its own. docs/SIGNED_CHECKPOINTS.md says what depends on it.

#pragma once

#include <chrono>
#include <cstdint>
#include <functional>
#include <mutex>
#include <string>
#include <vector>

#include "crypto/hash.h"

namespace cryptonote
{
  /**
   * @brief how long this node has had the blocks of its main chain, and which of them work alone may not undo any more
   *
   * It counts the seconds in which the node is in touch with others, so ten hours are ten hours in which somebody could have
   * shown it a chain with more work, and nobody has. This needs neither the timestamps of blocks, which their miners choose,
   * nor the date of the machine, which may be wrong. A file keeps the count over restarts, and the time in between does not
   * count.
   *
   * About once a minute it marks the top block with the count. The blocks under a mark have been there at least as long. When
   * blocks leave the main chain, their time is lost, and that of the others stays.
   *
   * A block is firm as soon as this node has had it for ten hours without a break and it has 600 blocks on top. It stays firm
   * when the chain gets shorter: a chain with fewer blocks can have more work, so otherwise one switch after the other could
   * reach deeper and deeper.
   */
  class chain_watch
  {
  public:
    typedef std::chrono::steady_clock clock;
    typedef std::function<crypto::hash(uint64_t height)> main_chain; //!< the hash of a block, null_hash above the top

    chain_watch();

    /**
     * @brief sets another limit, for tests
     *
     * @param blocks how many blocks a firm block must have on top
     * @param seconds how long this node must have had it
     */
    void set_limit(uint64_t blocks, uint64_t seconds);

    /**
     * @brief goes on with the count; to be called about once a second
     *
     * @param now the time of a clock that nobody can set
     * @param in_touch whether another node could show us a chain with more work now
     *
     * @return whether it is time to look at the main chain
     */
    bool tick(clock::time_point now, bool in_touch);

    /**
     * @brief marks the top block, and finds the firm one
     *
     * @param top height of the top block
     */
    void look(uint64_t top, const main_chain &get_hash);

    /**
     * @brief forgets the blocks from a height on: they have left the main chain
     */
    void forget_from(uint64_t height, const main_chain &get_hash);

    /**
     * @brief the highest block that no chain may undo for its work alone
     *
     * @param top height of the top block
     *
     * @return its height, 0 if there is none but the genesis block
     */
    uint64_t get_firm_height(uint64_t top, const main_chain &get_hash) const;

    /**
     * @brief for how many seconds this node has followed its chain block by block
     *
     * It begins again when many blocks come or go at once: when the node catches up after a pause, or switches to a chain
     * that it has not seen grow.
     *
     * @param top height of the top block
     */
    uint64_t get_followed_time(uint64_t top, const main_chain &get_hash) const;

    /**
     * @brief reads the file, and writes to this file from now on; without a good one the count begins with 0
     *
     * Blocks that are not on the main chain any more do not count, because another program may have changed the database.
     */
    void load(const std::string &path, const main_chain &get_hash);

    void store();

  private:
    struct mark
    {
      uint64_t height;
      crypto::hash hash;
      uint64_t since;              //!< what the count said when this node found the block on its main chain
    };

    uint64_t get_time() const;
    uint64_t get_interval() const;
    uint64_t find_firm(uint64_t top, const main_chain &get_hash) const;
    bool has_jumped(uint64_t top) const;
    void write();

    mutable std::mutex m_mutex;
    uint64_t m_blocks;             //!< the limit
    uint64_t m_seconds;
    std::chrono::milliseconds m_count;
    clock::time_point m_last_tick;
    bool m_in_touch;               //!< at the last tick
    std::vector<mark> m_marks;     //!< all of them on the main chain, lowest first; only the first one can be ten hours old
    uint64_t m_firm_height;
    crypto::hash m_firm_hash;
    uint64_t m_top;                //!< height of the top block at the last look
    uint64_t m_looked;             //!< what the count said then, in seconds
    uint64_t m_written;            //!< when the file was written
    uint64_t m_followed_since;
    std::string m_path;
  };
}
