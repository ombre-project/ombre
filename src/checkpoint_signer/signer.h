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

// What a checkpoint signer decides: when he votes, which decisions he hands to his ombred, and what he signs, as
// docs/SIGNED_CHECKPOINTS.md specifies it. This part knows ombred and Algorand only by the two interfaces below.

#pragma once

#include <chrono>
#include <cstddef>
#include <cstdint>
#include <map>
#include <string>
#include <vector>
#include <boost/optional/optional.hpp>

#include "algorand.h"
#include "checkpoints/signed_checkpoints.h"
#include "cryptonote_config.h"

namespace checkpoint_signer
{
  typedef std::chrono::steady_clock clock;

  /**
   * @brief the signer's own ombred
   */
  class node
  {
  public:
    struct info
    {
      uint64_t top;             //!< height of the last block
      bool synchronized;
      uint64_t final_height;    //!< of the last final checkpoint, 0 if there is none
      uint64_t pending_height;  //!< of a newer one whose block ombred does not have yet, 0 if there is none
      uint64_t refused_height;  //!< of a chain with more work that ombred refuses, 0 if there is none
      uint64_t followed_time;   //!< for how many seconds ombred has followed its chain block by block
    };

    virtual ~node() = default;
    virtual bool get_info(info &result) = 0;

    //! of a block on the main chain
    virtual bool get_block_hash(uint64_t height, crypto::hash &hash) = 0;

    /**
     * @brief hands over a decision, or a signature
     *
     * @param state gets what has become of the checkpoint
     * @param signatures gets how many ombred knows for it
     */
    virtual bool submit(const cryptonote::checkpoint_record &record, cryptonote::checkpoint_state &state, uint64_t &signatures) = 0;

    /**
     * @brief asks whether a signer's signature counts for a block of the main chain, as far as his bond is concerned
     *
     * @param reason gets what is wrong with the bond, if it does not
     */
    virtual bool get_bond(uint64_t height, const cryptonote::signer_key &key, bool &counts, std::string &reason) = 0;
  };

  /**
   * @brief the contract of a signer list, as two of three API operators show it
   */
  class contract
  {
  public:
    virtual ~contract() = default;
    virtual bool read(const cryptonote::signer_list &list, contract_state &state) = 0;

    /**
     * @brief sends a vote
     *
     * @param id gets the ID of the transaction
     *
     * @return whether at least one node has taken it
     */
    virtual bool vote(const cryptonote::signer_list &list, const crypto::hash &prev_hash, const block_ref &block, std::string &id) = 0;
  };

  /**
   * @brief says what is wrong, but not every second
   */
  class troubles
  {
  public:
    static constexpr std::chrono::minutes AGAIN{10};

    //! logs the trouble if it is new, and every ten minutes as long as it lasts
    void set(const std::string &subject, const std::string &text, clock::time_point now);

    //! logs that it is over, if there was one
    void clear(const std::string &subject);

    bool empty() const { return m_troubles.empty(); }

  private:
    struct trouble
    {
      std::string text;
      clock::time_point logged;
    };
    std::map<std::string, trouble> m_troubles; //!< by subject
  };

  /**
   * @brief the last checkpoint that this signer has signed, in a file: he never signs two blocks for one height
   */
  class signed_file
  {
  public:
    explicit signed_file(std::string path): m_path(std::move(path)) {}

    /**
     * @brief reads the file, if there is one
     *
     * @return false if it is damaged, or the signature in it is not of this key
     */
    bool load(const signer_key_pair &key);

    const boost::optional<cryptonote::checkpoint_record> &get_last() const { return m_last; }

    /**
     * @brief signs a checkpoint and stores the signature, unless he has signed another one for this height or a higher one
     *
     * @param number the signer's number in the list of the checkpoint
     * @param error gets the reason if he does not sign
     *
     * @return the record with this one signature, or nothing
     */
    boost::optional<cryptonote::checkpoint_record> sign(const signer_key_pair &key, uint8_t number, const cryptonote::signed_checkpoint &checkpoint, std::string &error);

  private:
    std::string m_path;
    boost::optional<cryptonote::checkpoint_record> m_last;
  };

  class signer
  {
  public:
    static constexpr uint64_t BLOCKS = 5;               //!< from one checkpoint to the next, and on top of it before the vote
    static constexpr std::chrono::seconds TURN{10};     //!< the signers vote one after the other, so that three votes are enough

