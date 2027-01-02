// Ombre: tests of those who read the node's database while ombred makes it larger.
// Distributed under the license in the LICENSE file.

#include "gtest/gtest.h"

#include <chrono>
#include <future>

#include "cryptonote_basic/cryptonote_format_utils.h"
#include "cryptonote_core/cryptonote_core.h"
#include "blockchain_db/testdb.h"

// Whoever enlarges the database inside of ombred holds the lock of the chain and waits until nobody reads any more.
// get_coinbase_tx_sum, which explorers ask for, reads its blocks in one long transaction, and took that same lock in the
// middle of it for the fees of each block. If it came too late, both waited for each other, and the node stood still
// (Monero's fix ea04c71c4).
namespace
{
struct one_block: cryptonote::BaseTestDB
{
  cryptonote::block block{};
  cryptonote::blobdata tx_blob;

  one_block(uint64_t reward, uint64_t fee)
  {
    m_open = true;
    cryptonote::transaction tx{};
    tx.version = 2;
    tx.vin.push_back(cryptonote::txin_to_key{0, {1}, {}});
    tx.rct_signatures.type = rct::RCTTypeBulletproofPlus;
    tx.rct_signatures.txnFee = fee;
    std::stringstream stream;
    binary_archive<true> archive(stream);
    EXPECT_TRUE(tx.serialize_base(archive));
    tx_blob = stream.str();
    block.miner_tx.vout.resize(1);
    block.miner_tx.vout[0].amount = reward + fee;
    block.tx_hashes.push_back(crypto::cn_fast_hash(tx_blob.data(), tx_blob.size()));
  }
  uint64_t height() const override { return 1; }
  bool for_blocks_range(const uint64_t &, const uint64_t &, std::function<bool(uint64_t, const crypto::hash &, const cryptonote::block &)> f) const override
  {
    return f(0, crypto::null_hash, block);
  }
  bool get_pruned_tx_blob(const crypto::hash &hash, cryptonote::blobdata &blob) const override
  {
    blob = tx_blob;
    return hash == block.tx_hashes[0];
  }
};
}

TEST(database_growth, sums_do_not_wait_for_the_chain)
{
  const std::pair<uint8_t, uint64_t> hard_forks[] = {{1, 0}, {0, 0}};
  const cryptonote::test_options options{hard_forks, 0};
  cryptonote::core core(nullptr);
  cryptonote::Blockchain &chain = core.get_blockchain_storage();
  ASSERT_TRUE(chain.init(new one_block(5000, 300), cryptonote::FAKECHAIN, true, &options, 0, nullptr));

  chain.lock();
  auto sums = std::async(std::launch::async, [&core] { return core.get_coinbase_tx_sum(0, 1); });
  const bool done = sums.wait_for(std::chrono::seconds(20)) == std::future_status::ready;
  chain.unlock();
  EXPECT_TRUE(done);
  const auto result = sums.get();
  EXPECT_EQ(5000, result.first);
  EXPECT_EQ(300, result.second);
}

// The rest is about other programs that read the database, such as the block explorer.
//
// LMDB maps the database file into memory. When ombred makes it larger than the map of a reading program, the reader's
// next transaction fails with MDB_MAP_RESIZED, and the program has to map the file again. For that, no transaction may
// be active, so it waits for them to end. Upstream's code waited for its own transaction as well, which is a wait
// without an end: the explorer stood still until somebody started it again. Monero's fix e89fc8cdf repaired this for a
// program with one reading thread. With two, both can find the change at the same time: one holds the gate for new
// transactions and waits for the other one, which waits for the gate. So a thread now gives up its own place before it
// asks for the gate.
//
// The test needs two processes, because LMDB does not allow a process to open the same database twice. This program
// starts itself again as the reader, with READER in its environment.

#ifdef __linux__

#include <atomic>
#include <cstdlib>
#include <memory>
#include <string>
#include <thread>
#include <vector>

#include <fcntl.h>
#include <lmdb.h>
#include <signal.h>
#include <sys/wait.h>
#include <unistd.h>

#include <boost/filesystem.hpp>

#include "blockchain_db/blockchain_db.h"
#include "blockchain_db/lmdb/db_lmdb.h"

namespace
{
constexpr char READER[] = "OMBRE_DATABASE_GROWTH_READER";    // the database folder
constexpr int ANSWERS = 3;                                   // the reader writes to this descriptor
constexpr size_t THREADS = 8, ROUNDS = 12, STEP = 16u << 20;
typedef std::vector<uint64_t> counts;

// Reads with a few threads at once, and tells ten times a second how often each of them has read.
[[noreturn]] void read_until_killed(const char *folder)
{
  cryptonote::BlockchainLMDB db;
  db.open(folder, DBF_RDONLY);
  static std::atomic<uint64_t> reads[THREADS]{};
  std::vector<std::thread> threads;
  for (size_t i = 0; i < THREADS; ++i)
    threads.emplace_back([&db, i] { for (;;) { db.height(); ++reads[i]; } });
  for (;;)
  {
    counts now;
    for (const auto &count : reads)
      now.push_back(count);
    if (write(ANSWERS, now.data(), now.size() * sizeof(now[0])) < 0)
      _exit(1);
    std::this_thread::sleep_for(std::chrono::milliseconds(100));
  }
}

struct reader
{
  pid_t pid = -1;
  int answers = -1;

