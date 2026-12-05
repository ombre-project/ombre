// Ombre: wallet2 and legacy Ombre's wallet files. Distributed under the license in the LICENSE file.
//
// Legacy Ombre's wallet (1.x) keeps a wallet as two files, NAME and NAME.keys, as Ombre's does. Its keys file is
// encrypted with the password, but the secret keys inside it are not encrypted a second time, as Ombre's are.
// Upstream's wallet rewrote such a keys file to encrypt them, after which legacy Ombre's wallet could no longer open
// it; it then failed on the cache file, NAME, and advised deleting it. Ombre's wallet must refuse the keys file
// instead, leave both files as they were, say so only after the right password, and still open its own wallets.

#include <fstream>
#include <iterator>
#include <set>
#include <string>
#include <boost/filesystem.hpp>

#include "gtest/gtest.h"
#include "string_tools.h"
#include "wallet/wallet2.h"
#include "wallet/wallet_errors.h"

namespace
{
namespace fs = boost::filesystem;

// Keys files that legacy Ombre's wallet (1.5.0, ombre-wallet-cli --generate-new-wallet) made for two throwaway
// wallets, with the password "test":
//   kurz: address Shad3BCftVvgD2jpJkN1nq22d5sRkyuGUEy2HVLb4ERBdtr79nEsjde, seed "hashing snug myriad lunar assorted
//         voice ecstatic hesitate justice womanly adapt gigantic anchor hoisting"
//   long: address cashLhq71fwWCAUY33NwiWE87CuzaUTxf2RaDEKX1BjGC7cvGJCB7AwP9eA5sJh9Ff3iubmDTGwHsdb3w7VSDin24DCio1o9TU,
//         seed "testing rogue faxed injury bounced sword eclipse album inundate ahead nutshell delayed gopher kisses"
const char LEGACY_KURZ_KEYS[] =
  "f758260720ca512ef909229ff8a51b3f06e4e7e747157999f65407c40f95b81822de8e18fcf2abbc3249550e14bf567e63aa4ef36e7af48e"
  "07fb9bd52221db083dfef879df5a64f44e7360d144537be94c6ea0f8af498b4c35db3eb8b464cdc533fb6fcfe77a59fd5565e7191b44515a"
  "91aa18612152e08fe2144cb858032bff765142a9f625ae324e48cd667c077703ee2966fd2c2a1389073dc0fb2a1dec758e83d7089572cfdc"
  "3891585ff9ba4ecab5897b15776fd6f1cc85d12c6ecb870ef8ee4b6560727f68f2459b0c1649a8765e6d005061d2f53c79a4aa69bfdf6dca"
  "b748290305b2e90bfffeef4888bf0485c239d63fd558084246b75acb05bf8b931b44dcc3f0c245e3edd17c5f6aec449c7ec4d6a8a5011095"
  "9dd03d084c6ffe7355fbe2d497d5d4785f249daceb7b535ad657b165ec599fbbd6621da1d24a019a0146c216566ba8566bcc76149b9335cb"
  "ff658d158b109b93bfe19e30d8ed2241c332edb304adab5fc6c4cb7e57215bf82e1427d1a3047009e35d3912d2c505cc7e409388b852fa0d"
  "3f5b4ce4ebf0316ac2a0abdb3f788bb84f7e934fc4145f182bd57e5ea5225284a8680491f38a5d1d4dbd5e6e536e3527c4b09b016a1af7d5"
  "73c840571c4574e0181b9498bba0832d9c7e021524c927dac56cf31d1e7eb8b1dd20819ce3c794144d2025b0cb5617ad215169f72c553ce6"
  "e65c08e6b18d313f79bfdb9eb6a347ac5d5968456ac04fb75682517fb5861dcb3cfeb2f42ea09ff7751a25250f139253b64cfe90e3e522ed"
  "2738e1301c31c4d0355e05b971d6e040b4d4f39cbc76afb0db78ebfd83a4d8eefcfac4d0d1bd64c2914f050f61cd0449de98bf01c8fc87e3"
  "73418e066744a31cef0b33f103eb1cd44f13a9937b5d9cca784dc8a4228b38cef8a1071264543568d154053af96e5c4372837d220526fab2"
  "0dc70aa253d56e89e6566842fc50f51c376b07e9d517723ebc41967158d3f4e713b393fd843072569e36327798b8f7a1b48e381119952a76"
  "f86d858b6ae61c939bd52b4a27032df9c3681a24e9634b6ba1647e6110d42df8b3fedcd2cd5963f29af9c9491a6e177b9a6d534cf2055cd5"
  "38ca47ca12c5937e308f35f3e8471a3cfcff28c7e9bca6098b8f9b044775bd91cd3635f2d74be4afd6f8ca419fb1aacffe44c40a907ff46a"
  "42f6fc68b7c86dd3f22a4741a59c01234545a3dcb0a96ca163f814eeacd494f83e8cd019369881d462112199366e99c6cd86fcf1f380c347"
  "7b02818fc1661bc31699db296066be558141954950ccb6277576e27b40361ab516a1051d39aad98cbf26a1e460524c679afcffdde6292314"
  "5866e1c7ffd7359afd6c743fff491a7adafc0f5c0a2c919be7ce5ce3a7c7709292f684a68a24dce476e8a1fdf77411da2ca06ce5cf38fb69"
  "f89a8c8d54ca064a254b095372eb67ed61cca8f1d675e6b1d7168b79a19f01c44c5d426e8fafe66cee0e8594a98a1c49bc8d4d851cc4be06"
  "29a4357452472d07209aae4f3c1e01da77668befe0d56bdfddeefb11fd708b4e0b9319beed587cd755e14f0655a3d9b3e71f974f54ea75af"
  "0f89f46ff0e28fb6bfcc23b62eb1883b7f1890919e50d7696f4bab42351e7f4f556855cea576090cef59d23be7aadc8eb489eb8dba23fe99"
  "77c585b05b6a0e1aded98501d66efcd9daa0c9249d53aff9faf8145c48ff75d9471fc79cd70ab059d905a9c8e5a8e281c368a117e125bd59"
  "0e964e34d0a5855e0c94a6ee796ebab3b9fe54271c83fd28030d661718d5dcdbcf4815f5039a26e7892c8ea18148024895b940";
const char LEGACY_LONG_KEYS[] =
  "12fd4fb60c737b56d109a20bd13b62a18642ca998611cbcdf4c92393bed1b7d4674048dc5077f1820adbd3e5e1944eada19d31e3bee3e357"
  "d9d71a919815a220ad12c6944d8ec775db29cb54335104a2531e94ab744790b6e221abc13e538968032ec7f69b96bbf73c1ef9c9ace00c5c"
  "8b2da5e8401f140009ff21eea3ef6c2f2f981ee8717efbb81e56df529cf1b156a48997ca4dcd283a0d4beb3b9cb299e1d76729100659bfb7"
  "388449d09795b0c0109119ac31a6781c16e657ae4728c3448474c2779b44ebfaba03425cdfbdc2bd9ccabb37cd56f3d20440a4d52860d319"
  "76e8a9efd456a8010a646553be481c6ea6e5d69dd4b6f737edb25e7f95cee27736e6f83a87850536258d26ba30b994ab8c50efe4d85f6293"
  "bf4f2aea640b2d91f18db658871bcf29db8752a02f5ddafc396e900cb578182d55ce0c04ad5fb3af5d2d7a66196081b4692dd137644b1f34"
  "a90e092d2c3847ed57f11804fab554e744479930e7fcfe238e0f283df4c98b4f9ab5535992cc4ee54e4ef944e7ef366e65db80f2e36b8fe5"
  "7247c4fbf3f5b9e20e8c95bc753459bea4309985de382c7aec63627942534ad70611013b1e99ed3f921d1f111bbccbbf1c34b7dc746df3cc"
  "6dd1d89b6857b47e32b68460f8bd6c24cdf459cce9cc983d2512e7aaa0448c75068becc1d4fad565eadf8cce54976aa2c0277b34bd02c0a5"
  "3e38c789dcf573bc31a8d93b499b8e66046b6cfb76b3290b9d63769dc29ce1ef11c0d620dc3df9031b1a5c788f0110804a3495ad30ce0604"
  "8af864464e2d99497a37e204cc4b3c79478d01b058ea220e1f237bec9eac572d7fe867364a333b079002396d1316a3760a03a262e64f8684"
  "c31e26caae3b2dd57873c3244a42e8d8956508beba871f7dbdb52bfc66401397aa90bcfddf34e1bfe9fd2e8f1a1ff2c7b7aeed61ddb4044a"
  "5ce48bef19f4081f72e168ee7f108c5bc083616ea81fa86b68e1ccc5905977f4c24dcebb5105b5152228ce55c951939b1c903dbac2b4de84"
  "3c68380fc50fd026bdb45ecf785b128bd0cd10a537eab68d40fac84b4d27d96f0a2d5925b5afac9ae2e9078cb2aca05d222f8dd8d61f362f"
  "2d016a209bf984719ed5e0f49e83f5af289d4375dd560b2fa0ba0bd1c9ffbc23de8430f5c5feec346dbfd59557f260eb7cb429605d8ece68"
  "9483fe6a59bc5fc794c0e068a6f8712c109e2a97de17ab214224a93ccf968344b19bb4f6d7350b4a61ecd212b9bf56d5069508aa9c3d87b1"
  "89542eee483840b075eb1df54ff4a37290d4ce22396945b8da4d399d82e9d71885792ded026e02b464ff5375f78c64caf333927742b2b8af"
  "775044e5516ea310875bb713e2405f01d0156044de9cf5aa9734bcf6f258bfd8c56495aff439924aefae43b3ac39c3572ff7541e1a20291c"
  "4b2cd02dd2bdc3641254ff45430cc692af76f472ed72a45774d4e5df69d8e54205bcec7f7cad49cb52d421c3f5d3a57d808f67c25f1f164c"
  "0316bbea274d6fa6d83ed9ad2fef0fb6c44976ee74a7f94a1e1662665a59682d8b915b4e2f5f2e5f6626476ab987f0b96a0ffb297fac27a1"
  "882949bcc3f48c8c99495c721244cd9ff56d1a7ba5680548bb1430103221198dd593d4ccad83a63c97a45c58b93cf47e54b644b33053e5d0"
  "f372d330da5ea49b6327881bf9b1dfdbae6745f4bde3684522bfa43a3ccbe12a196a394c77a94135a39d0055fadc590659a2453831783763"
  "2e7609844c4d88e109e9fb";
const char LEGACY_PASSWORD[] = "test";
// stands for legacy Ombre's NAME file, which holds the wallet's cache
const char LEGACY_CACHE[] = "legacy Ombre's wallet cache";

struct legacy_wallet_file { const char *name; const char *keys_hex; };
const legacy_wallet_file LEGACY_WALLETS[] = {{"kurz", LEGACY_KURZ_KEYS}, {"long", LEGACY_LONG_KEYS}};

struct temp_folder
{
  const fs::path path = fs::temp_directory_path() / fs::unique_path("ombre-legacy-wallet-%%%%-%%%%-%%%%");
  temp_folder() { fs::create_directories(path); }
  ~temp_folder() { boost::system::error_code ec; fs::remove_all(path, ec); }
};

std::string read_file(const fs::path &path)
{
  std::ifstream in(path.string(), std::ios::binary);
  return std::string(std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>());
}

void write_file(const fs::path &path, const std::string &data)
{
  std::ofstream out(path.string(), std::ios::binary);
  out.write(data.data(), data.size());
}

std::set<std::string> file_names(const fs::path &folder)
{
  std::set<std::string> names;
  for (fs::directory_iterator it(folder), end; it != end; ++it)
    names.insert(it->path().filename().string());
  return names;
}

// Writes the legacy wallet's two files into the folder; returns the keys file's contents.
std::string make_legacy_wallet(const fs::path &folder, const legacy_wallet_file &wallet)
{
  std::string keys;
  if (!epee::string_tools::parse_hexstr_to_binbuff(std::string(wallet.keys_hex), keys))
    throw std::runtime_error(std::string("bad hex in the ") + wallet.name + " keys file");
  write_file(folder / (std::string(wallet.name) + ".keys"), keys);
  write_file(folder / wallet.name, LEGACY_CACHE);
  return keys;
}

void expect_unchanged(const fs::path &folder, const legacy_wallet_file &wallet, const std::string &keys)
{
  EXPECT_TRUE(keys == read_file(folder / (std::string(wallet.name) + ".keys"))) << "the keys file changed";
  EXPECT_EQ(LEGACY_CACHE, read_file(folder / wallet.name)) << "the cache file changed";
  EXPECT_EQ(file_names(folder), (std::set<std::string>{wallet.name, std::string(wallet.name) + ".keys"}));
}
}

