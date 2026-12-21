"""Render every web page in a real browser and report UI problems.

Usage:  python tests/ui_audit.py [--lang vi,en,zh] [--no-shots]

Seeds a throw-away database, fakes the Discord API, serves the Flask app on
127.0.0.1:5099 and drives Chrome (Playwright, channel="chrome") at desktop
and mobile sizes. Screenshots and report.json are written to .ui_audit/.
"""
import json
import os
import sqlite3
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
OUT = ROOT / ".ui_audit"
_tmp = tempfile.mkdtemp()
DB = str(Path(_tmp) / "ui.sqlite3")
os.environ["DATABASE_PATH"] = DB
os.environ["FLASK_SECRET_KEY"] = "ui-audit-secret"
os.environ["DISCORD_CLIENT_ID"] = "123"
os.environ["DISCORD_CLIENT_SECRET"] = "secret"

from werkzeug.serving import make_server  # noqa: E402

from bll.admin_bll import AdminBLL  # noqa: E402
from bll.channel_bll import ChannelBLL  # noqa: E402
from bll.entry_bll import EntryBLL  # noqa: E402
from bll.feed_bll import FeedBLL  # noqa: E402
from bll.plan_bll import PlanBLL  # noqa: E402
from bll.promotion_bll import PromotionBLL  # noqa: E402
from bll.server_bll import ServerBLL  # noqa: E402
from bll.stats_bll import StatsBLL  # noqa: E402
from bll.subscription_bll import SubscriptionBLL  # noqa: E402
from bll.user_bll import UserBLL  # noqa: E402
from dto.channel_dto import ChannelDTO  # noqa: E402
from dto.entry_dto import EntryDTO  # noqa: E402
from dto.feed_dto import FeedDTO  # noqa: E402
from dto.promotion_dto import PromotionDTO  # noqa: E402
from dto.server_dto import ServerDTO  # noqa: E402
from dto.user_dto import UserDTO  # noqa: E402
from web.app import app  # noqa: E402

PORT = 5099
BASE = f"http://127.0.0.1:{PORT}"
GUILDS = [
    {"id": "guild-1", "name": "Cộng đồng Tin tức Công nghệ Việt Nam và Thế giới", "icon": None},
    {"id": "guild-2", "name": "Gaming Hub", "icon": None},
]
CHANNELS = [
    {"id": "ch-1", "name": "tin-tuc-cong-nghe", "type": 0},
    {"id": "ch-2", "name": "announcements", "type": 5},
]
FEED_URL = "https://example.com/feed.xml"
LONG_TEXT = (
    "Bản cập nhật lớn mang đến nhiều cải tiến về hiệu năng, giao diện và bảo mật. "
    "Đội ngũ phát triển cho biết phiên bản này sửa hơn 120 lỗi được cộng đồng báo cáo. "
) * 4


def seed():
    AdminBLL().create_admin("admin", "ui-audit-pass")
    AdminBLL().create_admin("moderator_with_a_long_name", "ui-audit-pass")
    users = [
        ("1001", "minhanh", "Nguyễn Thị Minh Anh"),
        ("1002", "a_really_long_discord_username_2026", None),
        ("1003", "locked_user", "Bị khóa"),
    ]
    for uid, username, global_name in users:
        UserBLL().save_user(UserDTO(uid, username, global_name))
        SubscriptionBLL().ensure_free_plan(uid)
        UserBLL().record_login(uid)
    UserBLL().set_active("1003", False)
    SubscriptionBLL().request_pro_plan("1002")

    PromotionBLL().insert_promotion(PromotionDTO(
        "SUMMER20", "Khuyến mãi mùa hè", "Giảm giá cho người dùng mới.", 20, "2026-06-01", "2027-01-31"))
    PromotionBLL().insert_promotion(PromotionDTO("OLD10", "Khuyến mãi cũ", "", 10, "", "2025-01-01"))
    PromotionBLL().insert_promotion(PromotionDTO("NEXTYEAR", "Năm mới", "", 30, "2027-12-01", ""))
    PlanBLL()  # creates the default plans

    ServerBLL().insert_server(ServerDTO("guild-1", GUILDS[0]["name"]))
    ChannelBLL().insert_channel(ChannelDTO("ch-1", "guild-1", "tin-tuc-cong-nghe"))
    FeedBLL().insert_feed(FeedDTO(
        "https://example.com", FEED_URL, "Example Tech News — Tin công nghệ mỗi ngày",
        LONG_TEXT, "", None, "ch-1"))
    for index in range(6):
        EntryBLL().insert_entry(EntryDTO(
            f"https://example.com/post-{index}", "https://example.com", FEED_URL,
            f"Bài viết số {index}: " + ("tiêu đề rất dài " * (6 if index == 0 else 1)),
            LONG_TEXT, "", "2026-12-20 08:00:00", "ch-1", delivery_status="sent"))
    StatsBLL()
    conn = sqlite3.connect(DB)
    conn.execute("UPDATE tbl_entry SET delivery_status = 'sent'")
    conn.commit()
    conn.close()


