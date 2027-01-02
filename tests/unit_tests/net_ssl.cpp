// Ombre: tests of the certificates that TLS clients and servers have. Distributed under the license in the LICENSE file.
//
// Without a certificate of its own, upstream's client made one before it connected, and showed it to every server that
// asked. No server can know such a certificate, and its 4096-bit RSA key took a second or more on a computer, and much
// longer on a phone. Now the client has a certificate only if somebody gives it one.

#include <string>
#include <thread>

#include <boost/asio/ip/tcp.hpp>
#include <boost/asio/ssl.hpp>

#include "gtest/gtest.h"
#include "net/net_helper.h"
#include "net/net_ssl.h"
#include "unit_tests_utils.h"

namespace
{
using tcp = boost::asio::ip::tcp;
namespace ssl = boost::asio::ssl;

epee::net_utils::ssl_options_t any_certificate()
{
  epee::net_utils::ssl_options_t options{epee::net_utils::ssl_support_t::e_ssl_support_enabled};
  options.verification = epee::net_utils::ssl_verification_t::none;
  return options;
}

epee::net_utils::ssl_options_t with_a_certificate()
{
  epee::net_utils::ssl_options_t options = any_certificate();
  options.auth = epee::net_utils::ssl_authentication_t{
    (unit_test::data_dir / "ssl" / "test.key").string(),
    (unit_test::data_dir / "ssl" / "test.crt").string()
  };
  return options;
}

// Connects epee's client to a server that asks for a certificate, but does not insist on it.
void connect(epee::net_utils::ssl_options_t options, bool &has_shown_one)
{
  ssl::context context = with_a_certificate().create_context();
  boost::asio::io_context io;
  tcp::acceptor acceptor{io, {boost::asio::ip::address_v4::loopback(), 0}};
  epee::net_utils::blocked_mode_client client;
  client.set_ssl(std::move(options));
  ssl::stream<tcp::socket> server{io, context}; // gone before the client, which else waits for its goodbye
  server.set_verify_mode(ssl::verify_peer);
  server.set_verify_callback([](bool, ssl::verify_context &) { return true; });
  boost::system::error_code error;
  std::thread thread{[&] {
    acceptor.accept(server.next_layer(), error);
    if (!error)
      server.handshake(ssl::stream_base::server, error);
  }};

  EXPECT_TRUE(client.connect("127.0.0.1", std::to_string(acceptor.local_endpoint().port()), std::chrono::seconds{30}));
  thread.join();
  ASSERT_FALSE(error) << error.message();
  X509 *const certificate = SSL_get_peer_certificate(server.native_handle());
  has_shown_one = certificate != nullptr;
  X509_free(certificate);
}
}

TEST(net_ssl, only_servers_make_a_certificate)
{
  ssl::context server = any_certificate().create_context();
  ssl::context client = any_certificate().create_context(ssl::stream_base::client);
  EXPECT_NE(nullptr, SSL_CTX_get0_certificate(server.native_handle()));
  EXPECT_EQ(nullptr, SSL_CTX_get0_certificate(client.native_handle()));
}

TEST(net_ssl, client_shows_only_a_certificate_that_it_was_given)
{
  bool has_shown_one = true;
  connect(any_certificate(), has_shown_one);
  EXPECT_FALSE(has_shown_one);
  connect(with_a_certificate(), has_shown_one);
  EXPECT_TRUE(has_shown_one);
}
