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

#include "algorand.h"

#include <algorithm>
#include <iterator>
#include <map>
#include <memory>
#include <stdexcept>
#include <openssl/evp.h>
#include <rapidjson/document.h>
#include <sodium/core.h>
#include <sodium/crypto_sign.h>

#include "contract.h"
#include "hex.h"
#include "string_coding.h"
#include "string_tools.h"

namespace
{
  using checkpoint_signer::block_ref;

  static_assert(crypto_sign_SECRETKEYBYTES == 64 && crypto_sign_SEEDBYTES == checkpoint_signer::signer_key_pair::SEED_SIZE, "unexpected sizes");

  static_assert(cryptonote::signer_list::LEAST_EXEMPT == 2, "contract.teal asks for two");

  constexpr size_t KEY_SIZE = sizeof(cryptonote::signer_key);
  constexpr size_t BLOCK_SIZE = 8 + sizeof(crypto::hash);                             // height and hash

  std::string from_hex(const char *text)
  {
    std::string blob;
    if (!epee::string_tools::parse_hexstr_to_binbuff(text, blob))
      throw std::runtime_error("wrong hex");
    return blob;
  }

  std::string to_string(const crypto::hash &hash)
  {
    return std::string(hash.data, sizeof(hash.data));
  }

  std::string to_string(const cryptonote::signer_key &key)
  {
    return std::string(key.begin(), key.end());
  }

  std::string sha512_256(const std::string &data)
  {
    unsigned char digest[EVP_MAX_MD_SIZE];
    unsigned int size = 0;
    if (EVP_Digest(data.data(), data.size(), digest, &size, EVP_sha512_256(), NULL) != 1 || size != 32)
      throw std::runtime_error("SHA-512/256 failed");
    return std::string(reinterpret_cast<const char*>(digest), size);
  }

