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

// ombre-checkpoint-signer: the program of one of the five signers that docs/SIGNED_CHECKPOINTS.md is about.
// docs/CHECKPOINT_SIGNER.md says how to use it.

#include <atomic>
#include <iostream>
#include <thread>
#ifndef _WIN32
#include <sys/stat.h>
#endif
#include <boost/algorithm/string/trim.hpp>
#include <boost/filesystem.hpp>
#include <boost/format.hpp>
#include <boost/program_options.hpp>

#include "api.h"
#include "common/command_line.h"
#include "common/util.h"
#include "cryptonote_basic/cryptonote_format_utils.h"
#include "file_io_utils.h"
#include "misc_log_ex.h"
#include "signer.h"
#include "string_tools.h"
#include "string_tools_lexical.h"
#include "version.h"

#undef MONERO_DEFAULT_LOG_CATEGORY
#define MONERO_DEFAULT_LOG_CATEGORY "signer"

namespace
{
  using namespace checkpoint_signer;
  namespace po = boost::program_options;

  const command_line::arg_descriptor<std::string> arg_command = {"command", "", ""};
  const command_line::arg_descriptor<std::string> arg_key_file = {"key-file", "The file with the signer's key. What he has signed last is in another one beside it, whose name ends in .signed", ""};
  const command_line::arg_descriptor<std::vector<std::string>> arg_algorand_api = {"algorand-api", "The API of an Algorand node, as https://host/path. If its operator wants a key: \"https://host/path Header: value\". "
      "Give this option three times, for three different operators; only what two of them say counts"};
  const command_line::arg_descriptor<std::string> arg_daemon_address = {"daemon-address", "Host and unrestricted RPC port of the signer's own ombred. Without it: 127.0.0.1 and the default port", ""};
  const command_line::arg_descriptor<std::string> arg_daemon_login = {"daemon-login", "user:password, if ombred was started with --rpc-login", ""};
  const command_line::arg_descriptor<bool> arg_testnet = {"testnet", "For Ombre's testnet. Its contract is on Algorand's TestNet", false};
  const command_line::arg_descriptor<bool> arg_stagenet = {"stagenet", "For Ombre's stagenet. Its contract is on Algorand's TestNet", false};
  const command_line::arg_descriptor<bool> arg_regtest = {"regtest", "For tests with a private chain of Ombre, and whatever Algorand network the APIs belong to", false};
  const command_line::arg_descriptor<std::vector<std::string>> arg_test_signer_list = {"test-signer-list", "With --regtest: a signer list, as for ombred"};
  const command_line::arg_descriptor<uint32_t> arg_test_turn = {"test-turn", "With --regtest: how many milliseconds a signer's turn takes", 10000};
  const command_line::arg_descriptor<std::string> arg_test_reorg_limit = {"test-reorg-limit", "With --regtest: blocks:seconds, as for ombred", ""};
  const command_line::arg_descriptor<std::string> arg_confirm_block = {"confirm-block", "After a long pause: a block of the chain that the signers are to go on with, as height:hash", ""};
  const command_line::arg_descriptor<std::string> arg_signers = {"signers", "For create-contract: the public keys of the five signers, with commas between them. With --bond, a signer is KEY/exempt or KEY/ADDRESS/PROOF, "
      "as in the signer list", ""};
  const command_line::arg_descriptor<std::string> arg_bond = {"bond", "For create-contract, if some signers are from outside: how much each of these holds, in OMB", ""};
  const command_line::arg_descriptor<uint64_t> arg_start_height = {"start-height", "For create-contract: the block that the contract starts with. Without it: ombred's last final checkpoint, or the first block if there is none", 0, true};
  const command_line::arg_descriptor<std::string> arg_log_file = {"log-file", "Write the log to this file, too", ""};
  const command_line::arg_descriptor<std::string> arg_log_level = {"log-level", "0-4 or categories", ""};
  const command_line::arg_descriptor<std::string> arg_config_file = {"config-file", "A file with these options, as name=value", ""};

  constexpr uint64_t ALGO = 1000000;                       // its smallest part is a millionth
  constexpr uint64_t LOW_BALANCE = 5 * ALGO;               // about a month's votes
  constexpr std::chrono::hours ACCOUNT_CHECK{1};