def fake_discord():
    patches = [
        patch("web.app._current_oauth_session", return_value={"access_token": "t", "discord_id": "1001"}),
        patch("web.app._admin_guilds", return_value=[dict(g) for g in GUILDS]),
        patch("web.app._bot_is_in_guild", side_effect=lambda gid: gid == "guild-1"),
        patch("web.app._bot_invite_url", return_value="https://discord.com/oauth2/authorize?client_id=123"),
        patch("web.app._bot_channels", return_value=CHANNELS),
    ]
    for item in patches:
        item.start()


def session_cookie(data: dict) -> str:
    return app.session_interface.get_signing_serializer(app).dumps(data)


def pages():
    with app.test_request_context():
        from flask import url_for
        entry = EntryBLL().get_entries_by_feed_and_channel_id(FEED_URL, "ch-1")[0]
        feed_detail = url_for("feed_detail", guild_id="guild-1", channel_id="ch-1", link_atom_feed=FEED_URL)
        entry_detail = url_for("entry_detail", guild_id="guild-1", channel_id="ch-1",
                               entry_key=entry.get_entry_key())
    return {
        "public": ["/", "/admin/login", "/does-not-exist"],
        "user": ["/dashboard", "/billing", "/guilds/guild-1/feeds", feed_detail, entry_detail],
        "admin": [
            "/admin", "/admin/users", "/admin/users/1002", "/admin/plans", "/admin/plans/pro",
            "/admin/plans/new", "/admin/promotions", "/admin/promotions/SUMMER20",
            "/admin/promotions/new", "/admin/admins", "/admin/admins/new", "/admin/password",
        ],
    }


CHECK_JS = r"""
() => {
  const vw = window.innerWidth;
  const describe = (el) => {
    let s = el.tagName.toLowerCase();
    if (el.id) s += '#' + el.id;
    if (el.classList.length) s += '.' + [...el.classList].slice(0, 2).join('.');
    const text = (el.innerText || el.value || '').trim().replace(/\s+/g, ' ').slice(0, 40);
    return text ? `${s} "${text}"` : s;
  };
  const visible = (el) => {
    const closed = el.closest('details:not([open])');
    if (closed && !el.closest('summary')) return false;
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && st.visibility !== 'hidden' && st.display !== 'none';
  };
  const out = {};
  out.pageOverflowX = document.documentElement.scrollWidth - vw;
  out.overflowing = [...document.querySelectorAll('body *')]
    .filter(el => visible(el) && el.getBoundingClientRect().right > vw + 1
      && !el.closest('.table-wrap'))
    .filter((el, _, all) => !all.some(p => p !== el && p.contains(el)))
    .slice(0, 8).map(el => `${describe(el)} right=${Math.round(el.getBoundingClientRect().right)}`);
  out.brokenImages = [...document.images].filter(i => i.complete && i.naturalWidth === 0).map(i => i.src);
  out.unnamedControls = [...document.querySelectorAll('a, button')]
    .filter(el => visible(el) && !(el.innerText || '').trim() && !el.getAttribute('aria-label')
      && !el.getAttribute('title')).map(describe);
  out.unlabeledInputs = [...document.querySelectorAll('input:not([type=hidden]), textarea, select')]
    .filter(el => visible(el) && !el.closest('label') && !el.getAttribute('aria-label')
      && !(el.id && document.querySelector(`label[for="${el.id}"]`))).map(describe);
  out.smallTargets = vw < 600 ? [...document.querySelectorAll('a, button, summary, input[type=submit]')]
    .filter(el => visible(el) && el.getBoundingClientRect().height < 32
      && !el.closest('.breadcrumb, .footer, p, small, td small, dd'))
    .slice(0, 12).map(el => `${describe(el)} h=${Math.round(el.getBoundingClientRect().height)}`) : [];
  const ids = [...document.querySelectorAll('[id]')].map(e => e.id);
  out.duplicateIds = [...new Set(ids.filter((id, i) => ids.indexOf(id) !== i))];
  out.clippedText = [...document.querySelectorAll('h1, h2, h3, .feed-title, .metric-card strong, .button, td')]
    .filter(el => visible(el) && el.scrollWidth > el.clientWidth + 1 && getComputedStyle(el).overflow !== 'visible')
    .slice(0, 6).map(describe);
  out.title = document.title;
  out.htmlLang = document.documentElement.lang;
  return out;
}
"""

