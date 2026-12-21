"""SSRF protection for outbound requests to user-supplied URLs."""
import socket
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from utils import safe_http  # noqa: E402
from utils.safe_http import (  # noqa: E402
    ResponseTooLargeError,
    UnsafeURLError,
    guard_session,
    is_public_address,
    safe_get,
    validate_public_url,
)

PUBLIC_IP = "93.184.216.34"


def fake_dns(mapping):
    """Patch DNS so host names resolve to the given addresses."""
    def getaddrinfo(host, port, *args, **kwargs):
        if host not in mapping:
            raise socket.gaierror("unknown host")
        family = socket.AF_INET6 if ":" in mapping[host] else socket.AF_INET
        return [(family, socket.SOCK_STREAM, 6, "", (mapping[host], port))]
    return patch("utils.safe_http.socket.getaddrinfo", side_effect=getaddrinfo)


def response(status=200, headers=None, body=b"", url="https://feed.example/"):
    resp = requests.Response()
    resp.status_code = status
    resp.headers.update(headers or {})
    resp.url = url
    resp.raw = Mock()
    resp.iter_content = lambda chunk_size=1: iter([body[i:i + 4] for i in range(0, len(body), 4)])
    return resp


class AddressClassificationTests(unittest.TestCase):
    def test_blocks_private_and_special_addresses(self):
        for address in (
            "127.0.0.1", "10.1.2.3", "172.16.0.1", "192.168.1.1", "169.254.169.254",
            "100.64.0.1", "0.0.0.0", "224.0.0.1", "255.255.255.255",
            "::1", "fe80::1", "fc00::1", "::ffff:127.0.0.1", "::ffff:10.0.0.1",
            "2002:7f00:1::",  # 6to4 wrapping 127.0.0.1
            "not-an-ip",
        ):
            self.assertFalse(is_public_address(address), address)

    def test_allows_public_addresses(self):
        for address in (PUBLIC_IP, "8.8.8.8", "2606:4700:4700::1111"):
            self.assertTrue(is_public_address(address), address)


class UrlValidationTests(unittest.TestCase):
    def test_rejects_bad_schemes_credentials_and_local_names(self):
        for url in (
            "ftp://feed.example/", "file:///etc/passwd", "gopher://x/",
            "https://user:pass@feed.example/", "http://localhost/", "http://router.local/",
            "http://db.internal/", "http:///nohost",
        ):
            with self.assertRaises(UnsafeURLError, msg=url):
                validate_public_url(url)

    def test_rejects_host_that_resolves_to_private_ip(self):
        with fake_dns({"evil.example": "10.0.0.5"}):
            with self.assertRaises(UnsafeURLError):
                validate_public_url("https://evil.example/feed.xml")

    def test_rejects_literal_metadata_ip(self):
        with fake_dns({"169.254.169.254": "169.254.169.254"}):
            with self.assertRaises(UnsafeURLError):
                validate_public_url("http://169.254.169.254/latest/meta-data/")

    def test_accepts_public_host(self):
        with fake_dns({"feed.example": PUBLIC_IP}):
            self.assertEqual(validate_public_url("https://feed.example/rss"), "https://feed.example/rss")


class SafeGetTests(unittest.TestCase):
    def test_blocks_redirect_to_internal_address(self):
        session = requests.Session()
        session.get = Mock(side_effect=[
            response(302, {"Location": "http://internal.example/admin"}),
            AssertionError("must not request the internal address"),
        ])
        with fake_dns({"feed.example": PUBLIC_IP, "internal.example": "127.0.0.1"}):
            with self.assertRaises(UnsafeURLError):
                safe_get("https://feed.example/feed.xml", session=session)
        self.assertEqual(session.get.call_count, 1)
        self.assertFalse(session.get.call_args.kwargs["allow_redirects"])

    def test_follows_safe_redirects_relative_location(self):
        session = requests.Session()
        session.get = Mock(side_effect=[
            response(301, {"Location": "/new.xml"}),
            response(200, body=b"<rss/>", url="https://feed.example/new.xml"),
        ])
        with fake_dns({"feed.example": PUBLIC_IP}):
            result = safe_get("https://feed.example/old.xml", session=session)
        self.assertEqual(result.content, b"<rss/>")
        self.assertEqual(session.get.call_args.args[0], "https://feed.example/new.xml")

    def test_limits_redirect_chain(self):
        session = requests.Session()
        session.get = Mock(side_effect=lambda *a, **k: response(302, {"Location": "/loop"}))
        with fake_dns({"feed.example": PUBLIC_IP}):
            with self.assertRaises(UnsafeURLError):
                safe_get("https://feed.example/loop", session=session)
        self.assertEqual(session.get.call_count, safe_http.MAX_REDIRECTS + 1)

    def test_caps_response_size(self):
        session = requests.Session()
        session.get = Mock(return_value=response(200, body=b"x" * 100))
        with fake_dns({"feed.example": PUBLIC_IP}):
            with self.assertRaises(ResponseTooLargeError):
                safe_get("https://feed.example/big", session=session, max_bytes=50)

    def test_rejects_declared_oversized_body_without_reading(self):
        session = requests.Session()
        big = response(200, {"Content-Length": "999999999"})
        big.iter_content = Mock(side_effect=AssertionError("body must not be read"))
        session.get = Mock(return_value=big)
        with fake_dns({"feed.example": PUBLIC_IP}):
            with self.assertRaises(ResponseTooLargeError):
                safe_get("https://feed.example/huge", session=session)

    def test_every_request_has_a_timeout(self):
        session = requests.Session()
        session.get = Mock(return_value=response(200, body=b"ok"))
        with fake_dns({"feed.example": PUBLIC_IP}):
            safe_get("https://feed.example/", session=session)
        self.assertIsNotNone(session.get.call_args.kwargs["timeout"])


