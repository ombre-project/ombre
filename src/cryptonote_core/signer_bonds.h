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

// The bonds of signers from outside, as docs/SIGNED_CHECKPOINTS.md specifies them: a signature counts only while its signer
// still holds the outputs that he has shown with a reserve proof.

#pragma once

#include <cstddef>
#include <cstdint>
#include <functional>
#include <map>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

#include "checkpoints/signed_checkpoints.h"
#include "crypto/crypto.h"
#include "crypto/hash.h"
#include "cryptonote_basic/cryptonote_basic.h"
#include "cryptonote_config.h"

namespace cryptonote
{
  class BlockchainDB;

  /**
   * @brief whether the signers hold their bonds, on the chain that ends with some block
   *
   * That depends on this chain and on nothing else, so all nodes find the same, unless the block is too deep. Blockchain calls
   * this under its lock, so this class has none.
   */
  class signer_bonds
  {
  public:
    static constexpr uint64_t AGE = 600;         //!< in blocks, that the outputs need
    static constexpr uint64_t DEEPEST = 10000;   //!< blocks to read for the place where a key image was spent
    static constexpr size_t MOST_OUTPUTS = 5;    //!< of one signer

    enum class state
    {
      good,
      missing,  //!< an output is not on this chain, or not old enough
      spent,    //!< an output is
      wrong,    //!< the proof is not good for these outputs, or they hold too little
      deep,     //!< an output is spent, perhaps later, but the block is too deep to look for the place
      unknown   //!< this node does not have all transactions of the branch
    };

    //! the main chain up to some block, and then the blocks of a branch, if there is one
    struct chain
    {
      uint64_t height;                      //!< of its last block
      crypto::hash id;                      //!< of this block
      std::vector<const block*> branch;     //!< those that are not on the main chain, the lowest one first
      std::function<bool(const crypto::hash &id, transaction &tx)> get_transaction; //!< one of theirs, perhaps pruned
    };

    /**
     * @brief the message that a signer's reserve proof is for, so that it is good for nothing else
     */
    static std::string get_message(network_type nettype, uint8_t list, const signer_key &key);

    //! for tests
    void set_limits(uint64_t age, uint64_t deepest);

    /**
     * @brief reads the proofs in the signer lists, and checks all that can be checked without their outputs
     *
     * @param error gets what is wrong
     */
    bool init(network_type nettype, const std::vector<signer_list> &lists, std::string &error);

    /**
     * @brief whether a signer holds his bond in the last block of a chain; an exempt one always does
     *
     * @param list the number of the signer list
     * @param incomplete gets the block whose transactions are not all there, if the answer is `unknown`
     */
    state get_state(uint8_t list, uint8_t signer, const chain &end, const BlockchainDB &db, crypto::hash *incomplete = NULL);

  private:
    struct output
    {
      crypto::hash txid;
      uint64_t index;
      crypto::public_key shared_secret;     //!< of the sender and the owner
      crypto::key_image key_image;
      crypto::signature shared_secret_sig;
      crypto::signature key_image_sig;

      // as wallet2::reserve_proof_entry
      BEGIN_SERIALIZE_OBJECT()
        VERSION_FIELD(0)
        FIELD(txid)
        VARINT_FIELD(index)
        FIELD(shared_secret)
        FIELD(key_image)
        FIELD(shared_secret_sig)
        FIELD(key_image_sig)
      END_SERIALIZE()
    };

    struct bond
    {
      uint64_t least;                       //!< the sum that the outputs must hold
      account_public_address address;
      crypto::hash prefix_hash;             //!< what the proof's signatures are for
      std::vector<output> outputs;
      bool checked;                         //!< the outputs have been there, and `good` says whether the proof is right
      bool good;
    };

    //! what is known about the block that spends a key image, as long as the main chain has this block
    struct place
    {
      bool exact;            //!< it is this one; otherwise it is this one or one below
      uint64_t height;
      crypto::hash id;
    };

    uint64_t m_age = AGE, m_deepest = DEEPEST;

    static bool read(const signer_bond &text, network_type nettype, const std::string &message, bond &one, std::string &error);
    static bool check(const bond &one, const std::vector<transaction> &txs);
    state look(bond &one, const chain &end, const BlockchainDB &db, crypto::hash *incomplete);
    bool are_spent_above(uint64_t height, const std::vector<crypto::key_image> &images, const BlockchainDB &db);

    std::map<std::pair<uint8_t, uint8_t>, bond> m_bonds;            //!< by number of the list and of the signer
    std::map<std::pair<crypto::hash, uint8_t>, state> m_known;      //!< by block and signer: what depends on nothing else
    std::unordered_map<crypto::key_image, place> m_places;
  };

  const char *to_string(signer_bonds::state state);
}
