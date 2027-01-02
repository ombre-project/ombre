// Copyright (c) 2023, The Monero Project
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

#include "unit_tests_utils.h"
#include "gtest/gtest.h"

#include "file_io_utils.h"
#include "wallet/pending_tx_validation.h"
#include "wallet/wallet2.h"
#include "common/util.h"

using namespace boost::filesystem;
using namespace epee::file_io_utils;

// upstream's test wallet, converted for Ombre: its keys give this address with Ombre's mainnet prefix 7
static constexpr const char WALLET_00fd416a_PRIMARY_ADDRESS[] =
    "2F6dHufsUSkJbqSiUvYfS3BfhEdxZmv8pDt25oW1LzxrZv9Uq6ARagiFViMGUE3gJk5VPWingCXVf1p2tyAy6SUeSJGeChS";

TEST(wallet_storage, store_to_file2file)
{
    const path source_wallet_file = unit_test::data_dir / "wallet_00fd416a";
    const path interm_wallet_file = unit_test::data_dir / "wallet_00fd416a_copy_file2file";
    const path target_wallet_file = unit_test::data_dir / "wallet_00fd416a_new_file2file";

    ASSERT_TRUE(is_file_exist(source_wallet_file.string()));
    ASSERT_TRUE(is_file_exist(source_wallet_file.string() + ".keys"));

    tools::copy_file(source_wallet_file.string(), interm_wallet_file.string());
    tools::copy_file(source_wallet_file.string() + ".keys", interm_wallet_file.string() + ".keys");

    ASSERT_TRUE(is_file_exist(interm_wallet_file.string()));
    ASSERT_TRUE(is_file_exist(interm_wallet_file.string() + ".keys"));

    if (is_file_exist(target_wallet_file.string()))
        remove(target_wallet_file);
    if (is_file_exist(target_wallet_file.string() + ".keys"))
        remove(target_wallet_file.string() + ".keys");
    ASSERT_FALSE(is_file_exist(target_wallet_file.string()));
    ASSERT_FALSE(is_file_exist(target_wallet_file.string() + ".keys"));

    epee::wipeable_string password("beepbeep");

    const auto files_are_expected = [&]()
    {
        EXPECT_FALSE(is_file_exist(interm_wallet_file.string()));
        EXPECT_FALSE(is_file_exist(interm_wallet_file.string() + ".keys"));
        EXPECT_TRUE(is_file_exist(target_wallet_file.string()));
        EXPECT_TRUE(is_file_exist(target_wallet_file.string() + ".keys"));
    };

    {
        tools::wallet2 w;
        w.load(interm_wallet_file.string(), password);
        const std::string primary_address = w.get_address_as_str();
        EXPECT_EQ(WALLET_00fd416a_PRIMARY_ADDRESS, primary_address);
        w.store_to(target_wallet_file.string(), password);
        files_are_expected();
    }

    files_are_expected();

    {
        tools::wallet2 w;
        w.load(target_wallet_file.string(), password);
        const std::string primary_address = w.get_address_as_str();
        EXPECT_EQ(WALLET_00fd416a_PRIMARY_ADDRESS, primary_address);
        w.store_to("", "");
        files_are_expected();
    }

    files_are_expected();
}

TEST(wallet_storage, store_to_mem2file)
{
    const path target_wallet_file = unit_test::data_dir / "wallet_mem2file";

    if (is_file_exist(target_wallet_file.string()))
        remove(target_wallet_file);
    if (is_file_exist(target_wallet_file.string() + ".keys"))
        remove(target_wallet_file.string() + ".keys");
    ASSERT_FALSE(is_file_exist(target_wallet_file.string()));
    ASSERT_FALSE(is_file_exist(target_wallet_file.string() + ".keys"));

    epee::wipeable_string password("beepbeep2");

    {
        tools::wallet2 w;
        w.generate("", password);
        w.store_to(target_wallet_file.string(), password);

        EXPECT_TRUE(is_file_exist(target_wallet_file.string()));
        EXPECT_TRUE(is_file_exist(target_wallet_file.string() + ".keys"));
    }

    EXPECT_TRUE(is_file_exist(target_wallet_file.string()));
    EXPECT_TRUE(is_file_exist(target_wallet_file.string() + ".keys"));

    {
        tools::wallet2 w;
        w.load(target_wallet_file.string(), password);

        EXPECT_TRUE(is_file_exist(target_wallet_file.string()));
        EXPECT_TRUE(is_file_exist(target_wallet_file.string() + ".keys"));
    }

    EXPECT_TRUE(is_file_exist(target_wallet_file.string()));
    EXPECT_TRUE(is_file_exist(target_wallet_file.string() + ".keys"));
}