EXPECTED_MENU = {
    "public": ["/#features", "/login"],
    "user": ["/dashboard", "/billing"],
    "admin": ["/admin/users", "/admin/plans", "/admin/promotions", "/admin/admins"],
}


def check_mobile_menu(page, role, lang, shots):
    """Open the hamburger menu and verify every expected link can be tapped."""
    problems = []
    toggle = page.locator(".nav-toggle")
    if not toggle.is_visible():
        return ["hamburger button not visible"]
    toggle.click()
    if toggle.get_attribute("aria-expanded") != "true":
        problems.append("aria-expanded not updated")
    for href in EXPECTED_MENU[role]:
        link = page.locator(f'#site-nav a[href="{href}"]')
        if not link.count() or not link.first.is_visible():
            problems.append(f"menu link {href} not visible")
        elif link.first.bounding_box()["height"] < 40:
            problems.append(f"menu link {href} too small")
    if role == "admin":
        page.locator(".user-menu summary").click()
        for label in ("/admin/password",):
            if not page.locator(f'.user-menu-list a[href="{label}"]').is_visible():
                problems.append("admin account menu not reachable")
    if shots:
        page.screenshot(path=str(OUT / f"{lang}-mobile-{role}-menu-open.png"))
    page.keyboard.press("Escape")
    if page.locator("#site-nav").is_visible():
        problems.append("Escape does not close the menu")
    return problems


VIEWPORTS = {"desktop": {"width": 1366, "height": 900}, "mobile": {"width": 390, "height": 844}}


def main():
    langs = ["vi"]
    for arg in sys.argv[1:]:
        if arg.startswith("--lang"):
            langs = arg.split("=", 1)[1].split(",")
    shots = "--no-shots" not in sys.argv
    OUT.mkdir(exist_ok=True)
    for old in OUT.glob("*.png"):
        old.unlink()

    seed()
    fake_discord()
    server = make_server("127.0.0.1", PORT, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    from playwright.sync_api import sync_playwright

    cookies = {
        "public": None,
        "user": session_cookie({"user": {"discord_id": "1001", "username": "Nguyễn Thị Minh Anh",
                                         "avatar_url": None}, "auth_session_id": "ui"}),
        "admin": session_cookie({"admin": "admin"}),
    }
    report = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        for lang in langs:
            for vp_name, vp in VIEWPORTS.items():
                for role, paths in pages().items():
                    context = browser.new_context(viewport=vp, device_scale_factor=1)
                    jar = [{"name": "lang", "value": lang, "url": BASE}]
                    if cookies[role]:
                        jar.append({"name": "session", "value": cookies[role], "url": BASE})
                    context.add_cookies(jar)
                    page = context.new_page()
                    current = {"errors": []}
                    page.on("console", lambda m: m.type == "error" and current["errors"].append(m.text))
                    page.on("pageerror", lambda exc: current["errors"].append(str(exc)))
                    for path in paths:
                        errors = current["errors"] = []
                        response = page.goto(BASE + path, wait_until="networkidle")
                        result = page.evaluate(CHECK_JS)
                        status = response.status if response else None
                        if status == 404:
                            # The 404 page logs its own document status; that is expected.
                            errors = [e for e in errors if "status of 404" not in e]
                        result.update(lang=lang, viewport=vp_name, role=role, path=path,
                                      status=status, jsErrors=errors)
                        report.append(result)
                        if shots:
                            name = f"{lang}-{vp_name}-{role}-{path.strip('/').split('?')[0].replace('/', '_') or 'home'}"
                            page.screenshot(path=str(OUT / f"{name}.png"), full_page=True)
                        if vp_name == "mobile" and path == paths[0]:
                            result["menu"] = check_mobile_menu(page, role, lang, shots)
                    context.close()
        browser.close()
    server.shutdown()

    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    problems = 0
    for row in report:
        issues = {k: row[k] for k in ("overflowing", "brokenImages", "unnamedControls", "unlabeledInputs",
                                       "smallTargets", "duplicateIds", "clippedText", "jsErrors", "menu")
                  if row.get(k)}
        if row["pageOverflowX"] > 0:
            issues["pageOverflowX"] = row["pageOverflowX"]
        if row["status"] not in (200, 404) or (row["status"] == 404 and "does-not-exist" not in row["path"]):
            issues["status"] = row["status"]
        if issues:
            problems += 1
            print(f"[{row['lang']}/{row['viewport']}/{row['role']}] {row['path']}")
            for key, value in issues.items():
                print(f"    {key}: {value}")
    print(f"\n{len(report)} page renders, {problems} with issues. Output: {OUT}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