  const char USAGE[] =
    "ombre-checkpoint-signer <command> [options]\n\n"
    "Commands:\n"
    "  new-key          make a key, and show the public key and the Algorand address that belong to it\n"
    "  create-contract  create the contract on Algorand for five signers\n"
    "  status           show what this signer, his ombred and the contract hold\n"
    "  run              vote and sign, until the program is stopped\n\n"
    "docs/CHECKPOINT_SIGNER.md explains all this.\n";

  std::string to_hex(const cryptonote::signer_key &key)
  {
    return epee::string_tools::pod_to_hex(key);
  }

  std::string to_algo(uint64_t amount)
  {
    return (boost::format("%d.%03d ALGO") % (amount / ALGO) % (amount % ALGO / 1000)).str();
  }

  int fail(const std::string &text)
  {
    std::cerr << "Error: " << text << std::endl;
    return 1;
  }

  bool read_key(const std::string &path, signer_key_pair &key, std::string &error)
  {
    if (path.empty())
    {
      error = "--key-file is missing";
      return false;
    }
#ifndef _WIN32
    struct stat status;
    if (::stat(path.c_str(), &status) == 0 && (status.st_mode & (S_IRWXG | S_IRWXO)))
    {
      error = "others may read " + path + ". If nobody has, chmod 600 is enough; otherwise it takes a new key";
      return false;
    }
#endif
    std::string text;
    if (!epee::file_io_utils::load_file_to_string(path, text, 4096))
    {
      error = "cannot read " + path;
      return false;
    }
    boost::trim(text);
    const epee::wipeable_string secret(std::move(text)); // this wipes the text
    if (!signer_key_pair::from_seed(secret, key))
    {
      error = path + " does not hold a key";
      return false;
    }
    return true;
  }

  void show_key(const signer_key_pair &key)
  {
    std::cout << "Public key, for the signer list: " << to_hex(key.get_public()) << std::endl;
    std::cout << "Algorand address, for the fees:  " << get_address(key.get_public()) << std::endl;
  }

  int new_key(const std::string &path)
  {
    if (path.empty())
      return fail("--key-file is missing");
    boost::system::error_code error;
    if (boost::filesystem::exists(path, error))
      return fail(path + " is there already");
    const signer_key_pair key = signer_key_pair::generate();
    const epee::wipeable_string seed = key.get_seed();
    std::string text(seed.data(), seed.size());
    const bool saved = epee::file_io_utils::save_string_to_file(path, text += '\n');
    memwipe(&text[0], text.size());
    signer_key_pair again;
    std::string reason;
    if (!saved || !read_key(path, again, reason) || again.get_public() != key.get_public())
      return fail("cannot write " + path + ". " + reason);
    std::cout << "The key is in " << path << ". Whoever has this file can vote and sign as this signer." << std::endl;
    show_key(key);
    return 0;
  }

  //! reads "a:b", with a number before the colon
  bool split(const std::string &text, uint64_t &number, std::string &rest)
  {
    const size_t colon = text.find(':');
    if (colon == std::string::npos || !epee::string_tools::get_xtype_from_string(number, text.substr(0, colon)))
      return false;
    rest = text.substr(colon + 1);
    return true;
  }

  //! everything that the other commands need
  struct settings
  {
    cryptonote::network_type nettype;
    signer::pause_limit pause;
    boost::optional<block_ref> confirmed;
    signer_key_pair key;
    std::vector<cryptonote::signer_list> lists;
    std::unique_ptr<algorand> contracts;
    std::unique_ptr<ombred> daemon;
    troubles complaints;
  };

