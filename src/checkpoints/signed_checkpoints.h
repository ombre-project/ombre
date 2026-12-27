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

// Signed checkpoints, as docs/SIGNED_CHECKPOINTS.md specifies them: every five blocks, five signers agree on one
// block, and with three signatures no node undoes it any more.

#pragma once

#include <array>
#include <atomic>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <map>
#include <mutex>
#include <string>
#include <utility>
#include <vector>
#include <boost/optional/optional.hpp>

#include "crypto/hash.h"
#include "cryptonote_config.h"

namespace cryptonote
{
  typedef std::array<uint8_t, 32> signer_key;             //!< Ed25519, the same one as on Algorand
  typedef std::array<uint8_t, 64> checkpoint_signature;

  /**
   * @brief the signers from a height on, and the contract on Algorand that counts their votes
   *
   * A list is in force from its first height up to the first height of the next list.
   */
  struct signer_list
  {
    uint8_t number;
    uint64_t first_height;
    uint64_t app_id;                 //!< of the contract
    uint8_t threshold;               //!< how many signatures make a checkpoint complete
    std::vector<signer_key> keys;    //!< signer 0, 1, ...

    /**
     * @brief reads number:first_height:app_id:threshold:key,key,... with the keys in hex
     *
     * @return false if the text is not such a list
     */
    static bool from_string(const std::string &text, signer_list &list);
  };

  /**
   * @brief what the signers sign: a block, and the one that they decided on before it
   */
  struct signed_checkpoint
  {
    uint8_t list;            //!< number of the signer list
    uint8_t network;         //!< network_type: 0 main, 1 test, 2 stage
    uint64_t height;
    crypto::hash hash;
    uint64_t prev_height;
    crypto::hash prev_hash;

    std::string to_blob() const; //!< the 90 bytes that are signed

    bool operator==(const signed_checkpoint &other) const;
    bool operator!=(const signed_checkpoint &other) const { return !(*this == other); }
  };

  /**
   * @brief a checkpoint with the signatures for it, as the nodes send it to each other
   */
  struct checkpoint_record
  {
    signed_checkpoint body;
    std::map<uint8_t, checkpoint_signature> signatures; //!< by number of the signer

    std::string to_blob() const;

    /**
     * @brief reads one record that fills the blob; it may be without signatures
     *
     * @return false if the format is wrong
     */
    static bool from_blob(const std::string &blob, checkpoint_record &record);
  };

  //! what has become of a checkpoint on this node
  enum class checkpoint_state
  {
    final,    //!< the main chain holds its block, which nothing undoes any more
    pending,  //!< its block is not there yet; the node switches to it when it comes
    refused   //!< its branch lacks the last final checkpoint, or the block that the signers decided on before
  };

  const char *to_string(checkpoint_state state);

  /**
   * @brief the signer lists, and what this node knows of the signatures
   *
   * This class decides which records a node takes in and passes on (rules 1 to 6 of the specification), and keeps the
   * last complete ones in a file. It knows nothing of blocks: whether a complete checkpoint is final, pending or
   * refused is up to Blockchain, which calls settle() and refuse(). Nothing in here calls Blockchain, so its mutex may
   * be taken while the blockchain is locked.
   */
  class signed_checkpoints
  {
  public:
    typedef std::chrono::steady_clock clock;

    // Within any minute. An honest signer signs at most every ten seconds, when blocks come very fast. In simulations of
    // 2,000 networks with stolen keys, no honest node sent another one more than 27 records within a minute.
    static constexpr size_t MOST_PER_PEER = 60;     //!< records that one peer may send
    static constexpr size_t MOST_PER_SIGNER = 6;    //!< new checkpoints of one signer that count
    static constexpr size_t MOST_RELAYED = 6;       //!< complete checkpoints that are passed on at once

    enum class verdict
    {
      ignored,          //!< nothing that this node needs
      wrong_format,     //!< rule 1: close the connection
      wrong_signature,  //!< rule 4: block the peer
      kept,             //!< at least one signature was new, or the node's own signer sent it again
      complete          //!< the record made a new complete checkpoint
    };

