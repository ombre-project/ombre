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

#include "api.h"

#include <algorithm>
#include <future>
#include <limits>
#include <boost/algorithm/string/predicate.hpp>
#include <boost/algorithm/string/trim.hpp>

#include "misc_log_ex.h"
#include "net/net_parse_helpers.h"
#include "rpc/core_rpc_server_commands_defs.h"
#include "storages/http_abstract_invoke.h"
#include "string_tools.h"

#undef MONERO_DEFAULT_LOG_CATEGORY
#define MONERO_DEFAULT_LOG_CATEGORY "signer"

namespace
{
  bool is_this_machine(const std::string &host)
  {
    return host == "127.0.0.1" || host == "::1" || boost::iequals(host, "localhost");
  }

  // The one in the middle. With three answers no single operator can move it as he likes.
  uint64_t get_middle(std::vector<uint64_t> values, bool higher_of_two)
  {
    std::sort(values.begin(), values.end());
    return values[(values.size() - (higher_of_two ? 0 : 1)) / 2];
  }
}

namespace checkpoint_signer
{
  using cryptonote::checkpoint_state;
  namespace http = epee::net_utils::http;
  //---------------------------------------------------------------------------
  constexpr int api_operator::NO_ANSWER;
  constexpr int api_operator::NOT_ASKED;
  constexpr std::chrono::seconds api_operator::TIMEOUT;
  constexpr size_t api_operator::MOST_BYTES;
  constexpr unsigned api_operator::LONGEST_PAUSE;
  constexpr size_t algorand::OPERATORS;
  //---------------------------------------------------------------------------
  class api_operator::client: public http::http_simple_client
  {
  public:
    int m_code = 0;
    size_t m_size = 0;

    bool on_header(const http::http_response_info &headers) override
    {
      m_code = headers.m_response_code;
      return true;
    }