class ConnectionGuardTests(unittest.TestCase):
    """DNS rebinding: the address actually connected to is checked too."""

    def _connection(self, peer):
        class FakeBase:
            def _new_conn(self):
                sock = Mock()
                sock.getpeername.return_value = (peer, 443)
                self.sock = sock
                return sock

        class Guarded(safe_http._PeerCheckMixin, FakeBase):
            pass

        return Guarded()

    def test_blocks_connection_to_private_peer(self):
        connection = self._connection("10.0.0.7")
        with self.assertRaises(UnsafeURLError):
            connection._new_conn()
        connection.sock.close.assert_called_once()

    def test_allows_public_peer(self):
        self.assertIsNotNone(self._connection(PUBLIC_IP)._new_conn())

    def test_guard_session_installs_guarded_pools(self):
        session = guard_session(requests.Session())
        self.assertFalse(session.trust_env)
        for adapter in session.adapters.values():
            pools = adapter.poolmanager.pool_classes_by_scheme
            self.assertIs(pools["https"], safe_http._GuardedHTTPSConnectionPool)
            self.assertIs(pools["http"], safe_http._GuardedHTTPConnectionPool)

    def test_guard_session_covers_cloudscraper(self):
        import cloudscraper

        scraper = guard_session(cloudscraper.create_scraper())
        pools = scraper.adapters["https://"].poolmanager.pool_classes_by_scheme
        self.assertIs(pools["https"], safe_http._GuardedHTTPSConnectionPool)

    def test_real_socket_to_loopback_is_blocked(self):
        """End to end: a guarded pool refuses a real TCP connection to 127.0.0.1."""
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        try:
            session = guard_session(requests.Session())
            with self.assertRaises(Exception) as ctx:
                session.get(f"http://127.0.0.1:{port}/", timeout=3)
            chain, error = [], ctx.exception
            while error is not None:
                chain.append(error)
                error = error.__cause__ or error.__context__ or getattr(error, "reason", None)
                if error in chain:
                    break
            self.assertTrue(
                any(isinstance(e, UnsafeURLError) for e in chain) or "non-public" in str(ctx.exception),
                ctx.exception,
            )
        finally:
            listener.close()


class FeedFetchIntegrationTests(unittest.TestCase):
    def test_feed_fetch_maps_blocked_url_to_feed_error(self):
        from utils.handle_rss import FeedFetchError, UnsafeFeedURLError, _parse_feed

        with fake_dns({"evil.example": "192.168.0.10"}):
            with self.assertRaises(UnsafeFeedURLError) as ctx:
                _parse_feed("https://evil.example/feed.xml")
        self.assertIsInstance(ctx.exception, FeedFetchError)

    def test_get_rss_link_returns_none_for_blocked_url(self):
        from utils.handle_rss import get_rss_link

        with fake_dns({"evil.example": "127.0.0.1"}):
            self.assertIsNone(get_rss_link("https://evil.example/"))

    def test_discovery_resolves_relative_feed_link(self):
        from utils.handle_rss import discover_rss_link

        page = response(
            200,
            body=b'<html><head><link rel="alternate" type="application/rss+xml" href="/rss.xml"></head></html>',
            url="https://feed.example/blog/",
        )
        page.encoding = "utf-8"
        page._content = page._content_body = b''.join(page.iter_content())
        with patch("utils.handle_rss.safe_get", return_value=page):
            self.assertEqual(discover_rss_link("https://feed.example/blog/"), "https://feed.example/rss.xml")


if __name__ == "__main__":
    unittest.main()