  bool read_settings(const po::variables_map &vm, settings &all, std::string &error)
  {
    const bool testnet = command_line::get_arg(vm, arg_testnet), stagenet = command_line::get_arg(vm, arg_stagenet), regtest = command_line::get_arg(vm, arg_regtest);
    if (testnet + stagenet + regtest > 1)
    {
      error = "--testnet, --stagenet and --regtest contradict each other";
      return false;
    }
    all.nettype = testnet ? cryptonote::TESTNET : stagenet ? cryptonote::STAGENET : regtest ? cryptonote::FAKECHAIN : cryptonote::MAINNET;
    if (!read_key(command_line::get_arg(vm, arg_key_file), all.key, error))
      return false;

    all.lists = cryptonote::signed_checkpoints::get_lists(all.nettype);
    const std::vector<std::string> test_lists = command_line::get_arg(vm, arg_test_signer_list);
    const std::string limit = command_line::get_arg(vm, arg_test_reorg_limit), confirmed = command_line::get_arg(vm, arg_confirm_block);
    if (!regtest && (!test_lists.empty() || !command_line::is_arg_defaulted(vm, arg_test_turn) || !limit.empty()))
    {
      error = "--test-signer-list, --test-turn and --test-reorg-limit work with --regtest only";
      return false;
    }
    std::string rest;
    if (!limit.empty() && (!split(limit, all.pause.blocks, rest) || !epee::string_tools::get_xtype_from_string(all.pause.seconds, rest)))
    {
      error = "wrong format of --test-reorg-limit: " + limit;
      return false;
    }
    if (!confirmed.empty())
    {
      all.confirmed = block_ref{0, {}};
      if (!split(confirmed, all.confirmed->height, rest) || !epee::string_tools::hex_to_pod(rest, all.confirmed->hash))
      {
        error = "--confirm-block needs the height of a block and its hash, with a colon between them";
        return false;
      }
    }
    for (const std::string &text : test_lists)
    {
      all.lists.emplace_back();
      if (!cryptonote::signer_list::from_string(text, all.lists.back()))
      {
        error = "wrong format of --test-signer-list: " + text;
        return false;
      }
    }
    if (!cryptonote::signed_checkpoints().init(all.nettype, all.lists))
    {
      error = "the signer lists are not possible";
      return false;
    }

    const std::vector<std::string> texts = command_line::get_arg(vm, arg_algorand_api);
    std::vector<std::unique_ptr<api_operator>> operators;
    for (const std::string &text : texts)
    {
      std::string reason;
      operators.push_back(api_operator::from_string(text, reason));
      if (!operators.back())
      {
        error = "--algorand-api " + text.substr(0, text.find(' ')) + ": " + reason;
        return false;
      }
      for (size_t i = 0; i + 1 < operators.size(); ++i)
      {
        if (operators[i]->get_name() == operators.back()->get_name())
        {
          error = "--algorand-api: " + operators[i]->get_name() + " is there twice, but it takes three different operators";
          return false;
        }
      }
    }
    if (operators.size() != algorand::OPERATORS)
    {
      error = "it takes three --algorand-api, and there " + std::string(operators.size() == 1 ? "is " : "are ") + std::to_string(operators.size());
      return false;
    }
    all.contracts.reset(new algorand(std::move(operators), all.key, all.nettype, all.complaints));

    std::string address = command_line::get_arg(vm, arg_daemon_address), host = "127.0.0.1", port;
    const size_t colon = address.rfind(':');
    if (address.empty())
      port = std::to_string(cryptonote::get_config(all.nettype).RPC_DEFAULT_PORT);
    else if (colon != std::string::npos && colon > 0)
    {
      host = address.substr(0, colon);
      port = address.substr(colon + 1);
    }
    uint16_t number = 0;
    if (!epee::string_tools::get_xtype_from_string(number, port) || number == 0)
    {
      error = "--daemon-address needs a host and a port, such as 127.0.0.1:" + std::to_string(cryptonote::get_config(all.nettype).RPC_DEFAULT_PORT);
      return false;
    }
    boost::optional<epee::net_utils::http::login> login;
    const std::string user = command_line::get_arg(vm, arg_daemon_login);
    if (!user.empty())
    {
      if (user.find(':') == std::string::npos)
      {
        error = "--daemon-login needs a user and a password, with a colon between them";
        return false;
      }
      login = epee::net_utils::http::login(user.substr(0, user.find(':')), user.substr(user.find(':') + 1));
    }
    all.daemon.reset(new ombred(host, port, std::move(login), all.nettype, all.complaints));
    return true;
  }