  explicit reader(const std::string &folder)
  {
    int ends[2];
    if (pipe(ends) != 0)
      return;
    answers = ends[0];
    const std::string variable = std::string(READER) + "=" + folder;
    char *const args[] = {const_cast<char *>("unit_tests"), const_cast<char *>("--gtest_filter=database_growth.readers_go_on"), nullptr};
    char *const environment[] = {const_cast<char *>(variable.c_str()), nullptr};
    pid = fork();
    if (pid == 0)
    {
      dup2(ends[1], ANSWERS);
      dup2(open("/dev/null", O_WRONLY), STDOUT_FILENO);      // gtest's lines of the second process
      execve("/proc/self/exe", args, environment);
      _exit(1);
    }
    close(ends[1]);
  }
  ~reader()
  {
    if (pid > 0)
    {
      kill(pid, SIGKILL);
      waitpid(pid, nullptr, 0);
    }
    close(answers);
  }
  bool next(counts &now) const
  {
    now.resize(THREADS);
    return read(answers, now.data(), THREADS * sizeof(now[0])) == ssize_t(THREADS * sizeof(now[0]));
  }
  // true as soon as every thread has read twice more than now
  bool goes_on(unsigned seconds) const
  {
    counts before, now;
    for (int i = 0; i < 3; ++i)          // the pipe may still hold older counts
      if (!next(before))
        return false;
    for (unsigned i = 0; i < seconds * 10; ++i)
    {
      if (!next(now))
        return false;
      size_t moving = 0;
      for (size_t t = 0; t < THREADS; ++t)
        moving += now[t] >= before[t] + 2;
      if (moving == THREADS)
        return true;
    }
    return false;
  }
};
}

TEST(database_growth, readers_go_on)
{
  if (const char *folder = std::getenv(READER))
    read_until_killed(folder);

  const boost::filesystem::path folder = boost::filesystem::temp_directory_path() / boost::filesystem::unique_path("ombre-growth-%%%%%%%%");
  const std::shared_ptr<void> cleanup(nullptr, [&folder](void *) { boost::system::error_code ec; boost::filesystem::remove_all(folder, ec); });
  {
    cryptonote::BlockchainLMDB db;
    db.open(folder.string(), DBF_FAST);
    db.close();
  }

  const reader explorer(folder.string());
  ASSERT_TRUE(explorer.goes_on(30)) << "the reader has not started";

  // As ombred does it: a larger map, and then so much data that it no longer fits into the reader's map. The data are
  // pages that nobody writes to, so the file takes no room on the disk.
  MDB_env *env;
  ASSERT_EQ(0, mdb_env_create(&env));
  const std::shared_ptr<MDB_env> closing(env, mdb_env_close);
  ASSERT_EQ(0, mdb_env_set_maxdbs(env, 32));
  ASSERT_EQ(0, mdb_env_open(env, folder.string().c_str(), MDB_WRITEMAP | MDB_NOSYNC, 0644));
  MDB_envinfo info;
  MDB_stat stat;
  ASSERT_EQ(0, mdb_env_info(env, &info));
  ASSERT_EQ(0, mdb_env_stat(env, &stat));
  size_t readers_map = std::max<size_t>(info.me_mapsize, 1ull << 30);        // BlockchainLMDB maps at least 1 GiB
  for (uint64_t round = 1; round <= ROUNDS; ++round)
  {
    ASSERT_EQ(0, mdb_env_set_mapsize(env, readers_map + STEP));
    ASSERT_EQ(0, mdb_env_info(env, &info));
    MDB_txn *txn;
    MDB_dbi dbi;
    ASSERT_EQ(0, mdb_txn_begin(env, nullptr, 0, &txn));
    ASSERT_EQ(0, mdb_dbi_open(txn, "growth", MDB_CREATE | MDB_INTEGERKEY, &dbi));
    MDB_val key{sizeof(round), &round}, pages{readers_map + STEP / 2 - (info.me_last_pgno + 1) * stat.ms_psize, nullptr};
    ASSERT_EQ(0, mdb_put(txn, dbi, &key, &pages, MDB_RESERVE));
    ASSERT_EQ(0, mdb_txn_commit(txn));
    readers_map += STEP;
    ASSERT_TRUE(explorer.goes_on(20)) << "the reader stands still since the database has grown for the " << round << ". time";
  }
}

#endif
