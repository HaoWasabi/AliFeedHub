"""Browser end-to-end tests for the main dashboard flows (Playwright).

Skipped unless E2E=1, because they need a browser:

    pip install -r requirements-dev.txt
    python -m playwright install chromium        # or set E2E_BROWSER_CHANNEL=chrome
    E2E=1 python -m unittest tests.test_e2e_browser -v

Two local HTTP servers are started:
- the real Flask dashboard (sessions, CSRF, permission checks, templates,
  JavaScript, SQLite: the production code path);
- a fake Discord that implements the OAuth consent redirect, the token
  endpoint and the user/guild/channel APIs the dashboard calls.
The browser follows real redirects between them. Only the Discord base URLs in
web.app are pointed at the fake, and feed downloads return a canned RSS file
(the SSRF guard would rightly refuse a feed on 127.0.0.1).
"""
import os
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import urlencode

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

try:
    from tests._support import isolate_database
except ImportError:  # run directly: python tests/<file>.py
    from _support import isolate_database

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:  # pragma: no cover - optional dev dependency
    sync_playwright = None

E2E_ENABLED = os.getenv("E2E") == "1" and sync_playwright is not None
PORT = int(os.getenv("E2E_PORT", "5123"))
BASE = f"http://127.0.0.1:{PORT}"
DISCORD_BASE = f"http://127.0.0.1:{PORT + 1}"
ARTIFACTS = PROJECT_ROOT / ".ui_audit" / "e2e"

CLIENT_ID = "123456"
BOT_TOKEN = "bot-token"
MANAGED_GUILD = {"id": "111", "name": "Manager Guild", "icon": None, "owner": False, "permissions": str(0x20)}
MEMBER_GUILD = {"id": "222", "name": "Member Guild", "icon": None, "owner": False, "permissions": str(0x400 | 0x800)}
CHANNELS = {"111": [{"id": "9001", "name": "news", "type": 0}, {"id": "9002", "name": "general", "type": 0}]}
FEED_URL = "https://news.example/rss.xml"
RSS = (
    b"<?xml version='1.0'?><rss version='2.0'><channel><title>Example News</title>"
    b"<link>https://news.example/</link><description>Daily news</description>"
    b"<item><guid>a1</guid><title>First story</title><link>https://news.example/a1</link>"
    b"<description>Body of the first story.</description></item>"
    b"</channel></rss>"
)


def setUpModule():
    if E2E_ENABLED:
        isolate_database()


class FakeDiscord:
    """Minimal Discord: OAuth consent + token exchange + REST endpoints used by web.app."""

    def __init__(self):
        from flask import Flask, abort, jsonify, redirect, request

        self.user_id = "700"
        self.problems = []
        app = Flask("fake-discord")

        @app.get("/oauth2/authorize")
        def authorize():
            args = request.args
            expected = {
                "client_id": CLIENT_ID,
                "response_type": "code",
                "redirect_uri": f"{BASE}/auth/discord/callback",
                "scope": "identify guilds",
            }
            for key, value in expected.items():
                if args.get(key) != value:
                    self.problems.append(f"authorize {key}={args.get(key)!r}")
            if not args.get("state"):
                self.problems.append("authorize without state")
            query = urlencode({"code": f"code-{self.user_id}", "state": args.get("state", "")})
            return redirect(f"{args.get('redirect_uri')}?{query}")

        @app.post("/api/v10/oauth2/token")
        def token():
            form = request.form
            if form.get("client_id") != CLIENT_ID or not form.get("client_secret"):
                abort(401)
            code = form.get("code", "")
            if form.get("grant_type") != "authorization_code" or not code.startswith("code-"):
                abort(400)
            return jsonify(access_token=f"tok-{code[5:]}", refresh_token="r", expires_in=3600)

        def bearer_user():
            header = request.headers.get("Authorization", "")
            if not header.startswith("Bearer tok-"):
                abort(401)
            return header[len("Bearer tok-"):]

        @app.get("/api/v10/users/@me")
        def me():
            uid = bearer_user()
            return jsonify(id=uid, username=f"user{uid}", global_name=f"Tester {uid}", avatar=None)

        @app.get("/api/v10/users/@me/guilds")
        def my_guilds():
            bearer_user()
            return jsonify([MANAGED_GUILD, MEMBER_GUILD])

        def require_bot():
            if request.headers.get("Authorization") != f"Bot {BOT_TOKEN}":
                abort(401)

        @app.get("/api/v10/guilds/<guild_id>")
        def guild(guild_id):
            require_bot()
            if guild_id not in CHANNELS:
                abort(404)
            return jsonify(id=guild_id)

        @app.get("/api/v10/guilds/<guild_id>/channels")
        def channels(guild_id):
            require_bot()
            if guild_id not in CHANNELS:
                abort(403)
            return jsonify(CHANNELS[guild_id])

        self.app = app