  int create_contract(const po::variables_map &vm, settings &all)
  {
    // the signer list as the release will have it, but for the ID of the contract
    const std::string signers = command_line::get_arg(vm, arg_signers), bond = command_line::get_arg(vm, arg_bond);
    const int number = all.lists.empty() ? 1 : all.lists.back().number + 1;
    const auto get_line = [&](const std::string &first_height, uint64_t app_id) {
      return std::to_string(number) + ":" + first_height + ":" + std::to_string(app_id) + ":" + std::to_string(CONTRACT_THRESHOLD) + ":" + (bond.empty() ? "" : bond + ":") + signers;
    };
    cryptonote::signer_list list = AUTO_VAL_INIT(list);
    if (!cryptonote::signer_list::from_string(get_line("0", 0), list) || list.keys.size() != CONTRACT_SIGNERS || !cryptonote::signed_checkpoints().init(all.nettype, {list}))
      return fail(bond.empty() ? "--signers needs five different public keys with commas between them, as new-key shows them. If some signers are from outside, it takes --bond, too." :
          "--signers needs five different signers with commas between them, each one as KEY/exempt or KEY/ADDRESS/PROOF. At least three must be exempt, and --bond is a sum in OMB.");

    node::info info;
    if (!all.daemon->get_info(info))
      return fail("ombred is needed for the block that the contract starts with");
    block_ref start{info.final_height, {}};
    if (command_line::has_arg(vm, arg_start_height))
      start.height = command_line::get_arg(vm, arg_start_height);
    if (start.height > info.final_height)
      return fail("the contract may only start with the first block, height 0, or with one up to the last final checkpoint, height " + std::to_string(info.final_height));
    if (!all.daemon->get_block_hash(start.height, start.hash))
      return fail("ombred does not know block " + std::to_string(start.height));

    transaction_params params;
    if (!all.contracts->get_params(params))
      return fail("two of the three Algorand APIs must work, and belong to the same network");
    const transaction tx = make_contract(all.key, params, start, list);
    std::cout << "Creating the contract on " << params.genesis_id << ". It starts with block " << epee::string_tools::pod_to_hex(start.hash) << " at height " << start.height << "." << std::endl;
    std::string error;
    if (!all.contracts->send(tx, error))
      return fail("Algorand does not take the transaction: " + error + ". The account " + get_address(all.key.get_public()) + " needs 0.501 ALGO for it, besides the fees for its votes.");
    std::cout << "Transaction " << tx.id << std::endl;

    for (int i = 0; i < 60 && list.app_id == 0; ++i)
    {
      std::this_thread::sleep_for(std::chrono::seconds(1));
      if (!all.contracts->get_created(tx.id, list.app_id))
        return fail("Algorand has thrown the transaction away");
    }
    contract_state state;
    if (list.app_id == 0 || !all.contracts->read(list, state) || state.latest != start || state.has_decision())
      return fail("the contract is not there after a minute. Look for the transaction before you try again.");

    std::cout << "The contract has the app ID " << list.app_id << "." << std::endl;
    std::cout << "Signer list " << number << ": " << get_line(all.lists.empty() ? "0" : "FIRST_HEIGHT", list.app_id) << std::endl;
    return 0;
  }

  //! whether the signer's account can pay for his votes; false if nobody knows
  bool check_account(settings &all, account_state &account)
  {
    if (!all.contracts->get_account(account))
      return false;
    const std::string address = get_address(all.key.get_public());
    if (account.rekeyed)
      all.complaints.set("account", "Another key signs for the Algorand account " + address + " now, so this signer cannot vote any more. "
          "Somebody else had his key, so the signers need a new list.", clock::now());
    else if (account.amount < account.min_balance + LOW_BALANCE)
      all.complaints.set("account", "The Algorand account " + address + " has " + to_algo(account.amount) + ", and " +
          to_algo(account.min_balance) + " of it must stay there. A vote costs 0.001 ALGO.", clock::now());
    else
      all.complaints.clear("account");
    return true;
  }