    //! when the signers have not decided for so many blocks, one votes only if his ombred has followed the chain for so long
    struct pause_limit
    {
      uint64_t blocks = OMBRE_REORG_LIMIT_BLOCKS;
      uint64_t seconds = OMBRE_REORG_LIMIT_SECONDS;
    };

    /**
     * @brief the height that is to be settled: the highest multiple of 5 with at least five blocks on top of it
     *
     * @param top the height of the last block
     *
     * @return 0 if there is none yet
     */
    static uint64_t get_round(uint64_t top);

    /**
     * @brief how many turns a signer waits before he votes on this height
     */
    static unsigned get_turn(size_t number, uint64_t height);

    /**
     * @param lists the signer lists of the network
     * @param turn how long a turn is; tests are in a hurry
     */
    signer(node &ombred, contract &algorand, troubles &complaints, signed_file &file, const signer_key_pair &key,
        cryptonote::network_type nettype, std::vector<cryptonote::signer_list> lists, clock::duration turn = TURN);

    /**
     * @brief sets what a long pause is, for tests, and the block that the signer's operator has named after one
     *
     * @param confirmed a block of the chain that the signers are to go on with, if he has named one
     */
    void set_pause(const pause_limit &limit, const boost::optional<block_ref> &confirmed);

    /**
     * @brief looks at ombred, and at the contract if it is time, and does what there is to do
     *
     * To be called about once a second.
     */
    void look(clock::time_point now);

    /**
     * @brief the list that is in force at a height
     *
     * @return NULL if there is none
     */
    const cryptonote::signer_list *get_list(uint64_t height) const;

    /**
     * @brief this signer's number in a list
     *
     * @return the size of the list if he is not in it
     */
    size_t get_number(const cryptonote::signer_list &list) const;

    //! the checkpoint that the contract has decided on last, if it has, and if the list of this contract is in force there
    boost::optional<cryptonote::signed_checkpoint> get_decision(const cryptonote::signer_list &list, const contract_state &state) const;

    /**
     * @brief says so if the contract has settled nothing for two heights
     *
     * @param round the height that is to be settled now
     */
    void check_progress(const cryptonote::signer_list &list, const contract_state &state, uint64_t round, clock::time_point now) const;

    /**
     * @brief whether this signer may vote as far as his ombred's chain is concerned; it says so if not
     *
     * Work alone does not make a node undo more than 600 blocks that it has had for ten hours, but a checkpoint does. So the
     * first decision after a long pause takes all nodes along, even those that have refused its chain. An ombred that was off,
     * or that has just switched, may be on such a chain. One that has seen the last ten hours has refused it, too.
     */
    bool check_pause(const contract_state &state, const node::info &info, clock::time_point now) const;

    //! whether a block above the last decision may be firm already; the first ones of a new list follow the last ones of the old list
    bool is_long_pause(const contract_state &state, const node::info &info) const;

  private:
    void read_contract(const cryptonote::signer_list &list, clock::time_point now);
    void follow(const cryptonote::signer_list &list, size_t number, const cryptonote::signed_checkpoint &decision, const node::info &info, clock::time_point now);
    void vote(const cryptonote::signer_list &list, size_t number, const node::info &info, clock::time_point now);
    bool is_on_main_chain(uint64_t height, const crypto::hash &hash) const;

    node &m_node;
    contract &m_contract;
    troubles &m_troubles;
    signed_file &m_file;
    const signer_key_pair &m_key;
    const uint8_t m_network;
    const std::vector<cryptonote::signer_list> m_lists;
    const clock::duration m_turn;
    pause_limit m_pause;
    boost::optional<block_ref> m_confirmed;

    uint64_t m_round;                             //!< the height that is to be settled; 0 until ombred is synchronized
    clock::time_point m_my_turn;                  //!< when this signer votes on it
    clock::time_point m_round_began;              //!< when ombred got the block five above it

    boost::optional<uint8_t> m_list;              //!< the number of the list whose contract this is about
    boost::optional<contract_state> m_state;      //!< the contract, when it was read last
    clock::time_point m_read;                     //!< when that was
    clock::time_point m_next_read;

    boost::optional<block_ref> m_voted;           //!< a vote that is on its way
    clock::time_point m_vote_void;                //!< when no block can take it in any more

    boost::optional<cryptonote::signed_checkpoint> m_decision; //!< the last one that ombred has got from here
    clock::time_point m_decided;                  //!< when it got it
    bool m_complete;                              //!< whether it has enough signatures there
    clock::time_point m_next_submit;
  };
}