  //! RFC 4648, without the padding
  std::string base32(const std::string &data)
  {
    static const char letters[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
    std::string text;
    uint32_t buffer = 0;
    unsigned bits = 0;
    for (const char c : data)
    {
      buffer = buffer << 8 | static_cast<uint8_t>(c);
      for (bits += 8; bits >= 5; bits -= 5)
        text += letters[buffer >> (bits - 5) & 31];
    }
    if (bits > 0)
      text += letters[buffer << (5 - bits) & 31];
    return text;
  }

  // Algorand's numbers in a contract: 8 bytes, the highest first
  std::string big_endian(uint64_t value, size_t size = 8)
  {
    std::string bytes(size, '\0');
    for (; size > 0; value >>= 8)
      bytes[--size] = static_cast<char>(value);
    return bytes;
  }

  uint64_t get_number(const std::string &bytes, size_t at)
  {
    uint64_t value = 0;
    for (size_t i = 0; i < 8; ++i)
      value = value << 8 | static_cast<uint8_t>(bytes[at + i]);
    return value;
  }

  block_ref get_block(const std::string &bytes, size_t at)
  {
    block_ref block{get_number(bytes, at), {}};
    std::copy_n(bytes.data() + at + 8, sizeof(block.hash.data), block.hash.data);
    return block;
  }

  // MessagePack, in the only form in which Algorand takes it: the names in a map are sorted, every number is as short as
  // possible, and nothing is there that is zero or empty
  std::string pack(uint64_t value)
  {
    if (value < 0x80)
      return std::string(1, static_cast<char>(value));
    if (value <= 0xff)
      return '\xcc' + big_endian(value, 1);
    if (value <= 0xffff)
      return '\xcd' + big_endian(value, 2);
    if (value <= 0xffffffff)
      return '\xce' + big_endian(value, 4);
    return '\xcf' + big_endian(value, 8);
  }

  std::string pack_text(const std::string &text)
  {
    if (text.size() > 0xff)
      throw std::runtime_error("text too long");
    return (text.size() < 32 ? std::string(1, static_cast<char>(0xa0 | text.size())) : '\xd9' + big_endian(text.size(), 1)) + text;
  }

  std::string pack_bytes(const std::string &bytes)
  {
    if (bytes.size() > 0xffff)
      throw std::runtime_error("too many bytes");
    return (bytes.size() <= 0xff ? '\xc4' + big_endian(bytes.size(), 1) : '\xc5' + big_endian(bytes.size(), 2)) + bytes;
  }

  std::string pack_list(const std::vector<std::string> &items)
  {
    if (items.size() > 15)
      throw std::runtime_error("list too long");
    std::string blob(1, static_cast<char>(0x90 | items.size()));
    for (const std::string &item : items)
      blob += pack_bytes(item);
    return blob;
  }

  typedef std::map<std::string, std::string> fields; //!< packed values by their names

  std::string pack(const fields &values)
  {
    if (values.size() > 15)
      throw std::runtime_error("map too long");
    std::string blob(1, static_cast<char>(0x80 | values.size()));
    for (const auto &value : values)
      blob += pack_text(value.first) + value.second;
    return blob;
  }

  void add(fields &values, const char *name, uint64_t value)
  {
    if (value)
      values[name] = pack(value);
  }

  //! adds what every transaction has, and signs it; its size with the signature may be up to `size` bytes
  checkpoint_signer::transaction finish(const checkpoint_signer::signer_key_pair &key, const checkpoint_signer::transaction_params &params, fields values, size_t size)
  {
    using namespace checkpoint_signer;
    const uint64_t for_size = params.fee_per_byte > MOST_FEE / size ? MOST_FEE : params.fee_per_byte * size;
    add(values, "fee", std::min(std::max(params.min_fee, for_size), MOST_FEE));
    add(values, "fv", params.last_round > ROUNDS_BEFORE ? params.last_round - ROUNDS_BEFORE : 0);
    add(values, "lv", params.last_round + ROUNDS_AFTER);
    values["gen"] = pack_text(params.genesis_id);
    values["gh"] = pack_bytes(to_string(params.genesis_hash));
    values["snd"] = pack_bytes(to_string(key.get_public()));
    values["type"] = pack_text("appl");

    const std::string message = "TX" + pack(values);
    const cryptonote::checkpoint_signature signature = key.sign(message);
    return {base32(sha512_256(message)), pack({{"sig", pack_bytes(std::string(signature.begin(), signature.end()))}, {"txn", message.substr(2)}})};
  }

  //! the first four bytes of a method's hash are its name in a call
  std::string get_method(const char *signature)
  {
    return sha512_256(signature).substr(0, 4);
  }

  //! nothing else from an operator may reach a terminal
  bool is_printable(char c)
  {
    return c >= ' ' && c <= '~';
  }

  // JSON from somebody else. The iterative parser takes any depth without using up the stack.
  bool parse(const std::string &json, rapidjson::Document &document)
  {
    document.Parse<rapidjson::kParseIterativeFlag>(json.data(), json.size());
    return !document.HasParseError() && document.IsObject();
  }

  const rapidjson::Value *find(const rapidjson::Value &object, const char *name)
  {
    if (!object.IsObject())
      return NULL;
    const auto member = object.FindMember(name);
    return member == object.MemberEnd() ? NULL : &member->value;
  }

  bool get(const rapidjson::Value &object, const char *name, uint64_t &number)
  {
    const rapidjson::Value *value = find(object, name);
    if (!value || !value->IsUint64())
      return false;
    number = value->GetUint64();
    return true;
  }

  bool get(const rapidjson::Value &object, const char *name, std::string &text)
  {
    const rapidjson::Value *value = find(object, name);
    if (!value || !value->IsString())
      return false;
    text.assign(value->GetString(), value->GetStringLength());
    return true;
  }

  bool get_bytes(const rapidjson::Value &object, const char *name, std::string &bytes)
  {
    std::string text;
    if (!get(object, name, text))
      return false;
    bytes = epee::string_encoding::base64_decode(text);
    return epee::string_encoding::base64_encode(bytes) == text;
  }
}

namespace checkpoint_signer
{
  constexpr size_t signer_key_pair::SEED_SIZE;
  //---------------------------------------------------------------------------
  void signer_key_pair::set_seed(const uint8_t *seed)
  {
    if (sodium_init() < 0 || crypto_sign_seed_keypair(m_public.data(), m_secret.data(), seed) != 0)
      throw std::runtime_error("libsodium does not work");
  }
  //---------------------------------------------------------------------------
  signer_key_pair signer_key_pair::generate()
  {
    signer_key_pair key;
    if (sodium_init() < 0 || crypto_sign_keypair(key.m_public.data(), key.m_secret.data()) != 0)
      throw std::runtime_error("libsodium does not work");
    return key;
  }
  //---------------------------------------------------------------------------
  bool signer_key_pair::from_seed(const epee::wipeable_string &text, signer_key_pair &key)
  {
    epee::mlocked<tools::scrubbed_arr<uint8_t, SEED_SIZE>> seed;
    if (!text.hex_to_pod(tools::unwrap(seed)))
      return false;
    key.set_seed(seed.data());
    return true;
  }
  //---------------------------------------------------------------------------
  epee::wipeable_string signer_key_pair::get_seed() const
  {
    return epee::to_hex::wipeable_string({m_secret.data(), SEED_SIZE});
  }
  //---------------------------------------------------------------------------
  cryptonote::checkpoint_signature signer_key_pair::sign(const std::string &message) const
  {
    cryptonote::checkpoint_signature signature;
    if (crypto_sign_detached(signature.data(), NULL, reinterpret_cast<const unsigned char*>(message.data()), message.size(), m_secret.data()) != 0)
      throw std::runtime_error("libsodium does not work");
    return signature;
  }
  //---------------------------------------------------------------------------
  unsigned get_contract_version(uint64_t app_id)
  {
    return app_id == FIRST_CONTRACT ? 1 : 2;
  }
  //---------------------------------------------------------------------------
  const std::string &get_contract_program(unsigned version)
  {
    static const std::string first = from_hex(FIRST_CONTRACT_PROGRAM), second = from_hex(CONTRACT_PROGRAM);
    return version == 1 ? first : second;
  }
  //---------------------------------------------------------------------------
  const std::string &get_clear_program()
  {
    static const std::string program = from_hex(CLEAR_PROGRAM);
    return program;
  }
  //---------------------------------------------------------------------------
  crypto::hash get_genesis_hash(cryptonote::network_type nettype)
  {
    const char *text =
      nettype == cryptonote::MAINNET ? "c061c4d8fc1dbdded2d7604be4568e3f6d041987ac37bde4b620b5ab39248adf" :
      nettype == cryptonote::TESTNET || nettype == cryptonote::STAGENET ? "4863b518a4b3c84ec810f22d4f1081cb0f71f059a7ac20dec62f7f70e5093a22" : NULL;
    crypto::hash hash = crypto::null_hash;
    if (text && !epee::string_tools::hex_to_pod(text, hash))
      throw std::runtime_error("wrong hex");
    return hash;
  }
  //---------------------------------------------------------------------------
  std::string get_address(const cryptonote::signer_key &key)
  {
    const std::string bytes = to_string(key);
    return base32(bytes + sha512_256(bytes).substr(28));
  }
  //---------------------------------------------------------------------------
  transaction make_vote(const signer_key_pair &key, const transaction_params &params, uint64_t app_id, const crypto::hash &prev_hash, const block_ref &block)
  {
    static const std::string method = get_method("vote(byte[32],uint64,byte[32])void");
    fields values;
    add(values, "apid", app_id);
    values["apaa"] = pack_list({method, to_string(prev_hash), big_endian(block.height), to_string(block.hash)});
    return finish(key, params, values, 350);
  }
  //---------------------------------------------------------------------------
  transaction make_contract(const signer_key_pair &key, const transaction_params &params, const block_ref &start, const cryptonote::signer_list &list)
  {
    static const std::string method = get_method("create(uint64,byte[32],address[5],bool[5])void");
    if (list.keys.size() != CONTRACT_SIGNERS)
      throw std::runtime_error("the contract is for five signers");
    std::string keys;
    uint8_t exempt = 0; // the highest bit is for signer 0
    for (size_t i = 0; i < list.keys.size(); ++i)
    {
      keys += to_string(list.keys[i]);
      if (list.bonds.count(i) == 0)
        exempt |= 0x80 >> i;
    }

    fields values;
    values["apaa"] = pack_list({method, big_endian(start.height), to_string(start.hash), keys, std::string(1, static_cast<char>(exempt))});
    values["apap"] = pack_bytes(get_contract_program(2));
    values["apsu"] = pack_bytes(get_clear_program());
    values["apgs"] = pack({{"nbs", pack(CONTRACT_BYTE_SLICES)}});
    return finish(key, params, values, 1000);
  }
  //---------------------------------------------------------------------------
  bool read_contract(const std::string &json, const cryptonote::signer_list &list, contract_state &state, std::string &error)
  {
    rapidjson::Document document;
    uint64_t app_id = 0;
    const rapidjson::Value *params = parse(json, document) ? find(document, "params") : NULL;
    if (!params || !get(document, "id", app_id) || app_id != list.app_id)
    {
      error = "this is not contract " + std::to_string(list.app_id);
      return false;
    }
    if (list.keys.size() != CONTRACT_SIGNERS || list.threshold != CONTRACT_THRESHOLD)
    {
      error = "signer list " + std::to_string(list.number) + " is not for three of five signers, as the contract is";
      return false;
    }
    const unsigned version = get_contract_version(app_id);
    std::string approval, clear;
    if (!get_bytes(*params, "approval-program", approval) || approval != get_contract_program(version) ||
        !get_bytes(*params, "clear-state-program", clear) || clear != get_clear_program())
    {
      error = "contract " + std::to_string(app_id) + " has another program";
      return false;
    }

    const rapidjson::Value *global_state = find(*params, "global-state");
    std::map<std::string, std::string> values;
    if (global_state && global_state->IsArray())
    {
      for (const rapidjson::Value &entry : global_state->GetArray())
      {
        const rapidjson::Value *value = find(entry, "value");
        std::string name, bytes;
        if (value && get_bytes(entry, "key", name) && get_bytes(*value, "bytes", bytes))
          values[name] = bytes;
      }
    }
    error = "the state of contract " + std::to_string(app_id) + " is damaged";
    const std::string latest = values["latest"];
    if (latest.size() != 2 * BLOCK_SIZE)
      return false;
    contract_state found{get_block(latest, 0), get_block(latest, BLOCK_SIZE), {}};
    const size_t vote_at = KEY_SIZE + (version == 1 ? 0 : 1); // since version 2, a byte before it says whether he is exempt
    for (size_t i = 0; i < CONTRACT_SIGNERS; ++i)
    {
      const std::string signer = values[std::to_string(i)];
      if (signer.size() != vote_at + BLOCK_SIZE)
        return false;
      if (signer.compare(0, KEY_SIZE, to_string(list.keys[i])) != 0)
      {
        error = "contract " + std::to_string(app_id) + " has another signer " + std::to_string(i);
        return false;
      }
      const bool exempt = list.bonds.count(i) == 0;
      if (version != 1 && signer[KEY_SIZE] != (exempt ? 1 : 0))
      {
        error = "for contract " + std::to_string(app_id) + ", signer " + std::to_string(i) + (exempt ? " has a bond" : " is exempt from a bond") + ", but not in signer list " +
            std::to_string(list.number);
        return false;
      }
      found.votes.push_back(get_block(signer, vote_at));
    }
    state = found;
    error.clear();
    return true;
  }
  //---------------------------------------------------------------------------
  bool get_common_state(const std::vector<contract_state> &shown, contract_state &state)
  {
    for (const contract_state &one : shown)
    {
      std::vector<contract_state> same;
      std::copy_if(shown.begin(), shown.end(), std::back_inserter(same),
        [&one](const contract_state &other) { return other.latest == one.latest && other.before == one.before; });
      if (same.size() < 2)
        continue;

      state = {one.latest, one.before, std::vector<block_ref>(CONTRACT_SIGNERS, {0, crypto::null_hash})};
      for (size_t i = 0; i < CONTRACT_SIGNERS; ++i)
        for (const contract_state &first : same)
          if (std::count_if(same.begin(), same.end(), [&first, i](const contract_state &second) { return second.votes[i] == first.votes[i]; }) >= 2)
            state.votes[i] = first.votes[i];
      return true;
    }
    return false;
  }
  //---------------------------------------------------------------------------
  bool read_params(const std::string &json, transaction_params &params)
  {
    rapidjson::Document document;
    std::string genesis_hash;
    if (!parse(json, document) || !get(document, "genesis-id", params.genesis_id) || params.genesis_id.empty() || params.genesis_id.size() > 0xff ||
        !std::all_of(params.genesis_id.begin(), params.genesis_id.end(), is_printable) ||
        !get_bytes(document, "genesis-hash", genesis_hash) || genesis_hash.size() != sizeof(params.genesis_hash.data) ||
        !get(document, "last-round", params.last_round) || !get(document, "fee", params.fee_per_byte) || !get(document, "min-fee", params.min_fee))
      return false;
    std::copy(genesis_hash.begin(), genesis_hash.end(), params.genesis_hash.data);
    return true;
  }
  //---------------------------------------------------------------------------
  bool read_account(const std::string &json, account_state &account)
  {
    rapidjson::Document document;
    if (!parse(json, document) || !get(document, "amount", account.amount) || !get(document, "min-balance", account.min_balance))
      return false;
    std::string authority;
    account.rekeyed = get(document, "auth-addr", authority) && !authority.empty();
    return true;
  }
  //---------------------------------------------------------------------------
  bool read_created(const std::string &json, uint64_t &app_id, std::string &error)
  {
    rapidjson::Document document;
    if (!parse(json, document))
    {
      error = "not an answer";
      return false;
    }
    uint64_t round = 0;
    app_id = 0;
    if (get(document, "confirmed-round", round) && round > 0)
      get(document, "application-index", app_id);
    error.clear();
    get(document, "pool-error", error);
    return error.empty();
  }
  //---------------------------------------------------------------------------
  std::string read_message(const std::string &json)
  {
    rapidjson::Document document;
    std::string message;
    if (!parse(json, document) || !get(document, "message", message))
      return {};
    message.resize(std::min<size_t>(message.size(), 300));
    std::replace_if(message.begin(), message.end(), [](char c) { return !is_printable(c); }, '?');
    return message;
  }
}