  int show_status(const po::variables_map &vm, settings &all)
  {
    show_key(all.key);
    transaction_params params;
    bool good = all.contracts->get_params(params);
    if (good)
      std::cout << "Algorand network:                " << params.genesis_id << ", last block " << params.last_round << std::endl;
    account_state account;
    good = good && check_account(all, account);
    if (good)
      std::cout << "Algorand account:                " << to_algo(account.amount) << ", " << to_algo(account.min_balance) << " of it must stay there" << std::endl;

    signed_file file(command_line::get_arg(vm, arg_key_file) + ".signed");
    if (!file.load(all.key))
      return fail("the file beside the key that ends in .signed is damaged, or belongs to another key");
    if (file.get_last())
      std::cout << "Signed last:                     block " << epee::string_tools::pod_to_hex(file.get_last()->body.hash) << " at height " << file.get_last()->body.height << std::endl;

    node::info info;
    if (!all.daemon->get_info(info))
      return 1;
    std::cout << "ombred:                          last block " << info.top << (info.synchronized ? ", synchronized" : ", not synchronized") << ", ";
    if (info.final_height)
      std::cout << "checkpoint " << info.final_height << " is final";
    else
      std::cout << "no checkpoint is final";
    if (info.pending_height)
      std::cout << ", " << info.pending_height << " is pending";
    std::cout << std::endl;
    std::cout << "ombred has followed its chain:   " << info.followed_time / 3600 << " h " << info.followed_time / 60 % 60 << " min, block by block" << std::endl;
    good = good && info.synchronized;

    signer me(*all.daemon, *all.contracts, all.complaints, file, all.key, all.nettype, all.lists);
    me.set_pause(all.pause, all.confirmed);
    const uint64_t round = signer::get_round(info.top);
    const cryptonote::signer_list *list = me.get_list(round);
    if (!list)
      return fail("no signer list is in force yet");
    const size_t number = me.get_number(*list);
    std::cout << "Signer list " << std::to_string(list->number) << ":                   " <<
        (number < list->keys.size() ? "this is signer " + std::to_string(number) : std::string("this key is not in it")) << std::endl;
    if (list->bonds.count(number))
    {
      bool counts = false;
      std::string reason = "ombred does not know this signer";
      all.daemon->get_bond(info.top, all.key.get_public(), counts, reason);
      std::cout << "Bond of " << cryptonote::print_money(list->bond) << " OMB: " << (counts ? "it counts" : "it does not count, " + reason) << std::endl;
      good = good && counts;
    }
    contract_state state;
    if (!all.contracts->read(*list, state))
      return 1;
    std::cout << "Contract " << list->app_id << ": last decision at height " << state.latest.height << ", block " << epee::string_tools::pod_to_hex(state.latest.hash) <<
        ", program version " << get_contract_version(list->app_id) << std::endl;
    for (size_t i = 0; i < state.votes.size(); ++i)
    {
      std::cout << "  signer " << i << ", " << get_address(list->keys[i]) << (list->bonds.count(i) ? ", with a bond: " : ": ");
      if (state.votes[i].height)
        std::cout << "votes for block " << epee::string_tools::pod_to_hex(state.votes[i].hash) << " at height " << state.votes[i].height << std::endl;
      else
        std::cout << "no vote since then" << std::endl;
    }
    me.check_progress(*list, state, round, clock::now());
    crypto::hash hash;
    if (!me.check_pause(state, info, clock::now()) && all.daemon->get_block_hash(round, hash))
      std::cout << "If the other signers have the same block there: --confirm-block=" << round << ":" << epee::string_tools::pod_to_hex(hash) << std::endl;
    return good && number < list->keys.size() && all.complaints.empty() ? 0 : 1;
  }

  int run(const po::variables_map &vm, settings &all)
  {
    signed_file file(command_line::get_arg(vm, arg_key_file) + ".signed");
    if (!file.load(all.key))
      return fail("the file beside the key that ends in .signed is damaged, or belongs to another key. It keeps this signer from signing two blocks "
          "for one height, so remove it only if you are sure that no other program signs with this key.");

    const std::chrono::milliseconds turn(command_line::get_arg(vm, arg_test_turn));
    signer me(*all.daemon, *all.contracts, all.complaints, file, all.key, all.nettype, all.lists, turn);
    me.set_pause(all.pause, all.confirmed);
    const bool listed = std::any_of(all.lists.begin(), all.lists.end(), [&me](const cryptonote::signer_list &list) { return me.get_number(list) < list.keys.size(); });
    if (!listed)
      return fail("this key is in no signer list of this network: " + to_hex(all.key.get_public()));

    static std::atomic<bool> stopping{false};
    tools::signal_handler::install([](int) { stopping = true; });
    MGINFO("Checkpoint signer " << to_hex(all.key.get_public()) << ", Algorand address " << get_address(all.key.get_public()));

    clock::time_point next_check = clock::now();
    while (!stopping)
    {
      try
      {
        const clock::time_point now = clock::now();
        me.look(now);
        account_state account;
        if (now >= next_check)
          next_check = now + (check_account(all, account) ? std::chrono::duration_cast<clock::duration>(ACCOUNT_CHECK) : std::chrono::minutes(5));
        all.complaints.clear("signer");
      }
      catch (const std::exception &e)
      {
        all.complaints.set("signer", std::string("Unexpected: ") + e.what(), clock::now());
      }
      const clock::time_point next = clock::now() + std::min<std::chrono::milliseconds>(std::chrono::seconds(1), turn / 10);
      while (!stopping && clock::now() < next)
        std::this_thread::sleep_for(std::chrono::milliseconds(20));
    }
    tools::signal_handler::ignore();
    MGINFO("Stopped");
    return 0;
  }
}

