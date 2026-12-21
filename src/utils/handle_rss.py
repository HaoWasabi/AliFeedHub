import hashlib
import logging
import re
from urllib.parse import urljoin
import feedparser
import cloudscraper
import requests
from bs4 import BeautifulSoup
from typing import List, Optional, Tuple
from dto.feed_dto import FeedDTO
from dto.entry_dto import EntryDTO
from utils.safe_http import ResponseTooLargeError, UnsafeURLError, guard_session, safe_get
from utils.text_processor import TextProcessor
from utils.url_safety import safe_http_url
import google.generativeai as genai
import os

logger = logging.getLogger(__name__)
base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
prompt = os.path.join(base_dir, "prompt.txt")
if not os.path.exists(prompt):
    raise FileNotFoundError(f"Prompt file not found at {prompt}")

# Upper bound on entries parsed per poll, so a huge or long-unavailable feed
# cannot make one cycle read and send thousands of items.
FEED_MAX_ENTRIES = max(1, int(os.getenv("FEED_MAX_ENTRIES", "50")))


class FeedFetchError(Exception):
    """Raised when a feed cannot be fetched or parsed as RSS/Atom."""


class TransientFeedFetchError(FeedFetchError):
    """Raised when a temporary network or server error prevents a feed fetch."""


class UnsafeFeedURLError(FeedFetchError):
    """Raised when a URL (or a redirect) targets a private/internal address."""


def _fetch(url: str, session: Optional[requests.Session] = None) -> requests.Response:
    """Fetch a user-supplied URL through the SSRF guard, mapping errors to feed errors."""
    try:
        return safe_get(url, session=session)
    except UnsafeURLError as exc:
        raise UnsafeFeedURLError(f"Blocked unsafe URL: {exc}") from exc
    except ResponseTooLargeError as exc:
        raise FeedFetchError(str(exc)) from exc
    except requests.RequestException as exc:
        raise TransientFeedFetchError(f"Unable to fetch feed: {exc}") from exc


def _parse_feed(rss_link: str):
    response = _fetch(rss_link)
    try:
        response.raise_for_status()
    except requests.HTTPError as exc:
        status_code = exc.response.status_code if exc.response is not None else None
        error_type = (
            TransientFeedFetchError
            if status_code in (408, 429) or (status_code is not None and status_code >= 500)
            else FeedFetchError
        )
        raise error_type(f"Unable to fetch feed: {exc}") from exc
    except requests.RequestException as exc:
        raise TransientFeedFetchError(f"Unable to fetch feed: {exc}") from exc

    feed = feedparser.parse(response.content)
    if feed.bozo and not feed.feed and not feed.entries:
        raise FeedFetchError("The response is not a valid RSS/Atom feed")
    return feed


def _looks_like_cloudflare_challenge(response: requests.Response) -> bool:
    return (
        response.status_code in (403, 429, 503)
        and "cloudflare" in response.headers.get("Server", "").lower()
    )


class GetRSS:
    def __init__(self, url: str):
        self.__rss_link = self.__fetch_rss_link(url)

    def __fetch_rss_link(self, url: str) -> Optional[str]:
        response = _fetch(url)
        if _looks_like_cloudflare_challenge(response):
            # cloudscraper keeps its own TLS adapter; guard_session swaps in the
            # peer-checking connection pools so it is held to the same rules.
            response = _fetch(url, session=guard_session(cloudscraper.create_scraper()))
        soup = BeautifulSoup(response.text, 'html.parser')
        rss_link = (
            soup.find('link', attrs={'type': 'application/rss+xml'})
            or soup.find('link', attrs={'type': 'application/atom+xml'})
        )
        href = rss_link.get('href') if rss_link else None  # type: ignore[union-attr]
        if not href:
            return None
        # Relative hrefs ("/feed.xml") are resolved against the final page URL.
        return urljoin(response.url or url, str(href).strip())

    def get_rss_link(self) -> Optional[str]:
        return self.__rss_link

def handle_url(url: str) -> str:
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        url = f"https://{url}"
    url = url.replace(":///", "://").replace("///", "//")
    return url

def discover_rss_link(url: str) -> Optional[str]:
    """Find the RSS/Atom link advertised by a web page.

    Raises FeedFetchError (UnsafeFeedURLError for blocked addresses).
    """
    return GetRSS(handle_url(url)).get_rss_link()


def get_rss_link(url: str) -> Optional[str]:
    """Like discover_rss_link, but returns None instead of raising (bot commands)."""
    try:
        return discover_rss_link(url)
    except FeedFetchError as exc:
        logger.warning("Could not discover RSS link for %s: %s", url, exc)
        return None

def _first(*vals):
    for v in vals:
        if v:
            return v
    return ""


def _feed_dto_from_parsed(feed, rss_link: str) -> FeedDTO:
    logo_url = ""
    img_obj = feed.feed.get("image")
    if isinstance(img_obj, dict):
        logo_url = img_obj.get("href") or img_obj.get("url") or ""
    logo_url = logo_url or feed.feed.get("logo", "")

    # Links and images come from untrusted feed XML: keep only http(s) URLs so a
    # value like "javascript:..." is never stored or rendered as a link.
    return FeedDTO(
        link_feed=safe_http_url(feed.feed.get("link", "")) or safe_http_url(rss_link),
        link_atom_feed=feed.feed.get("id", rss_link),
        title_feed=feed.feed.get("title", "") or "",
        description_feed=feed.feed.get("subtitle", "") or feed.feed.get("description", ""),
        logo_feed=safe_http_url(logo_url),
        pubDate_feed=_first(
            feed.feed.get("published"),
            feed.feed.get("updated"),
            feed.feed.get("pubDate"),
            feed.feed.get("lastBuildDate"),
        ),
    )