    bool handle_target_data(std::string &piece) override
    {
      m_size += piece.size();
      if (m_size <= MOST_BYTES)
        return http::http_simple_client::handle_target_data(piece);
      m_code = NO_ANSWER; // whatever this is, it is not what we have asked for
      return false;
    }
  };
  //---------------------------------------------------------------------------
  std::unique_ptr<api_operator> api_operator::from_string(const std::string &text, std::string &error)
  {
    const size_t space = text.find(' ');
    http::url_content url;
    std::unique_ptr<api_operator> api(new api_operator());
    if (!epee::net_utils::parse_url(text.substr(0, space), url) || url.host.empty() || (url.schema != "https" && url.schema != "http") ||
        !url.m_uri_content.m_query.empty() || !url.m_uri_content.m_fragment.empty())
    {
      error = "it must begin with https:// and the name of a host";
      return nullptr;
    }
    api->m_ssl = url.schema == "https";
    if (!api->m_ssl && !is_this_machine(url.host))
    {
      error = "http:// is for a node on this machine only";
      return nullptr;
    }
    if (space != std::string::npos)
    {
      std::string header = text.substr(space);
      boost::trim(header);
      const size_t colon = header.find(':');
      if (colon == std::string::npos || colon == 0 || header.find_first_of(" \t\r\n") < colon || header.find_first_of("\r\n") != std::string::npos)
      {
        error = "after the space there must be a header, such as \"X-API-Key: 1234\"";
        return nullptr;
      }
      api->m_headers.emplace_back(header.substr(0, colon), boost::trim_copy(header.substr(colon + 1)));
    }
    api->m_host = url.host;
    api->m_port = std::to_string(url.port ? url.port : api->m_ssl ? 443 : 80);
    api->m_name = url.host + (url.port ? ":" + api->m_port : std::string());
    api->m_path = boost::trim_right_copy_if(url.uri, [](char c) { return c == '/'; });
    return api;
  }
  //---------------------------------------------------------------------------
  api_operator::answer api_operator::ask(const char *method, const std::string &path, const std::string &body)
  {
    try
    {
      http::fields_list headers = m_headers;
      headers.emplace_back("User-Agent", "ombre-checkpoint-signer");
      headers.emplace_back("Connection", "close"); // otherwise the end of a TLS connection may take two seconds
      if (!body.empty())
        headers.emplace_back("Content-Type", "application/x-binary");
      const http::http_response_info *response = NULL;
      m_client->m_code = NO_ANSWER;
      m_client->m_size = 0;
      const bool answered = m_client->invoke(m_path + path, method, body, TIMEOUT, std::addressof(response), headers);
      const answer result{m_client->m_code, answered && response ? response->m_body : std::string()};
      m_client->disconnect();
      return answered || result.code == 401 ? result : answer{NO_ANSWER, {}};
    }
    catch (const std::exception &e)
    {
      MDEBUG(m_name << ": " << e.what());
      return {NO_ANSWER, {}};
    }
  }
  //---------------------------------------------------------------------------
  std::vector<api_operator::answer> api_operator::ask(const std::vector<std::unique_ptr<api_operator>> &operators, const char *method, const std::string &path, const std::string &body)
  {
    const clock::time_point now = clock::now();
    const auto has_pause = [now](const std::unique_ptr<api_operator> &api) { return now < api->m_pause; };
    const bool pauses = operators.size() - std::count_if(operators.begin(), operators.end(), has_pause) >= 2;
    for (const auto &api : operators)
    {
      if (api->m_client || (pauses && has_pause(api)))
        continue;
      // for TLS this makes a key, which takes some seconds on a small server
      api->m_client = std::make_shared<client>();
      api->m_client->set_server(api->m_host, api->m_port, boost::none, api->m_ssl ? epee::net_utils::ssl_support_t::e_ssl_support_enabled : epee::net_utils::ssl_support_t::e_ssl_support_disabled);
    }

    const clock::time_point deadline = clock::now() + TIMEOUT;
    std::vector<std::future<answer>> calls;
    for (const auto &api : operators)
    {
      api_operator *const one = api.get();
      if (pauses && has_pause(api))
        calls.push_back(std::async(std::launch::deferred, []() { return answer{NOT_ASKED, {}}; }));
      else
        calls.push_back(std::async(std::launch::async, [one, method, &path, &body]() { return one->ask(method, path, body); }));
    }

    std::vector<answer> answers;
    for (size_t i = 0; i < calls.size(); ++i)
    {
      // The client's own limit is for every read. An operator who sends one byte after the other could hold us for hours.
      const std::future_status status = calls[i].wait_until(deadline);
      if (status == std::future_status::timeout)
        operators[i]->m_client->shutdown();
      answers.push_back(calls[i].get());
      if (status == std::future_status::deferred)
        continue;
      if (status == std::future_status::timeout)
      {
        operators[i]->m_client.reset(); // it cannot be used again
        answers.back() = {NO_ANSWER, {}};
      }
      const int code = answers.back().code;
      if (code == NO_ANSWER || code == 429 || code >= 500)
      {
        operators[i]->m_failures = std::min(operators[i]->m_failures + 1, LONGEST_PAUSE);
        operators[i]->m_pause = clock::now() + std::chrono::minutes(operators[i]->m_failures);
      }
      else
        operators[i]->m_failures = 0;
    }
    return answers;
  }
  //---------------------------------------------------------------------------
  algorand::algorand(std::vector<std::unique_ptr<api_operator>> operators, const signer_key_pair &key, cryptonote::network_type nettype, troubles &complaints):
    m_operators(std::move(operators)),
    m_key(key),
    m_genesis_hash(get_genesis_hash(nettype)),
    m_troubles(complaints),
    m_disagreements(0)
  {
  }
  //---------------------------------------------------------------------------
  template<typename T, typename F>
  std::vector<T> algorand::ask(const std::string &path, F read)
  {
    const std::vector<api_operator::answer> answers = api_operator::ask(m_operators, "GET", path);
    std::vector<T> good;
    for (size_t i = 0; i < answers.size(); ++i)
    {
      T value{};
      std::string error = "its answer makes no sense";
      if (answers[i].code == api_operator::NOT_ASKED)
        continue; // what was wrong with him still is
      if (answers[i].code == api_operator::NO_ANSWER)
        error = "no answer";
      else if (answers[i].code != 200)
        error = "HTTP status " + std::to_string(answers[i].code) + ". " + read_message(answers[i].body);
      else if (read(answers[i].body, value, error))
      {
        good.push_back(value);
        m_troubles.clear(m_operators[i]->get_name());
        continue;
      }
      m_troubles.set(m_operators[i]->get_name(), "Algorand API " + m_operators[i]->get_name() + ": " + error, clock::now());
    }
    return good;
  }
  //---------------------------------------------------------------------------
  bool algorand::read(const cryptonote::signer_list &list, contract_state &state)
  {
    const std::vector<contract_state> states = ask<contract_state>("/v2/applications/" + std::to_string(list.app_id),
      [&list](const std::string &json, contract_state &value, std::string &error) { return read_contract(json, list, value, error); });
    if (get_common_state(states, state))
    {
      m_disagreements = 0;
      m_troubles.clear("operators");
      if (states.size() >= OPERATORS)
        m_troubles.clear("rounds");
      return true;
    }
    if (states.size() < 2)
      m_troubles.set("operators", "Fewer than two Algorand APIs show contract " + std::to_string(list.app_id) + ", so nothing can be done", clock::now());
    else if (++m_disagreements > 5)
      m_troubles.set("operators", "No two Algorand APIs show the same state of contract " + std::to_string(list.app_id) + ", so nothing can be done", clock::now());
    else
      return false; // it is normal that one of them sees a new decision some seconds before the others
    end_pauses();
    return false;
  }
  //---------------------------------------------------------------------------
  void algorand::end_pauses()
  {
    for (const auto &api : m_operators)
      api->end_pause();
  }
  //---------------------------------------------------------------------------
  bool algorand::get_params(transaction_params &params)
  {
    std::vector<transaction_params> all = ask<transaction_params>("/v2/transactions/params",
      [this](const std::string &json, transaction_params &value, std::string &error) {
        if (!read_params(json, value))
          return false;
        error = "it belongs to another network, " + value.genesis_id;
        return m_genesis_hash == crypto::null_hash || value.genesis_hash == m_genesis_hash;
      });
    // on a private network, two of them have to agree on which one it is
    for (const transaction_params &one : all)
    {
      std::vector<uint64_t> rounds, fees, min_fees;
      for (const transaction_params &other : all)
      {
        if (other.genesis_id == one.genesis_id && other.genesis_hash == one.genesis_hash)
        {
          rounds.push_back(other.last_round);
          fees.push_back(other.fee_per_byte);
          min_fees.push_back(other.min_fee);
        }
      }
      if (rounds.size() < 2)
        continue;

      // If there are two, one of them may name a round or a fee with which nobody else takes the vote. So their rounds have
      // to be near each other, which makes the vote good for both, and the higher fee counts.
      std::sort(rounds.begin(), rounds.end());
      if (rounds.size() == 2 && rounds[1] - rounds[0] > ROUNDS_BEFORE)
      {
        m_troubles.set("rounds", "Only two Algorand APIs answer, and one is far behind the other, so this signer cannot vote", clock::now());
        end_pauses();
        return false;
      }
      m_troubles.clear("rounds");
      params = {one.genesis_id, one.genesis_hash, get_middle(rounds, true), get_middle(fees, true), get_middle(min_fees, true)};
      return true;
    }
    return false;
  }
  //---------------------------------------------------------------------------
  bool algorand::send(const transaction &tx, std::string &error)
  {
    const std::vector<api_operator::answer> answers = api_operator::ask(m_operators, "POST", "/v2/transactions", tx.blob);
    bool taken = false;
    error = "no answer";
    for (size_t i = 0; i < answers.size(); ++i)
    {
      const std::string message = read_message(answers[i].body);
      // one who has got it from the others already says so
      taken = taken || answers[i].code == 200 || message.find("already in ledger") != std::string::npos;
      if (!message.empty())
        error = message;
      MDEBUG(m_operators[i]->get_name() << ": HTTP status " << answers[i].code << " for transaction " << tx.id << ". " << message);
    }
    return taken;
  }
  //---------------------------------------------------------------------------
  bool algorand::vote(const cryptonote::signer_list &list, const crypto::hash &prev_hash, const block_ref &block, std::string &id)
  {
    transaction_params params;
    if (!get_params(params))
      return false;
    const transaction tx = make_vote(m_key, params, list.app_id, prev_hash, block);
    std::string error;
    id = tx.id;
    if (send(tx, error))
    {
      m_troubles.clear("vote refused");
      return true;
    }
    // The contract refuses a vote if others have settled the height in this moment, or if it is there already, and the
    // operators have not shown it. That costs nothing.
    if (error.find("logic eval error") == std::string::npos)
      m_troubles.set("vote refused", "Algorand does not take the vote of " + get_address(m_key.get_public()) + ": " + error, clock::now());
    return false;
  }
  //---------------------------------------------------------------------------
  bool algorand::get_account(account_state &account)
  {
    const std::vector<account_state> accounts = ask<account_state>("/v2/accounts/" + get_address(m_key.get_public()) + "?exclude=all",
      [](const std::string &json, account_state &value, std::string&) { return read_account(json, value); });
    if (accounts.size() < 2)
      return false;
    std::vector<uint64_t> amounts, min_balances;
    size_t rekeyed = 0;
    for (const account_state &one : accounts)
    {
      amounts.push_back(one.amount);
      min_balances.push_back(one.min_balance);
      rekeyed += one.rekeyed;
    }
    account = {get_middle(amounts, false), get_middle(min_balances, false), rekeyed >= 2};
    return true;
  }
  //---------------------------------------------------------------------------
  bool algorand::get_created(const std::string &id, uint64_t &app_id)
  {
    // a node that has not heard of it yet answers with an error, so nothing in here is a trouble
    std::vector<uint64_t> found;
    size_t thrown_away = 0;
    for (const api_operator::answer &answer : api_operator::ask(m_operators, "GET", "/v2/transactions/pending/" + id))
    {
      uint64_t one = 0;
      std::string error;
      if (answer.code != 200)
        continue;
      if (!read_created(answer.body, one, error))
        ++thrown_away;
      else if (one)
        found.push_back(one);
    }
    std::sort(found.begin(), found.end());
    const auto twice = std::adjacent_find(found.begin(), found.end());
    app_id = twice == found.end() ? 0 : *twice;
    return thrown_away < 2;
  }
  //---------------------------------------------------------------------------
  ombred::ombred(const std::string &host, const std::string &port, boost::optional<http::login> login, cryptonote::network_type nettype, troubles &complaints):
    m_nettype(nettype == cryptonote::MAINNET ? "mainnet" : nettype == cryptonote::TESTNET ? "testnet" : nettype == cryptonote::STAGENET ? "stagenet" : "fakechain"),
    m_troubles(complaints)
  {
    m_client.set_server(host, port, std::move(login), epee::net_utils::ssl_support_t::e_ssl_support_disabled);
  }
  //---------------------------------------------------------------------------
  template<typename T>
  bool ombred::ask(const char *method, const typename T::request &request, typename T::response &response, std::chrono::seconds timeout, std::string &error)
  {
    epee::json_rpc::error answer;
    try
    {
      if (epee::net_utils::invoke_http_json_rpc("/json_rpc", method, request, response, answer, m_client, timeout))
      {
        if (response.status == CORE_RPC_STATUS_OK)
          return true;
        error = "ombred answers " + std::string(method) + " with " + response.status;
        return false;
      }
    }
    catch (const std::exception &e)
    {
      MDEBUG(method << ": " << e.what());
      answer = {};
    }
    error = answer.message.empty() ? "ombred at " + m_client.get_host() + ":" + m_client.get_port() + " does not answer" : "ombred answers " + std::string(method) + " with: " + answer.message;
    m_client.disconnect();
    return false;
  }
  //---------------------------------------------------------------------------
  bool ombred::get_info(info &result)
  {
    cryptonote::COMMAND_RPC_GET_INFO::request request = AUTO_VAL_INIT(request);
    cryptonote::COMMAND_RPC_GET_INFO::response response = AUTO_VAL_INIT(response);
    std::string error;
    if (!ask<cryptonote::COMMAND_RPC_GET_INFO>("get_info", request, response, std::chrono::seconds(20), error))
      m_troubles.set("ombred", error, clock::now());
    else if (response.nettype != m_nettype)
      m_troubles.set("ombred", "ombred runs on " + response.nettype + ", and this signer on " + m_nettype, clock::now());
    else if (response.restricted)
      m_troubles.set("ombred", "This is a restricted port of ombred. A signer needs the unrestricted one.", clock::now());
    else if (response.height > 0)
    {
      m_troubles.clear("ombred");
      result = {response.height - 1, response.synchronized, response.checkpoint_height, response.checkpoint_pending, response.refused_height, response.followed_time};
      return true;
    }
    return false;
  }
  //---------------------------------------------------------------------------
  bool ombred::get_block_hash(uint64_t height, crypto::hash &hash)
  {
    cryptonote::COMMAND_RPC_GET_BLOCK_HEADER_BY_HEIGHT::request request = AUTO_VAL_INIT(request);
    cryptonote::COMMAND_RPC_GET_BLOCK_HEADER_BY_HEIGHT::response response = AUTO_VAL_INIT(response);
    request.height = height;
    request.fill_pow_hash = false;
    std::string error;
    if (!ask<cryptonote::COMMAND_RPC_GET_BLOCK_HEADER_BY_HEIGHT>("get_block_header_by_height", request, response, std::chrono::seconds(20), error))
    {
      MDEBUG(error);
      return false;
    }
    return response.block_header.height == height && epee::string_tools::hex_to_pod(response.block_header.hash, hash);
  }
  //---------------------------------------------------------------------------
  bool ombred::submit(const cryptonote::checkpoint_record &record, checkpoint_state &state, uint64_t &signatures)
  {
    cryptonote::COMMAND_RPC_SUBMIT_CHECKPOINT::request request = AUTO_VAL_INIT(request);
    cryptonote::COMMAND_RPC_SUBMIT_CHECKPOINT::response response = AUTO_VAL_INIT(response);
    request.record = epee::string_tools::buff_to_hex_nodelimer(record.to_blob());
    std::string error;
    // it may switch to another chain before it answers
    bool good = ask<cryptonote::COMMAND_RPC_SUBMIT_CHECKPOINT>("submit_checkpoint", request, response, std::chrono::seconds(300), error);
    if (good)
    {
      const checkpoint_state states[] = {checkpoint_state::final, checkpoint_state::pending, checkpoint_state::refused};
      const auto found = std::find_if(std::begin(states), std::end(states), [&response](checkpoint_state one) { return response.state == to_string(one); });
      good = found != std::end(states);
      if (good)
        state = *found;
      else
        error = "ombred calls a checkpoint " + response.state;
      signatures = response.signatures;
    }
    if (good)
      m_troubles.clear("submit");
    else
      m_troubles.set("submit", error, clock::now());
    return good;
  }
  //---------------------------------------------------------------------------
  bool ombred::get_bond(uint64_t height, const cryptonote::signer_key &key, bool &counts, std::string &reason)
  {
    cryptonote::COMMAND_RPC_GET_CHECKPOINT::request request = AUTO_VAL_INIT(request);
    cryptonote::COMMAND_RPC_GET_CHECKPOINT::response response = AUTO_VAL_INIT(response);
    request.height = height;
    std::string error;
    if (!ask<cryptonote::COMMAND_RPC_GET_CHECKPOINT>("get_checkpoint", request, response, std::chrono::seconds(20), error))
    {
      MDEBUG(error);
      return false;
    }
    for (const auto &signer : response.signers)
    {
      if (signer.key != epee::string_tools::pod_to_hex(key))
        continue;
      counts = signer.counts;
      reason = signer.bond;
      return true;
    }
    return false;
  }
}