TEST(wallet_storage, change_password_same_file)
{
    const path source_wallet_file = unit_test::data_dir / "wallet_00fd416a";
    const path interm_wallet_file = unit_test::data_dir / "wallet_00fd416a_copy_change_password_same";

    ASSERT_TRUE(is_file_exist(source_wallet_file.string()));
    ASSERT_TRUE(is_file_exist(source_wallet_file.string() + ".keys"));

    tools::copy_file(source_wallet_file.string(), interm_wallet_file.string());
    tools::copy_file(source_wallet_file.string() + ".keys", interm_wallet_file.string() + ".keys");

    ASSERT_TRUE(is_file_exist(interm_wallet_file.string()));
    ASSERT_TRUE(is_file_exist(interm_wallet_file.string() + ".keys"));

    epee::wipeable_string old_password("beepbeep");
    epee::wipeable_string new_password("meepmeep");

    {
        tools::wallet2 w;
        w.load(interm_wallet_file.string(), old_password);
        const std::string primary_address = w.get_address_as_str();
        EXPECT_EQ(WALLET_00fd416a_PRIMARY_ADDRESS, primary_address);
        w.change_password(w.get_wallet_file(), old_password, new_password);
    }

    {
        tools::wallet2 w;
        w.load(interm_wallet_file.string(), new_password);
        const std::string primary_address = w.get_address_as_str();
        EXPECT_EQ(WALLET_00fd416a_PRIMARY_ADDRESS, primary_address);
    }

    {
        tools::wallet2 w;
        EXPECT_THROW(w.load(interm_wallet_file.string(), old_password), tools::error::invalid_password);
    }
}

TEST(wallet_storage, change_password_different_file)
{
    const path source_wallet_file = unit_test::data_dir / "wallet_00fd416a";
    const path interm_wallet_file = unit_test::data_dir / "wallet_00fd416a_copy_change_password_diff";
    const path target_wallet_file = unit_test::data_dir / "wallet_00fd416a_new_change_password_diff";

    ASSERT_TRUE(is_file_exist(source_wallet_file.string()));
    ASSERT_TRUE(is_file_exist(source_wallet_file.string() + ".keys"));

    tools::copy_file(source_wallet_file.string(), interm_wallet_file.string());
    tools::copy_file(source_wallet_file.string() + ".keys", interm_wallet_file.string() + ".keys");

    ASSERT_TRUE(is_file_exist(interm_wallet_file.string()));
    ASSERT_TRUE(is_file_exist(interm_wallet_file.string() + ".keys"));

    if (is_file_exist(target_wallet_file.string()))
        remove(target_wallet_file);
    if (is_file_exist(target_wallet_file.string() + ".keys"))
        remove(target_wallet_file.string() + ".keys");
    ASSERT_FALSE(is_file_exist(target_wallet_file.string()));
    ASSERT_FALSE(is_file_exist(target_wallet_file.string() + ".keys"));

    epee::wipeable_string old_password("beepbeep");
    epee::wipeable_string new_password("meepmeep");

    {
        tools::wallet2 w;
        w.load(interm_wallet_file.string(), old_password);
        const std::string primary_address = w.get_address_as_str();
        EXPECT_EQ(WALLET_00fd416a_PRIMARY_ADDRESS, primary_address);
        w.change_password(target_wallet_file.string(), old_password, new_password);
    }

    EXPECT_FALSE(is_file_exist(interm_wallet_file.string()));
    EXPECT_FALSE(is_file_exist(interm_wallet_file.string() + ".keys"));
    EXPECT_TRUE(is_file_exist(target_wallet_file.string()));
    EXPECT_TRUE(is_file_exist(target_wallet_file.string() + ".keys"));

    {
        tools::wallet2 w;
        w.load(target_wallet_file.string(), new_password);
        const std::string primary_address = w.get_address_as_str();
        EXPECT_EQ(WALLET_00fd416a_PRIMARY_ADDRESS, primary_address);
    }
}

