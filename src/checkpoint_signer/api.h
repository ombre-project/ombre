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

// The two that a checkpoint signer talks to: Algorand, through the APIs of three operators, and his own ombred.

#pragma once

#include <chrono>
#include <cstdint>
#include <memory>
#include <string>
#include <vector>
#include <boost/optional/optional.hpp>

#include "net/http_client.h"
#include "signer.h"

namespace checkpoint_signer
{
  /**
   * @brief the API of somebody's Algorand node
   */
  class api_operator
  {
  public:
    struct answer
    {
      int code;           //!< the HTTP status, or one of the two below
      std::string body;
    };
    static constexpr int NO_ANSWER = 0, NOT_ASKED = -1;

    /**
     * @brief reads "https://host[:port][/path]"; "Header: value" may follow after a space, for the operator's key
     *
     * Without TLS, anybody on the way could change the answers, so http:// is only for a node on this machine.
     *
     * @param error gets the reason if the text is something else
     */
    static std::unique_ptr<api_operator> from_string(const std::string &text, std::string &error);

    /**
     * @brief asks all of them at the same time, each for `TIMEOUT` at most
     *
     * One that has failed gets a pause, a minute for each time in a row, so that the others need not wait for him every time.
     * But at least two are asked.
     */
    static std::vector<answer> ask(const std::vector<std::unique_ptr<api_operator>> &operators, const char *method, const std::string &path, const std::string &body = {});

    const std::string &get_name() const { return m_name; }  //!< host and port
    void end_pause() { m_pause = clock::time_point(); }      //!< he is asked the next time, whatever has been before

    static constexpr std::chrono::seconds TIMEOUT{10};
    static constexpr size_t MOST_BYTES = 1024 * 1024;        //!< of one answer; the contract takes about 2,000
    static constexpr unsigned LONGEST_PAUSE = 10;            //!< minutes

  private:
    class client;

    api_operator() = default;
    answer ask(const char *method, const std::string &path, const std::string &body);

    std::string m_name, m_host, m_port, m_path;
    bool m_ssl;
    epee::net_utils::http::fields_list m_headers;
    std::shared_ptr<client> m_client;
    unsigned m_failures = 0;                                 //!< in a row
    clock::time_point m_pause;                               //!< until then nobody asks him
  };

  /**
   * @brief Algorand as three operators show it: only what two of them say counts
   */
  class algorand: public contract
  {
  public:
    static constexpr size_t OPERATORS = 3;

    /**
     * @param nettype Ombre's network; it says which one of Algorand's must be behind the APIs
     */
    algorand(std::vector<std::unique_ptr<api_operator>> operators, const signer_key_pair &key, cryptonote::network_type nettype, troubles &complaints);

    bool read(const cryptonote::signer_list &list, contract_state &state) override;
    bool vote(const cryptonote::signer_list &list, const crypto::hash &prev_hash, const block_ref &block, std::string &id) override;

    //! the signer's own account, which pays the fees
    bool get_account(account_state &account);

    bool get_params(transaction_params &params);

    /**
     * @brief sends a transaction to all operators
     *
     * @param error gets the reason if nobody takes it
     *
     * @return whether at least one has taken it
     */
    bool send(const transaction &tx, std::string &error);

    /**
     * @brief whether a transaction is in a block, and the contract that it has created
     *
     * @param app_id gets the contract's ID, 0 as long as there is none
     *
     * @return false if a node has thrown the transaction away
     */
    bool get_created(const std::string &id, uint64_t &app_id);

  private:
    //! asks all operators, and keeps the answers that `read` takes; it says what is wrong with the others
    template<typename T, typename F>
    std::vector<T> ask(const std::string &path, F read);

    //! two of them are not enough now, so the one who has a pause is asked, too
    void end_pauses();

    std::vector<std::unique_ptr<api_operator>> m_operators;
    const signer_key_pair &m_key;
    const crypto::hash m_genesis_hash;
    troubles &m_troubles;
    unsigned m_disagreements;       //!< how many times in a row no two operators have shown the same decision
  };

  /**
   * @brief the signer's own ombred, by its unrestricted RPC port
   */
  class ombred: public node
  {
  public:
    /**
     * @param login user name and password, if ombred was started with --rpc-login
     */
    ombred(const std::string &host, const std::string &port, boost::optional<epee::net_utils::http::login> login, cryptonote::network_type nettype, troubles &complaints);

    bool get_info(info &result) override;
    bool get_block_hash(uint64_t height, crypto::hash &hash) override;
    bool submit(const cryptonote::checkpoint_record &record, cryptonote::checkpoint_state &state, uint64_t &signatures) override;
    bool get_bond(uint64_t height, const cryptonote::signer_key &key, bool &counts, std::string &reason) override;

  private:
    template<typename T>
    bool ask(const char *method, const typename T::request &request, typename T::response &response, std::chrono::seconds timeout, std::string &error);

    const std::string m_nettype;
    epee::net_utils::http::http_simple_client m_client;
    troubles &m_troubles;
  };
}
