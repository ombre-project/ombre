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

// What a checkpoint signer needs of Algorand: a key and its address, two kinds of transactions, and the answers of a
// node's API. Nothing in here talks to anybody.

#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

#include "checkpoints/signed_checkpoints.h"
#include "crypto/hash.h"
#include "memwipe.h"
#include "mlocker.h"

namespace checkpoint_signer
{
  /**
   * @brief the key of a signer; he signs the checkpoints with it, and his votes on Algorand
   */
  class signer_key_pair
  {
  public:
    static constexpr size_t SEED_SIZE = 32;

    static signer_key_pair generate();

    /**
     * @brief reads a seed of 64 hex digits
     *
     * @return false if the text is something else
     */
    static bool from_seed(const epee::wipeable_string &text, signer_key_pair &key);

    epee::wipeable_string get_seed() const;                         //!< in hex
    const cryptonote::signer_key &get_public() const { return m_public; }
    cryptonote::checkpoint_signature sign(const std::string &message) const;

  private:
    void set_seed(const uint8_t *seed);

    epee::mlocked<tools::scrubbed_arr<uint8_t, 64>> m_secret;       //!< the seed, and the public key
    cryptonote::signer_key m_public;
  };

  struct block_ref
  {
    uint64_t height;
    crypto::hash hash;

    bool operator==(const block_ref &other) const { return height == other.height && hash == other.hash; }
    bool operator!=(const block_ref &other) const { return !(*this == other); }
  };

  /**
   * @brief what a contract holds, see contract.teal and contract-1.teal
   */
  struct contract_state
  {
    block_ref latest;               //!< the last decision, or the block that the contract started with
    block_ref before;               //!< the one before it; its hash is null as long as there is no decision
    std::vector<block_ref> votes;   //!< of signer 0, 1, ...; the height is 0 if he has none

    bool has_decision() const { return before.hash != crypto::null_hash; }
  };

  /**
   * @brief what a transaction needs to know of the network
   */
  struct transaction_params
  {
    std::string genesis_id;         //!< the network's name, such as mainnet-v1.0
    crypto::hash genesis_hash;
    uint64_t last_round;            //!< Algorand's word for the last block
    uint64_t fee_per_byte;          //!< 0, unless the network is overloaded
    uint64_t min_fee;               //!< of a transaction; one ALGO is 1,000,000
  };

  struct account_state
  {
    uint64_t amount;
    uint64_t min_balance;           //!< what must stay in the account
    bool rekeyed;                   //!< whether another key signs for it
  };

  struct transaction
  {
    std::string id;
    std::string blob;               //!< signed, ready to be sent
  };

  // Each contract is for five signers, and three equal votes decide. In version 2 of the program, two of these must be from
  // signers who are exempt from a bond, and nobody can cast the same vote twice.
  constexpr size_t CONTRACT_SIGNERS = 5;
  constexpr uint8_t CONTRACT_THRESHOLD = 3;
  constexpr uint64_t FIRST_CONTRACT = 782320480;  //!< the one of testnet's first list, and the only one of version 1

  constexpr uint64_t MOST_FEE = 10000;         //!< a signer never pays more, whatever an API operator says
  constexpr uint64_t ROUNDS_BEFORE = 10;       //!< a node may lag behind, and must not take a transaction for a future one
  constexpr uint64_t ROUNDS_AFTER = 15;        //!< a vote that nobody has taken in after about 40 seconds is void

  //! the version of the program that the contract with this ID must have
  unsigned get_contract_version(uint64_t app_id);

  //! the bytes of contract.teal, or of contract-1.teal; and of the program that would run if somebody left a contract
  const std::string &get_contract_program(unsigned version);
  const std::string &get_clear_program();

  //! the hash of the first block of Algorand's MainNet or TestNet, whichever goes with the network; null for a private one
  crypto::hash get_genesis_hash(cryptonote::network_type nettype);

  //! the address that belongs to a key: 58 letters and digits
  std::string get_address(const cryptonote::signer_key &key);

  /**
   * @brief a vote, as the contract takes it
   *
   * @param prev_hash the block of the last decision
   * @param block what the signer votes for
   */
  transaction make_vote(const signer_key_pair &key, const transaction_params &params, uint64_t app_id, const crypto::hash &prev_hash, const block_ref &block);

  /**
   * @brief the transaction that creates a contract, of version 2
   *
   * @param start the block that it starts with
   * @param list the five signers, and which of them have a bond; the rest of it does not matter
   */
  transaction make_contract(const signer_key_pair &key, const transaction_params &params, const block_ref &start, const cryptonote::signer_list &list);

  // These read the answers of a node. They come from somebody else, so everything in them may be wrong.

  /**
   * @brief reads GET /v2/applications/{id}
   *
   * @param list whose contract it must be: the same ID, the program that belongs to it, and the same signers
   * @param error gets the reason if it is not
   */
  bool read_contract(const std::string &json, const cryptonote::signer_list &list, contract_state &state, std::string &error);

  /**
   * @brief takes from the answers of several operators what two of them say
   *
   * A signer does not vote again when his vote is there already. So a vote that only one of them shows is left out:
   * it may be a lie that keeps him from voting.
   *
   * @param shown the contract as each of them shows it
   * @param state gets the last decision that two of them show, and the votes that two of these show
   *
   * @return false if no two show the same decision
   */
  bool get_common_state(const std::vector<contract_state> &shown, contract_state &state);

  bool read_params(const std::string &json, transaction_params &params);     //!< GET /v2/transactions/params
  bool read_account(const std::string &json, account_state &account);        //!< GET /v2/accounts/{address}

  /**
   * @brief reads GET /v2/transactions/pending/{id}
   *
   * @param app_id gets the ID of the contract that the transaction has created, 0 as long as it is not in a block
   * @param error gets the reason if a node has thrown it away
   */
  bool read_created(const std::string &json, uint64_t &app_id, std::string &error);

  //! the message in an error, without anything that could disturb a terminal or a log
  std::string read_message(const std::string &json);
}