TEST(wallet_storage, change_password_in_memory)
{
    const epee::wipeable_string password1("monero");
    const epee::wipeable_string password2("means money");
    const epee::wipeable_string password_wrong("is traceable");

    tools::wallet2 w;
    w.generate("", password1);
    const std::string primary_address_1 = w.get_address_as_str();
    w.change_password("", password1, password2);
    const std::string primary_address_2 = w.get_address_as_str();
    EXPECT_EQ(primary_address_1, primary_address_2);

    EXPECT_THROW(w.change_password("", password_wrong, password1), tools::error::invalid_password);
}

TEST(wallet_storage, change_password_mem2file)
{
    const path target_wallet_file = unit_test::data_dir / "wallet_change_password_mem2file";

    if (is_file_exist(target_wallet_file.string()))
        remove(target_wallet_file);
    if (is_file_exist(target_wallet_file.string() + ".keys"))
        remove(target_wallet_file.string() + ".keys");
    ASSERT_FALSE(is_file_exist(target_wallet_file.string()));
    ASSERT_FALSE(is_file_exist(target_wallet_file.string() + ".keys"));

    const epee::wipeable_string password1("https://safecurves.cr.yp.to/rigid.html");
    const epee::wipeable_string password2(
        "https://csrc.nist.gov/csrc/media/projects/crypto-standards-development-process/documents/dualec_in_x982_and_sp800-90.pdf");
    
    std::string primary_address_1, primary_address_2;
    {
        tools::wallet2 w;
        w.generate("", password1);
        primary_address_1 = w.get_address_as_str();
        w.change_password(target_wallet_file.string(), password1, password2);
    }

    EXPECT_TRUE(is_file_exist(target_wallet_file.string()));
    EXPECT_TRUE(is_file_exist(target_wallet_file.string() + ".keys"));

    {
        tools::wallet2 w;
        w.load(target_wallet_file.string(), password2);
        primary_address_2 = w.get_address_as_str();
    }

    EXPECT_EQ(primary_address_1, primary_address_2);
}

// Ombre: a keys file is made from keys that are encrypted in memory. When they are not, the file has to stay as it is.
TEST(wallet_storage, keeps_the_keys_file_while_the_keys_in_memory_are_decrypted)
{
    const path wallet_file = unit_test::data_dir / "wallet_decrypted_in_memory";
    const std::string keys_file = wallet_file.string() + ".keys";
    remove(wallet_file);
    remove(keys_file);

    const epee::wipeable_string password("beepbeep"), new_password("boopboop");
    std::string address;
    {
        tools::wallet2 w;
        w.generate(wallet_file.string(), password);
        address = w.get_address_as_str();
        std::string before, after;
        ASSERT_TRUE(load_file_to_string(keys_file, before));

        w.decrypt_keys(password);
        EXPECT_THROW(w.rewrite(wallet_file.string(), password), tools::error::file_save_error);
        ASSERT_TRUE(load_file_to_string(keys_file, after));
        EXPECT_EQ(before, after);

        w.encrypt_keys(password);
        EXPECT_NO_THROW(w.rewrite(wallet_file.string(), password));
        ASSERT_TRUE(load_file_to_string(keys_file, after));
        EXPECT_NE(before, after);
    }
    {
        tools::wallet2 w;
        ASSERT_NO_THROW(w.load(wallet_file.string(), password));
        EXPECT_EQ(address, w.get_address_as_str());

        w.decrypt_keys(password);
        EXPECT_THROW(w.change_password(wallet_file.string(), password, new_password), tools::error::file_save_error);
    }
    {
        tools::wallet2 w;
        ASSERT_NO_THROW(w.load(wallet_file.string(), password));
        EXPECT_EQ(address, w.get_address_as_str());
    }
}

