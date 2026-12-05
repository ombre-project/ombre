// Ombre: BlockchainLMDB::open() and legacy Ombre's database. Distributed under the license in the LICENSE file.
//
// Legacy Ombre's daemon (1.x) and Ombre's keep their database in the same folder, <data folder>/lmdb, and both use
// ~/.ombre as the default data folder. Legacy Ombre's database is LMDB version 1; every Ombre database starts at
// version 5. open() must refuse an older database in every mode before anything writes to it, so that its data file
// stays byte for byte as it was, and must still open Ombre's own database in every mode.

#include <cstdint>
#include <cstring>
#include <fstream>
#include <iterator>
#include <set>
#include <stdexcept>
#include <string>
#include <boost/filesystem.hpp>

#include "gtest/gtest.h"
#include "string_tools.h"
#include "blockchain_db/blockchain_db.h"
#include "blockchain_db/lmdb/db_lmdb.h"

namespace
{
namespace fs = boost::filesystem;

// Legacy Ombre's mainnet genesis block, as its daemon stores it: major and minor version 1, timestamp 0, no previous
// block, nonce 10000, the miner transaction GENESIS_TX of legacy Ombre's cryptonote_config.h, no other transaction.
const char LEGACY_GENESIS_BLOCK[] =
  "0101000000000000000000000000000000000000000000000000000000000000000000102700"
  "00013c01ff00018094ebdc0302bc7ae26c871f8f18415e0fbd4776f9d4dbd5297c126bd99e26cf218ea0d6ec4a2101450a7665ca17a5ef3c"
  "691898068994569bb033012598c43068161b119459232700";

const int MODES[] = {0, DBF_SAFE, DBF_FAST, DBF_FASTEST, DBF_RDONLY};

struct temp_folder
{
  const fs::path path = fs::temp_directory_path() / fs::unique_path("ombre-legacy-db-%%%%-%%%%-%%%%");
  temp_folder() { fs::create_directories(path); }
  ~temp_folder() { boost::system::error_code ec; fs::remove_all(path, ec); }
};

std::string read_file(const fs::path &path)
{
  std::ifstream in(path.string(), std::ios::binary);
  return std::string(std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>());
}

std::set<std::string> file_names(const fs::path &folder)
{
  std::set<std::string> names;
  for (fs::directory_iterator it(folder), end; it != end; ++it)
    names.insert(it->path().filename().string());
  return names;
}

void check(int rc, const char *what)
{
  if (rc)
    throw std::runtime_error(std::string(what) + ": " + mdb_strerror(rc));
}

// A database laid out as legacy Ombre's daemon writes one: the 13 tables it keeps (with their flags), the genesis
// block, and "version" in the properties table.
void make_legacy_database(const fs::path &folder, uint32_t version)
{
  struct table { const char *name; unsigned int flags; };
  const unsigned int dup = MDB_INTEGERKEY | MDB_DUPSORT | MDB_DUPFIXED;
  const table tables[] = {{"blocks", MDB_INTEGERKEY}, {"block_info", dup}, {"block_heights", dup},
    {"txs", MDB_INTEGERKEY}, {"tx_indices", dup}, {"tx_outputs", MDB_INTEGERKEY}, {"output_txs", dup},
    {"output_amounts", dup}, {"spent_keys", dup}, {"txpool_meta", 0}, {"txpool_blob", 0},
    {"hf_versions", MDB_INTEGERKEY}, {"properties", 0}};
  std::string block;
  if (!epee::string_tools::parse_hexstr_to_binbuff(std::string(LEGACY_GENESIS_BLOCK), block))
    throw std::runtime_error("bad hex in LEGACY_GENESIS_BLOCK");

  MDB_env *env;
  check(mdb_env_create(&env), "mdb_env_create");
  MDB_txn *txn = nullptr;
  try
  {
    check(mdb_env_set_maxdbs(env, 32), "mdb_env_set_maxdbs");
    check(mdb_env_open(env, folder.string().c_str(), 0, 0644), "mdb_env_open");
    check(mdb_txn_begin(env, nullptr, 0, &txn), "mdb_txn_begin");
    for (const table &t : tables)
    {
      MDB_dbi dbi;
      check(mdb_dbi_open(txn, t.name, t.flags | MDB_CREATE, &dbi), t.name);
      if (!strcmp(t.name, "blocks"))
      {
        uint64_t height = 0;
        MDB_val k = {sizeof(height), &height}, v = {block.size(), &block[0]};
        check(mdb_put(txn, dbi, &k, &v, 0), "put block");
      }
      else if (!strcmp(t.name, "properties"))
      {
        MDB_val k = {sizeof("version"), (void *)"version"}, v = {sizeof(version), &version}; // the key keeps its NUL
        check(mdb_put(txn, dbi, &k, &v, 0), "put version");
      }
    }
    check(mdb_txn_commit(txn), "mdb_txn_commit");
    txn = nullptr;
  }
  catch (...)
  {
    if (txn)
      mdb_txn_abort(txn);
    mdb_env_close(env);
    throw;
  }
  mdb_env_close(env);
}
}

TEST(legacy_database, refused_and_unchanged)
{
  for (uint32_t version = 0; version < 5; ++version)
  {
    for (int mode : MODES)
    {
      SCOPED_TRACE("LMDB version " + std::to_string(version) + ", mode " + std::to_string(mode));
      temp_folder folder;
      ASSERT_NO_THROW(make_legacy_database(folder.path, version));
      const fs::path data_file = folder.path / CRYPTONOTE_BLOCKCHAINDATA_FILENAME;
      const std::string before = read_file(data_file);
      ASSERT_FALSE(before.empty());

      cryptonote::BlockchainLMDB db;
      std::string error;
      try
      {
        db.open(folder.path.string(), mode);
      }
      catch (const std::exception &e)
      {
        error = e.what();
      }
      EXPECT_NE(error.find("made by another chain (LMDB version " + std::to_string(version) + ")"), std::string::npos)
        << "error: " << error;
      EXPECT_FALSE(db.is_open());
      // the size first: a data file mapped for writing grows to the map size, 1 GB
      const uintmax_t size_after = fs::file_size(data_file);
      EXPECT_EQ(before.size(), size_after) << "the data file's size changed";
      if (size_after == before.size())
        EXPECT_TRUE(before == read_file(data_file)) << "the data file's contents changed";
      EXPECT_EQ(file_names(folder.path), (std::set<std::string>{CRYPTONOTE_BLOCKCHAINDATA_FILENAME,
                                                                  CRYPTONOTE_BLOCKCHAINDATA_LOCK_FILENAME}));
    }
  }
}

TEST(legacy_database, ombre_database_opens)
{
  temp_folder folder;
  {
    cryptonote::BlockchainLMDB db;
    ASSERT_NO_THROW(db.open(folder.path.string()));
    db.close();
  }
  for (int mode : MODES)
  {
    SCOPED_TRACE("mode " + std::to_string(mode));
    cryptonote::BlockchainLMDB db;
    ASSERT_NO_THROW(db.open(folder.path.string(), mode));
    EXPECT_TRUE(db.is_open());
    db.close();
  }
}