TEST(legacy_wallet, refused_and_unchanged)
{
  for (const legacy_wallet_file &wallet : LEGACY_WALLETS)
  {
    SCOPED_TRACE(wallet.name);
    temp_folder folder;
    const std::string keys = make_legacy_wallet(folder.path, wallet);
    const std::string path = (folder.path / wallet.name).string();
    std::string error;
    try
    {
      tools::wallet2 w;
      w.load(path, LEGACY_PASSWORD);
    }
    catch (const std::exception &e)
    {
      error = e.what();
    }
    EXPECT_NE(error.find(wallet.name + std::string(".keys was made by another wallet, such as legacy Ombre's, and has "
                                                    "not been changed")), std::string::npos) << "error: " << error;
    expect_unchanged(folder.path, wallet, keys);
    // simplewallet advises deleting the cache file only when this says the password is right
    EXPECT_FALSE(tools::wallet2::verify_password(path + ".keys", LEGACY_PASSWORD, false, hw::get_device("default"), 1));
    expect_unchanged(folder.path, wallet, keys);
  }
}

TEST(legacy_wallet, wrong_password)
{
  for (const legacy_wallet_file &wallet : LEGACY_WALLETS)
  {
    SCOPED_TRACE(wallet.name);
    temp_folder folder;
    const std::string keys = make_legacy_wallet(folder.path, wallet);
    tools::wallet2 w;
    EXPECT_THROW(w.load((folder.path / wallet.name).string(), "wrong"), tools::error::invalid_password);
    expect_unchanged(folder.path, wallet, keys);
  }
}

TEST(legacy_wallet, ombre_wallet_opens)
{
  temp_folder folder;
  const std::string path = (folder.path / "ombre").string();
  std::string address;
  {
    tools::wallet2 w;
    w.generate(path, LEGACY_PASSWORD);
    address = w.get_address_as_str();
  }
  tools::wallet2 w;
  ASSERT_NO_THROW(w.load(path, LEGACY_PASSWORD));
  EXPECT_EQ(address, w.get_address_as_str());
  EXPECT_TRUE(tools::wallet2::verify_password(path + ".keys", LEGACY_PASSWORD, false, hw::get_device("default"), 1));
}