@unittest.skipUnless(E2E_ENABLED, "browser tests run only with E2E=1 and Playwright installed")
class BrowserFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from werkzeug.serving import make_server

        cls.env = patch.dict(os.environ, {
            "FLASK_SECRET_KEY": "e2e-secret",
            "DISCORD_CLIENT_ID": CLIENT_ID,
            "DISCORD_BOT_CLIENT_ID": CLIENT_ID,
            "DISCORD_CLIENT_SECRET": "secret",
            "DISCORD_TOKEN": BOT_TOKEN,
            "DISCORD_REDIRECT_URI": f"{BASE}/auth/discord/callback",
        })
        cls.env.start()
        from bll.admin_bll import AdminBLL
        from web.app import app

        AdminBLL().create_admin("e2e-admin", "e2e-admin-pass")
        app.config.update(TESTING=False, SESSION_COOKIE_SECURE=False)
        cls.discord = FakeDiscord()
        cls.patches = [
            patch("web.app.DISCORD_OAUTH", f"{DISCORD_BASE}/oauth2"),
            patch("web.app.DISCORD_API", f"{DISCORD_BASE}/api/v10"),
            patch("web.app.DISCORD_TOKEN_ENDPOINT", f"{DISCORD_BASE}/api/v10/oauth2/token"),
            patch("utils.handle_rss.safe_get", side_effect=cls._fake_feed_download),
        ]
        for item in cls.patches:
            item.start()
        cls.servers = [
            make_server("127.0.0.1", PORT, app, threaded=True),
            make_server("127.0.0.1", PORT + 1, cls.discord.app, threaded=True),
        ]
        for server in cls.servers:
            threading.Thread(target=server.serve_forever, daemon=True).start()

        cls.pw = sync_playwright().start()
        channel = os.getenv("E2E_BROWSER_CHANNEL") or None
        cls.browser = cls.pw.chromium.launch(channel=channel)
        ARTIFACTS.mkdir(parents=True, exist_ok=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        for server in cls.servers:
            server.shutdown()
        for item in cls.patches:
            item.stop()
        cls.env.stop()

    @staticmethod
    def _fake_feed_download(url, **kwargs):
        if url.rstrip("/") in (FEED_URL, "https://news.example"):
            return Mock(status_code=200, content=RSS, url=FEED_URL, raise_for_status=lambda: None)
        raise AssertionError(f"unexpected download {url}")

    def setUp(self):
        self.discord.problems.clear()
        self.context = self.browser.new_context(viewport={"width": 1280, "height": 900})
        self.page = self.context.new_page()
        self.page.set_default_timeout(10_000)
        self.js_errors = []
        self.page.on("pageerror", lambda exc: self.js_errors.append(str(exc)))

    def tearDown(self):
        # Last screen of every flow, uploaded as a CI artifact for debugging.
        self.page.screenshot(path=str(ARTIFACTS / f"{self._testMethodName}.png"), full_page=True)
        self.context.close()
        self.assertEqual(self.js_errors, [], "JavaScript errors on the page")
        self.assertEqual(self.discord.problems, [], "OAuth authorize request was malformed")

    def login_with_discord(self, user_id):
        self.discord.user_id = user_id
        self.page.goto(BASE + "/")
        self.page.get_by_role("link", name="Đăng nhập Discord").first.click()
        self.page.wait_for_url(BASE + "/dashboard")

    # ------------------------------------------------------------------ flows
    def test_login_add_view_and_disable_feed(self):
        page = self.page
        self.login_with_discord("701")
        expect(page.locator(".flash-success")).to_contain_text("Đăng nhập Discord thành công")
        expect(page.get_by_role("heading", name="Chào Tester 701")).to_be_visible()
        # Only servers where the user may manage feeds are offered.
        expect(page.get_by_text("Manager Guild")).to_be_visible()
        expect(page.get_by_text("Member Guild")).to_have_count(0)

        page.get_by_text("Manager Guild").click()
        page.wait_for_url(f"{BASE}/guilds/111/feeds")
        page.get_by_label("Địa chỉ RSS/Atom hoặc website").fill(FEED_URL)
        page.get_by_label("Gửi bài mới đến").fill("news")
        page.get_by_role("button", name="Thêm feed").click()
        expect(page.locator(".flash-success")).to_contain_text("Example News")
        expect(page.locator(".managed-feed")).to_have_count(1)
        expect(page.locator(".managed-feed .channel-tag")).to_have_text("# news")

        page.get_by_role("link", name="Chi tiết feed").click()
        expect(page.get_by_role("heading", name="Example News").first).to_be_visible()
        expect(page.get_by_text("Daily news")).to_be_visible()
        page.get_by_role("link", name="Quay lại").click()
        page.wait_for_url(f"{BASE}/guilds/111/feeds")

        # Cancelling the confirmation keeps the feed.
        page.once("dialog", lambda dialog: dialog.dismiss())
        page.get_by_role("button", name="Tắt feed").click()
        expect(page.locator(".managed-feed")).to_have_count(1)

        page.once("dialog", lambda dialog: dialog.accept())
        page.get_by_role("button", name="Tắt feed").click()
        expect(page.locator(".flash-success")).to_contain_text("Đã tắt feed")
        expect(page.locator(".managed-feed")).to_have_count(0)

    def test_channel_must_come_from_the_suggestion_list(self):
        page = self.page
        self.login_with_discord("702")
        page.goto(f"{BASE}/guilds/111/feeds")
        page.get_by_label("Địa chỉ RSS/Atom hoặc website").fill(FEED_URL)
        page.get_by_label("Gửi bài mới đến").fill("not-a-channel")
        page.get_by_role("button", name="Thêm feed").click()
        # Client-side validation blocks the submit; no request leaves the page.
        self.assertEqual(page.url, f"{BASE}/guilds/111/feeds")
        message = page.get_by_label("Gửi bài mới đến").evaluate("el => el.validationMessage")
        self.assertIn("channel", message)

    def test_server_without_permission_is_forbidden(self):
        page = self.page
        self.login_with_discord("703")
        response = page.goto(f"{BASE}/guilds/222/feeds")
        self.assertEqual(response.status, 403)
        expect(page.get_by_text("Bạn không có quyền quản trị server này.")).to_be_visible()
        page.get_by_role("link", name="Quay lại").click()
        page.wait_for_url(BASE + "/dashboard")

    def test_logout_ends_the_session(self):
        page = self.page
        self.login_with_discord("704")
        page.get_by_role("button", name="Đăng xuất").click()
        page.wait_for_url(BASE + "/")
        expect(page.locator(".flash-success")).to_contain_text("Bạn đã đăng xuất")
        response = self.context.request.get(BASE + "/dashboard", max_redirects=0)
        self.assertEqual(response.status, 302)
        self.assertTrue(response.headers["location"].endswith("/login"))

    def test_admin_locks_user_and_user_can_no_longer_log_in(self):
        page = self.page
        self.login_with_discord("705")  # creates the account
        self.context.clear_cookies()

        page.goto(BASE + "/admin/login")
        page.get_by_label("Tên đăng nhập").fill("e2e-admin")
        page.get_by_label("Mật khẩu").fill("wrong-password")
        page.get_by_role("button", name="Đăng nhập").click()
        expect(page.locator(".flash-error")).to_contain_text("không đúng")
        page.get_by_label("Tên đăng nhập").fill("e2e-admin")
        page.get_by_label("Mật khẩu").fill("e2e-admin-pass")
        page.get_by_role("button", name="Đăng nhập").click()
        page.wait_for_url(BASE + "/admin")

        page.goto(BASE + "/admin/users?q=705")
        row = page.locator("tr", has_text="user705")
        page.once("dialog", lambda dialog: dialog.accept())
        row.get_by_role("button", name="Khóa").click()
        expect(page.locator("tr", has_text="user705")).to_contain_text("Đã khóa")

        self.context.clear_cookies()
        self.discord.user_id = "705"
        page.goto(BASE + "/")
        page.get_by_role("link", name="Đăng nhập Discord").first.click()
        page.wait_for_url(BASE + "/")
        expect(page.locator(".flash-error")).to_contain_text("bị khóa")

    def test_language_switch_persists_across_pages(self):
        page = self.page
        page.goto(BASE + "/admin/login")
        page.get_by_role("link", name="EN").click()
        expect(page.get_by_role("heading", name="Admin login")).to_be_visible()
        page.goto(BASE + "/")
        expect(page.get_by_role("link", name="Log in with Discord").first).to_be_visible()


if __name__ == "__main__":
    unittest.main()