def _entry_dto_from_parsed(entry, feed_dto: FeedDTO) -> EntryDTO:
    media_content = ""
    if getattr(entry, "media_thumbnail", None):
        media_content = entry.media_thumbnail[0].get("url", "")
    elif getattr(entry, "media_content", None):
        media_content = entry.media_content[0].get("url", "")

    if isinstance(entry.get("content"), list) and entry["content"]:
        content = entry["content"][0].get("value", "")
    else:
        content = entry.get("summary", entry.get("description", "")) or ""

    if "github.com" in feed_dto.get_link_atom_feed():
        content = re.sub(r"\s+", " ", content.replace("\n", " ")).strip()

    pubdate = _first(
        entry.get("published"),
        entry.get("updated"),
        entry.get("pubDate"),
    )
    link = entry.get("link", "") or ""
    identity = _first(entry.get("id"), entry.get("guid"), link)
    if not identity:
        identity = f"{pubdate}|{(entry.get('title') or '').strip()}"
    if not identity.strip("|"):
        identity = hashlib.sha256(content.encode("utf-8")).hexdigest()

    # identity keeps the raw value so existing entry keys stay stable;
    # the stored/displayed link and image must be http(s).
    return EntryDTO(
        link_entry=safe_http_url(link),
        link_feed=feed_dto.get_link_feed(),
        link_atom_feed=feed_dto.get_link_atom_feed(),
        title_entry=(entry.get("title") or "").strip(),
        description_entry=str(TextProcessor.parse_html(content)),
        image_entry=safe_http_url(media_content),
        pubdate_entry=pubdate,
        entry_key=f"{feed_dto.get_link_atom_feed()}::{identity}",
    )


def read_rss_link(url: Optional[str] = None, rss_link: Optional[str] = None) -> Optional[Tuple[FeedDTO, Optional[EntryDTO]]]:
    if url:
        rss_link = get_rss_link(url)
    if not rss_link:
        raise ValueError("Cần cung cấp 'url' hoặc 'rss_link'")

    feed = _parse_feed(rss_link)
    feed_dto = _feed_dto_from_parsed(feed, rss_link)
    entry_dto = _entry_dto_from_parsed(feed.entries[0], feed_dto) if feed.entries else None
    return feed_dto, entry_dto


def read_rss_entries(
    rss_link: str, limit: Optional[int] = 5
) -> Tuple[FeedDTO, List[EntryDTO]]:
    """
    Trả về các entry mới nhất theo thứ tự feed.entries.
    limit=None lấy tối đa FEED_MAX_ENTRIES entry (không bao giờ đọc vô hạn).
    """
    if not rss_link:
        raise ValueError("Thiếu rss_link")

    feed = _parse_feed(rss_link)

    feed_dto = _feed_dto_from_parsed(feed, rss_link)
    cap = FEED_MAX_ENTRIES if limit is None else min(limit, FEED_MAX_ENTRIES)
    if len(feed.entries) > cap:
        logger.info("Feed %s has %s entries; reading the newest %s", rss_link, len(feed.entries), cap)
    parsed_entries = feed.entries[:cap]
    entries = [_entry_dto_from_parsed(entry, feed_dto) for entry in parsed_entries]

    return feed_dto, entries


def analyze_rss_link(rss_link: str, num_entries: int = 5, prompt_file: str = "prompt.txt") -> str:
    """
    Phân tích trực tiếp dữ liệu từ RSS link bằng Gemini.
    Dùng read_rss_entries để lấy dữ liệu rồi build prompt.
    """
    if not rss_link:
        return "Thiếu rss_link để phân tích."

    _, entries = read_rss_entries(rss_link, limit=num_entries)
    if not entries:
        return "Không có dữ liệu để phân tích."

    # load prompt gốc
    if not os.path.isabs(prompt_file):
        prompt_file = os.path.join(base_dir, prompt_file)
    if not os.path.exists(prompt_file):
        return f"Prompt file '{prompt_file}' not found."
    with open(prompt_file, "r", encoding="utf-8") as f:
        base_prompt = f.read()

    # ghép dữ liệu từ các EntryDTO
    data_text = "\n\n".join(
        f"[{e.get_pubdate_entry()}] {e.get_title_entry()}\n{e.get_description_entry()}"
        for e in entries
    )

    full_prompt = f"{base_prompt}\n\nDữ liệu {len(entries)} bản ghi mới nhất:\n{data_text}"

    # gọi Gemini
    genai.configure(api_key=os.getenv("GEMINI_API_KEY"))
    model = genai.GenerativeModel("gemini-2.5-flash")
    response = model.generate_content(full_prompt)

    if hasattr(response, "text") and response.text:
        return response.text
    elif hasattr(response, "candidates") and response.candidates:
        parts = response.candidates[0].content.parts
        if parts:
            return parts[0].text
    return "Không nhận được phản hồi từ Gemini."