    struct outcome
    {
      verdict what;
      std::string reason;                          //!< for the log
      std::string relay;                           //!< the record that goes to the other peers, or nothing
      boost::optional<signed_checkpoint> complete; //!< the new complete checkpoint
    };

    signed_checkpoints();

    /**
     * @brief the lists that are compiled in
     */
    static std::vector<signer_list> get_lists(network_type nettype);

    /**
     * @brief sets the lists that count; without a list, no checkpoint does
     *
     * @return false if the lists do not follow each other, or one of them is not possible
     */
    bool init(network_type nettype, std::vector<signer_list> lists);

    /**
     * @brief takes in a record, as the rules 1 to 6 say
     *
     * @param blob the record
     * @param tip height of the node's top block
     * @param now the time, for the limit per signer
     * @param own whether the node's own signer sent it: what he sends again is passed on again, once a minute at most
     */
    outcome add(const std::string &blob, uint64_t tip, clock::time_point now, bool own = false);

    /**
     * @brief whether the signer list of a checkpoint is the one that is in force at its height
     */
    bool is_in_force(const signed_checkpoint &checkpoint) const;

    /**
     * @brief whether all signatures in a record are valid, under the list that is in force at its height
     *
     * @param record may be without signatures
     * @param reason gets what is wrong with the first one that is not
     */
    bool has_valid_signatures(const checkpoint_record &record, std::string &reason) const;

    /**
     * @brief the contract that decides at a height
     *
     * @return its app ID, 0 if no list is in force
     */
    uint64_t get_app_id(uint64_t height) const;

    /**
     * @brief the last complete checkpoint that this node has not refused
     *
     * @param record gets the record, if not NULL
     *
     * @return its height, 0 if there is none
     */
    uint64_t get_last(std::string *record = NULL) const;

    /**
     * @brief a checkpoint with all signatures for it that this node knows
     */
    checkpoint_record find(const signed_checkpoint &checkpoint) const;

    /**
     * @brief forgets complete checkpoints that a final one or the pending one has replaced, and writes the file
     */
    void settle(const boost::optional<signed_checkpoint> &last_final, const boost::optional<signed_checkpoint> &pending);

    /**
     * @brief forgets a complete checkpoint that this node does not follow
     */
    void refuse(const signed_checkpoint &checkpoint);

    /**
     * @brief reads the file, checks everything in it again, and writes to this file from now on
     *
     * @return the checkpoints that still count, lowest first
     */
    std::vector<signed_checkpoint> load(const std::string &path);

    /**
     * @brief whether less than `most` of these events lie within the last minute; forgets older ones
     */
    static bool allow(std::vector<clock::time_point> &events, clock::time_point now, size_t most);

  private:
    struct signer_state
    {
      boost::optional<signed_checkpoint> last;  //!< the highest one that he has signed
      checkpoint_signature signature;           //!< for it
      uint64_t alarmed = 0;                     //!< at this height he has signed two blocks
      std::vector<clock::time_point> times;     //!< when new ones came
    };

    const signer_list *get_list(uint64_t height) const;
    const signer_list *get_list(const signed_checkpoint &checkpoint) const;
    void store();

    mutable std::mutex m_mutex;
    uint8_t m_network;
    std::vector<signer_list> m_lists;
    std::map<std::pair<uint8_t, uint8_t>, signer_state> m_signers; //!< by number of the list and of the signer
    std::map<uint64_t, checkpoint_record> m_complete;              //!< by height; one or two of them
    uint64_t m_seen;                                               //!< height of the last complete one, refused or not
    std::vector<clock::time_point> m_relayed;                      //!< when complete ones were passed on
    std::vector<clock::time_point> m_repeated;                     //!< when the own signer's signature was passed on again
    std::string m_path;
    std::string m_stored;                                          //!< what the file holds
  };
}
