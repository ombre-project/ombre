// Ombre: a test of the library for GUI and phone wallets (src/wallet/api). Distributed under the license in the LICENSE
// file.
//
// Wallet::init has the argument use_ssl, and upstream's ignored it: every connection tried TLS first, took any
// certificate, and went on without TLS if that failed. So an app that asked for TLS could talk plain HTTP without
// knowing it, and one that did not, for a node or a relay on the same device, waited for a TLS handshake first.

#include <set>
#include <string>
#include <thread>

#include <boost/asio/ip/tcp.hpp>
#include <boost/asio/read.hpp>

#include "gtest/gtest.h"
#include "wallet/api/wallet2_api.h"

namespace
{
using tcp = boost::asio::ip::tcp;

// Keeps the first byte of every connection, and hangs up.
class listener
{
  boost::asio::io_context io;
  tcp::acceptor acceptor{io, {boost::asio::ip::address_v4::loopback(), 0}};
  tcp::socket peer{io};
  char first = 0;
  std::set<char> all;
  std::thread thread;

  void next()
  {
    acceptor.async_accept(peer, [this](const boost::system::error_code &error) {
      if (error)
        return;
      boost::asio::async_read(peer, boost::asio::buffer(&first, 1), [this](const boost::system::error_code &error, size_t) {
        if (!error)
          all.insert(first);
        peer = tcp::socket{io};
        next();
      });
    });
  }

public:
  listener() { next(); thread = std::thread{[this] { io.run(); }}; }
  ~listener() { stop(); }

  std::string address() const { return "127.0.0.1:" + std::to_string(acceptor.local_endpoint().port()); }

  std::set<char> stop()
  {
    io.stop();
    if (thread.joinable())
      thread.join();
    return all;
  }
};

// how the connections of a wallet begin
std::set<char> connect(const std::string &scheme, const bool use_ssl)
{
  listener node;
  Monero::WalletManager *const manager = Monero::WalletManagerFactory::getWalletManager();
  Monero::Wallet *const wallet = manager->createWallet("", "", "English", Monero::MAINNET);
  EXPECT_TRUE(wallet->init(scheme + node.address(), 0, "", "", use_ssl));
  EXPECT_FALSE(wallet->connectToDaemon());
  EXPECT_TRUE(manager->closeWallet(wallet, false));
  return node.stop();
}

const std::set<char> TLS_HELLO{0x16}, HTTP_POST{'P'};
}

TEST(wallet_api, uses_tls_only_when_asked)
{
  EXPECT_EQ(HTTP_POST, connect("", false));
  EXPECT_EQ(HTTP_POST, connect("http://", false));
  EXPECT_EQ(TLS_HELLO, connect("", true));
  EXPECT_EQ(TLS_HELLO, connect("https://", false));
}