// Ombre: a new wallet with the name of an existing one is refused. The object kept that name all the same, and when the
// program went on to use it, it wrote its own empty data over the other wallet's (Monero's fix 690fc6dad).
TEST(wallet_storage, a_refused_new_wallet_leaves_the_existing_one_alone)
{
    const path wallet_file = unit_test::data_dir / "wallet_with_the_same_name";
    const std::string keys_file = wallet_file.string() + ".keys";
    remove(wallet_file);
    remove(keys_file);

    const epee::wipeable_string password("beepbeep");
    std::string address, before, after;
    {
        tools::wallet2 w;
        w.generate(wallet_file.string(), password);
        address = w.get_address_as_str();
    }
    ASSERT_TRUE(load_file_to_string(wallet_file.string(), before));
    {
        tools::wallet2 w;
        EXPECT_THROW(w.generate(wallet_file.string(), password), tools::error::file_exists);
        EXPECT_EQ("", w.get_wallet_file());
        EXPECT_EQ("", w.get_keys_file());
        w.store();
    }
    ASSERT_TRUE(load_file_to_string(wallet_file.string(), after));
    EXPECT_TRUE(before == after);
    {
        tools::wallet2 w;
        ASSERT_NO_THROW(w.load(wallet_file.string(), password));
        EXPECT_EQ(address, w.get_address_as_str());
    }
    remove(wallet_file);
    remove(keys_file);
}

TEST(wallet_sign, requires_the_selected_private_key)
{
    const epee::wipeable_string password("test-password");
    const std::string message("message to sign");
    const cryptonote::subaddress_index subaddress{0, 1};

    tools::wallet2 full(cryptonote::MAINNET, 1, true);
    full.generate("", password);
    tools::wallet2 view_only(cryptonote::MAINNET, 1, true);
    view_only.generate("", password, full.get_address(), full.get_account().get_keys().m_view_secret_key);
    ASSERT_TRUE(view_only.watch_only());

    for (const auto index : {cryptonote::subaddress_index{0, 0}, subaddress})
    {
        for (const auto type : {tools::wallet2::sign_with_spend_key, tools::wallet2::sign_with_view_key})
        {
            const std::string signature = full.sign(message, type, index);
            const auto result = full.verify(message, full.get_subaddress(index), signature);
            EXPECT_TRUE(result.valid);
            EXPECT_EQ(type, result.type);
        }
    }

    const std::string view_signature = view_only.sign(message, tools::wallet2::sign_with_view_key);
    const auto view_result = full.verify(message, full.get_address(), view_signature);
    EXPECT_TRUE(view_result.valid);
    EXPECT_EQ(tools::wallet2::sign_with_view_key, view_result.type);
    EXPECT_THROW(view_only.sign(message, tools::wallet2::sign_with_spend_key), std::runtime_error);
    EXPECT_THROW(view_only.sign(message, tools::wallet2::sign_with_spend_key, subaddress), std::runtime_error);
    EXPECT_THROW(view_only.sign(message, tools::wallet2::sign_with_view_key, subaddress), std::runtime_error);
}

// Ombre's own test: Monero's fix, in its pull request #11708, came without one. Signing without RingCT ends the program if
// a member of the ring is no public key, so the wallet has to find that before it signs what somebody hands it.
TEST(wallet_sign, refuses_unsigned_transactions_with_an_invalid_ring_member)
{
    const epee::wipeable_string password("test-password");
    tools::wallet2 wallet(cryptonote::MAINNET, 1, true);
    wallet.generate("", password);
    const cryptonote::account_public_address address = wallet.get_address();

    crypto::public_key real, decoy, invalid;
    crypto::secret_key secret;
    crypto::generate_keys(real, secret);
    crypto::generate_keys(decoy, secret);
    memset(invalid.data, 0xff, sizeof(invalid.data));
    ASSERT_FALSE(crypto::check_key(invalid));

    cryptonote::tx_source_entry source{};
    source.amount = 5;
    source.push_output(0, real, source.amount);
    source.push_output(1, decoy, source.amount);
    tools::wallet2::tx_construction_data tx{};
    tx.sources.push_back(source);
    tx.splitted_dsts.emplace_back(source.amount, address, false);
    ASSERT_FALSE(tx.use_rct);

    const auto check = [&] {
        tools::wallet::sanity_check_unsigned_tx_set({tx}, wallet.get_account().get_keys(),
            {{address.m_spend_public_key, {0, 0}}});
    };
    EXPECT_NO_THROW(check());
    tx.sources[0].outputs[1].second.dest = rct::pk2rct(invalid);
    EXPECT_THROW(check(), std::runtime_error);
}
