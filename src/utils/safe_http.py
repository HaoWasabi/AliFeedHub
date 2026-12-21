"""Outbound HTTP for user-supplied URLs (feeds, websites) with SSRF protection.

Two independent layers:

1. ``validate_public_url`` runs before every request and every redirect hop:
   only http/https, no credentials in the URL, and every address the host
   name resolves to must be a public (globally routable) IP.
2. Guarded urllib3 connections check the *actual* peer address right after
   the TCP connect. This closes the DNS-rebinding gap between step 1 and the
   real connection, and also covers requests made internally by libraries
   such as cloudscraper.

Responses are streamed with a size cap and an overall deadline so a slow or
huge response cannot exhaust memory or block a worker indefinitely.
"""
import ipaddress
import socket
import time
from typing import Iterable, Optional
from urllib.parse import urljoin, urlparse

import requests
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool

ALLOWED_SCHEMES = ("http", "https")
MAX_REDIRECTS = 5
DEFAULT_TIMEOUT = (5, 15)  # (connect, read) seconds per network operation
MAX_TOTAL_SECONDS = 30
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
USER_AGENT = "AliFeedHub/1.0 (+RSS reader)"
_BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa")


class UnsafeURLError(ValueError):
    """The URL or one of its redirects points somewhere we must not connect to."""


class ResponseTooLargeError(ValueError):
    """The response body exceeded the configured size limit."""


def is_public_address(address: str) -> bool:
    """True only for globally routable unicast addresses."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if ip.version == 6:
        # IPv6 forms that embed an IPv4 address must be judged by that address.
        embedded = ip.ipv4_mapped or ip.sixtofour or (ip.teredo[1] if ip.teredo else None)
        if embedded is not None and not is_public_address(str(embedded)):
            return False
    return bool(
        ip.is_global
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_unspecified
        and not ip.is_loopback
        and not ip.is_link_local
    )


def _resolve(host: str, port: int) -> Iterable[str]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as exc:
        raise requests.ConnectionError(f"Cannot resolve host {host!r}: {exc}") from exc
    return {info[4][0] for info in infos}


def validate_public_url(url: str) -> str:
    """Raise UnsafeURLError unless ``url`` is http(s) and resolves only to public IPs."""
    if not isinstance(url, str) or len(url) > 2048:
        raise UnsafeURLError("Invalid URL")
    parsed = urlparse(url.strip())
    if parsed.scheme not in ALLOWED_SCHEMES:
        raise UnsafeURLError("Only http and https URLs are allowed")
    if parsed.username or parsed.password:
        raise UnsafeURLError("URLs with credentials are not allowed")
    host = (parsed.hostname or "").rstrip(".").lower()
    if not host:
        raise UnsafeURLError("URL has no host name")
    if host == "localhost" or host.endswith(_BLOCKED_HOST_SUFFIXES):
        raise UnsafeURLError("Local host names are not allowed")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise UnsafeURLError("Invalid port") from exc

    addresses = _resolve(host, port)
    blocked = sorted(a for a in addresses if not is_public_address(a))
    if blocked:
        raise UnsafeURLError(f"Host {host!r} resolves to a non-public address")
    return url.strip()


# ---------------------------------------------------------------- connection guard
class _PeerCheckMixin:
    def _new_conn(self):  # type: ignore[override]
        sock = super()._new_conn()  # type: ignore[misc]
        try:
            peer = sock.getpeername()[0]
        except OSError:
            sock.close()
            raise
        if not is_public_address(peer):
            sock.close()
            raise UnsafeURLError("Connection to a non-public address was blocked")
        return sock


class _GuardedHTTPConnection(_PeerCheckMixin, HTTPConnection):
    pass


class _GuardedHTTPSConnection(_PeerCheckMixin, HTTPSConnection):
    pass


class _GuardedHTTPConnectionPool(HTTPConnectionPool):
    ConnectionCls = _GuardedHTTPConnection


class _GuardedHTTPSConnectionPool(HTTPSConnectionPool):
    ConnectionCls = _GuardedHTTPSConnection


_GUARDED_POOLS = {"http": _GuardedHTTPConnectionPool, "https": _GuardedHTTPSConnectionPool}


def guard_session(session: requests.Session) -> requests.Session:
    """Make every connection opened by ``session`` verify its peer address.

    Works for plain sessions and for subclasses (e.g. cloudscraper) that mount
    their own adapters, because it swaps the pool classes inside the existing
    adapters instead of replacing them.
    """
    session.trust_env = False  # never route through env proxies (peer would be the proxy)
    session.max_redirects = MAX_REDIRECTS
    for adapter in session.adapters.values():
        manager = getattr(adapter, "poolmanager", None)
        if manager is None:
            continue
        manager.clear()
        manager.pool_classes_by_scheme = dict(_GUARDED_POOLS)
    return session


def new_session() -> requests.Session:
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    return guard_session(session)


def _read_body(response: requests.Response, max_bytes: int, deadline: float) -> None:
    declared = response.headers.get("Content-Length")
    if declared and declared.isdigit() and int(declared) > max_bytes:
        response.close()
        raise ResponseTooLargeError(f"Response is larger than {max_bytes} bytes")
    chunks, total = [], 0
    for chunk in response.iter_content(chunk_size=64 * 1024):
        total += len(chunk)
        if total > max_bytes:
            response.close()
            raise ResponseTooLargeError(f"Response is larger than {max_bytes} bytes")
        if time.monotonic() > deadline:
            response.close()
            raise requests.Timeout(f"Download took longer than {MAX_TOTAL_SECONDS} seconds")
        chunks.append(chunk)
    response._content = b"".join(chunks)  # noqa: SLF001 - make .content/.text usable
    response._content_consumed = True  # noqa: SLF001


def safe_get(
    url: str,
    session: Optional[requests.Session] = None,
    timeout=DEFAULT_TIMEOUT,
    max_bytes: int = MAX_RESPONSE_BYTES,
    max_seconds: float = MAX_TOTAL_SECONDS,
) -> requests.Response:
    """GET a user-supplied URL, validating every redirect hop and capping the body.

    Raises UnsafeURLError, ResponseTooLargeError or a requests exception.
    The returned response is fully read; call ``raise_for_status`` as usual.
    """
    session = guard_session(session) if session is not None else new_session()
    deadline = time.monotonic() + max_seconds
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        validate_public_url(current)
        response = session.get(current, timeout=timeout, allow_redirects=False, stream=True)
        if response.is_redirect:
            location = response.headers.get("Location", "")
            response.close()
            current = urljoin(current, location)
            if time.monotonic() > deadline:
                raise requests.Timeout("Redirect chain took too long")
            continue
        _read_body(response, max_bytes, deadline)
        return response
    raise UnsafeURLError(f"More than {MAX_REDIRECTS} redirects")
