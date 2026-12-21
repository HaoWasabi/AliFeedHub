"""Syntactic URL checks for links taken from feeds or user input.

``safe_http_url`` decides whether a value may be used as a clickable link or
an image source: only absolute http/https URLs with a host are accepted.
Anything else (``javascript:``, ``data:``, ``vbscript:``, relative paths,
URLs with embedded credentials or control characters) becomes "".

This is a pure string check with no DNS lookups, so it is cheap enough to run
at render time. Network-level SSRF protection lives in utils.safe_http.
"""
from urllib.parse import urlsplit

MAX_URL_LENGTH = 2048
ALLOWED_SCHEMES = frozenset({"http", "https"})


def safe_http_url(value) -> str:
    """Return the stripped URL if it is a plain absolute http(s) URL, else ""."""
    if not isinstance(value, str):
        return ""
    url = value.strip()
    if not url or len(url) > MAX_URL_LENGTH:
        return ""
    # Browsers ignore embedded tabs/newlines/control chars ("java\tscript:"),
    # so any such character makes the value untrustworthy.
    if any(ord(ch) < 33 or ord(ch) == 127 for ch in url):
        return ""
    try:
        parts = urlsplit(url)
        _ = parts.port  # raises ValueError for a malformed port
    except ValueError:
        return ""
    if parts.scheme.lower() not in ALLOWED_SCHEMES:
        return ""
    if not parts.hostname or parts.username or parts.password:
        return ""
    return url


def is_safe_http_url(value) -> bool:
    return bool(safe_http_url(value))