int main(int argc, char *argv[])
{
  TRY_ENTRY();

  tools::on_startup();
#ifdef NDEBUG
  tools::disable_core_dumps();
#endif
  tools::set_strict_default_file_permissions(true);
  epee::string_tools::set_module_name_and_folder(argv[0]);

  po::options_description options("Options");
  command_line::add_arg(options, command_line::arg_help);
  command_line::add_arg(options, command_line::arg_version);
  po::options_description desc_settings;
  command_line::add_arg(desc_settings, arg_key_file);
  command_line::add_arg(desc_settings, arg_algorand_api);
  command_line::add_arg(desc_settings, arg_daemon_address);
  command_line::add_arg(desc_settings, arg_daemon_login);
  command_line::add_arg(desc_settings, arg_testnet);
  command_line::add_arg(desc_settings, arg_stagenet);
  command_line::add_arg(desc_settings, arg_regtest);
  command_line::add_arg(desc_settings, arg_test_signer_list);
  command_line::add_arg(desc_settings, arg_test_turn);
  command_line::add_arg(desc_settings, arg_test_reorg_limit);
  command_line::add_arg(desc_settings, arg_confirm_block);
  command_line::add_arg(desc_settings, arg_signers);
  command_line::add_arg(desc_settings, arg_bond);
  command_line::add_arg(desc_settings, arg_start_height);
  command_line::add_arg(desc_settings, arg_log_file);
  command_line::add_arg(desc_settings, arg_log_level);
  command_line::add_arg(options, arg_config_file);
  options.add(desc_settings);
  po::options_description all_options;
  command_line::add_arg(all_options, arg_command);
  all_options.add(options);
  po::positional_options_description positional;
  positional.add(arg_command.name, 1);

  po::variables_map vm;
  std::string error;
  try
  {
    po::store(po::command_line_parser(argc, argv).options(all_options).positional(positional).run(), vm);
    const std::string config_file = command_line::get_arg(vm, arg_config_file);
    if (!config_file.empty())
    {
      if (!boost::filesystem::exists(config_file))
        return fail("cannot find " + config_file);
      po::store(po::parse_config_file<char>(config_file.c_str(), desc_settings), vm);
    }
    po::notify(vm);
  }
  catch (const std::exception &e)
  {
    return fail(e.what());
  }
  if (command_line::get_arg(vm, command_line::arg_version))
  {
    std::cout << "Ombre '" << MONERO_RELEASE_NAME << "' (v" << MONERO_VERSION_FULL << ")" << std::endl;
    return 0;
  }
  const std::string command = command_line::get_arg(vm, arg_command);
  if (command_line::get_arg(vm, command_line::arg_help) || command.empty())
  {
    std::cout << "Ombre '" << MONERO_RELEASE_NAME << "' (v" << MONERO_VERSION_FULL << ")" << std::endl << std::endl << USAGE << std::endl << options << std::endl;
    return command.empty() && !command_line::get_arg(vm, command_line::arg_help) ? 1 : 0;
  }

  mlog_configure(command_line::get_arg(vm, arg_log_file), true);
  // a certificate that is not valid should be named, and not only the missing answer
  mlog_set_log(command_line::is_arg_defaulted(vm, arg_log_level) ? "0,net.ssl:ERROR" : command_line::get_arg(vm, arg_log_level).c_str());

  if (command == "new-key")
    return new_key(command_line::get_arg(vm, arg_key_file));
  if (command != "create-contract" && command != "status" && command != "run")
    return fail("there is no command " + command + ". Try --help.");
  settings all;
  if (!read_settings(vm, all, error))
    return fail(error);
  return command == "run" ? run(vm, all) : command == "status" ? show_status(vm, all) : create_contract(vm, all);

  CATCH_ENTRY_L0("main", 1);
}
