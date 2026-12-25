import base64
import hashlib
import ipaddress
import json
import logging
import math
import os
import re
import secrets
import threading
import time
from datetime import datetime, timedelta
from functools import lru_cache
from urllib.parse import urlencode, urljoin, urlparse

import requests
from cryptography.fernet import Fernet, InvalidToken
from dotenv import load_dotenv
from flask import (
    Flask,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from bll.admin_bll import AdminBLL
from bll.channel_bll import ChannelBLL
from bll.entry_bll import EntryBLL
from bll.feed_bll import FeedBLL
from bll.plan_bll import PlanBLL
from bll.quota_bll import QuotaBLL
from bll.promotion_bll import PromotionBLL
from bll.server_bll import ServerBLL
from bll.stats_bll import StatsBLL
from bll.subscription_bll import SubscriptionBLL
from bll.user_bll import UserBLL
from dal.oauth_session_dal import OAuthSessionDAL
from utils.permissions import (
    LEVEL_ADMIN,
    LEVEL_FEED_MANAGER,
    LEVEL_OWNER,
    access_level_from_bits,
    has_feed_role,
    is_feed_user,
)
from utils.url_safety import safe_http_url
from web.i18n import LANG_COOKIE, LANGUAGES, current_language, gettext as _t
from dto.channel_dto import ChannelDTO
from dto.feed_dto import FeedDTO
from dto.plan_dto import PlanDTO
from dto.promotion_dto import PromotionDTO
from dto.server_dto import ServerDTO
from dto.user_dto import UserDTO


load_dotenv()
logger = logging.getLogger(__name__)
DISCORD_API = "https://discord.com/api/v10"
DISCORD_OAUTH = "https://discord.com/oauth2"
DISCORD_TOKEN_ENDPOINT = f"{DISCORD_API}/oauth2/token"
REQUEST_TIMEOUT = 12

def _env_flag(name: str, default: bool = False) -> bool:
    value = os.getenv(name, "").strip().lower()
    if not value:
        return default
    return value in {"1", "true", "yes", "on"}


app = Flask(__name__, template_folder="templates", static_folder="static")
app.config.update(
    SECRET_KEY=os.getenv("FLASK_SECRET_KEY") or secrets.token_hex(32),
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    # Default to Secure cookies whenever the public OAuth callback is HTTPS.
    SESSION_COOKIE_SECURE=_env_flag(
        "COOKIE_SECURE",
        default=os.getenv("DISCORD_REDIRECT_URI", "").lower().startswith("https://"),
    ),
)
if not os.getenv("FLASK_SECRET_KEY"):
    logger.warning("FLASK_SECRET_KEY is unset; persistent Discord login is disabled.")
if _env_flag("TRUST_PROXY"):
    # Behind one reverse proxy (nginx/Caddy/Traefik) that terminates HTTPS:
    # trust its X-Forwarded-* headers for scheme, host and client IP.
    from werkzeug.middleware.proxy_fix import ProxyFix

    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)


@app.after_request
def _security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if app.config["SESSION_COOKIE_SECURE"]:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    return response


@app.route("/healthz")
def healthz():
    """Liveness/readiness probe: the app is up and SQLite is reachable."""
    import sqlite3

    import dal.base_dal as base_dal

    try:
        connection = sqlite3.connect(base_dal.db_path, timeout=5)
        try:
            connection.execute("SELECT 1").fetchone()
        finally:
            connection.close()
    except sqlite3.Error:
        logger.exception("Health check failed: database unavailable")
        return {"status": "error", "database": "unavailable"}, 503
    return {"status": "ok"}, 200

_oauth_sessions = {}
_oauth_sessions_lock = threading.Lock()


def _oauth_configured() -> bool:
    return bool(os.getenv("DISCORD_CLIENT_ID") and os.getenv("DISCORD_CLIENT_SECRET"))


def _redirect_uri() -> str:
    return os.getenv("DISCORD_REDIRECT_URI", "http://localhost:8080/auth/discord/callback")


def _current_oauth_session():
    auth_id = session.get("auth_session_id")
    if not auth_id:
        return None
    with _oauth_sessions_lock:
        auth_session = _oauth_sessions.get(auth_id)
    if auth_session:
        return auth_session

    encrypted_session = OAuthSessionDAL().get_session(auth_id)
    if not encrypted_session:
        return None
    try:
        auth_session = json.loads(
            _oauth_token_cipher(app.config["SECRET_KEY"]).decrypt(
                encrypted_session
            )
        )
    except (InvalidToken, json.JSONDecodeError, UnicodeDecodeError):
        logger.exception("Unable to decrypt persisted OAuth session %s", auth_id)
        return None
    if not isinstance(auth_session, dict) or not auth_session.get("access_token"):
        logger.error("Persisted OAuth session %s is invalid", auth_id)
        return None
    with _oauth_sessions_lock:
        _oauth_sessions[auth_id] = auth_session
    return auth_session


@lru_cache(maxsize=4)
def _oauth_token_cipher(secret_key: str) -> Fernet:
    key_material = hashlib.pbkdf2_hmac(
        "sha256",
        secret_key.encode("utf-8"),
        b"ali-feed-hub/oauth-session/v1",
        200_000,
        dklen=32,
    )
    return Fernet(base64.urlsafe_b64encode(key_material))


def _persist_oauth_session(auth_id: str, auth_session: dict) -> None:
    encrypted_session = _oauth_token_cipher(app.config["SECRET_KEY"]).encrypt(
        json.dumps(auth_session).encode("utf-8")
    )
    if not OAuthSessionDAL().save_session(
        auth_id,
        auth_session["discord_id"],
        encrypted_session,
    ):
        raise RuntimeError(_t("Không thể lưu phiên đăng nhập Discord."))


def _login_required():
    if not session.get("user") or not _current_oauth_session():
        session.clear()
        flash(_t("Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại."), "warning")
        return redirect(url_for("login"))
    user = UserBLL().get_user(session["user"]["discord_id"])
    if user and not user.is_active():
        session.clear()
        flash(_t("Tài khoản của bạn đã bị khóa."), "error")
        return redirect(url_for("index"))
    return None


def _csrf_token() -> str:
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


def _validate_csrf():
    supplied = request.form.get("csrf_token", "")
    expected = session.get("csrf_token", "")
    if not supplied or not expected or not secrets.compare_digest(supplied, expected):
        abort(400, description=_t("Yêu cầu không hợp lệ. Hãy tải lại trang và thử lại."))


@app.context_processor
def inject_template_data():
    lang = current_language()
    return {
        "csrf_token": _csrf_token,
        "current_user": session.get("user"),
        "current_admin": session.get("admin"),
        "_": _t,
        "current_lang": lang,
        "html_lang": LANGUAGES[lang][2],
        "languages": LANGUAGES,
        "lang_next": _current_relative_url(),
        "format_interval": _format_interval,
        # Promotion management is temporarily hidden from the admin UI.
        # Set PROMOTIONS_UI_ENABLED=1 to show it again; routes and data are kept.
        "promotions_enabled": os.getenv("PROMOTIONS_UI_ENABLED", "0") == "1",
    }


def _format_interval(seconds: int) -> str:
    seconds = int(seconds or 0)
    if seconds <= 0:
        return _t("Mỗi phút")
    if seconds % 86400 == 0:
        return _t("{count} ngày", count=seconds // 86400)
    if seconds % 3600 == 0:
        return _t("{count} giờ", count=seconds // 3600)
    return _t("{count} phút", count=max(1, seconds // 60))


def _current_relative_url() -> str:
    if not request:
        return "/"
    path = request.full_path
    return path[:-1] if path.endswith("?") else path


def _safe_next_url(target: str) -> str:
    # Only allow same-site relative paths to avoid open redirects.
    if (
        not target
        or not target.startswith("/")
        or target.startswith("//")
        or "\\" in target
        or any(ord(ch) < 32 for ch in target)
    ):
        return url_for("index")
    return target


@app.route("/lang/<code>")
def set_language(code: str):
    if code not in LANGUAGES:
        abort(404)
    response = redirect(_safe_next_url(request.args.get("next", "")))
    response.set_cookie(
        LANG_COOKIE,
        code,
        max_age=365 * 24 * 3600,
        httponly=True,
        samesite="Lax",
        secure=app.config["SESSION_COOKIE_SECURE"],
    )
    return response


def _refresh_access_token(auth_session, auth_id=None) -> str:
    if auth_session["expires_at"] > time.time() + 30:
        return auth_session["access_token"]

    refresh_token = auth_session.get("refresh_token")
    if not refresh_token:
        raise RuntimeError(_t("Phiên Discord đã hết hạn. Vui lòng đăng nhập lại."))

    response = requests.post(
        DISCORD_TOKEN_ENDPOINT,
        data={
            "client_id": os.getenv("DISCORD_CLIENT_ID"),
            "client_secret": os.getenv("DISCORD_CLIENT_SECRET"),
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "redirect_uri": _redirect_uri(),
        },
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    token_data = response.json()
    auth_session.update(
        access_token=token_data["access_token"],
        refresh_token=token_data.get("refresh_token", refresh_token),
        expires_at=time.time() + int(token_data.get("expires_in", 0)),
    )
    if auth_id:
        _persist_oauth_session(auth_id, auth_session)
    return auth_session["access_token"]


def _discord_user_request(path: str):
    auth_session = _current_oauth_session()
    if not auth_session:
        abort(401)
    access_token = _refresh_access_token(
        auth_session,
        session.get("auth_session_id"),
    )
    response = requests.get(
        f"{DISCORD_API}/{path.lstrip('/')}",
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    return response.json()


def _guild_member(guild_id: str, user_id: str):
    """Raw guild member object read with the bot token. None if not a member."""
    bot_token = os.getenv("DISCORD_TOKEN")
    if not bot_token or not str(user_id).isdigit():
        return None
    response = requests.get(
        f"{DISCORD_API}/guilds/{guild_id}/members/{user_id}",
        headers={"Authorization": f"Bot {bot_token}"},
        timeout=REQUEST_TIMEOUT,
    )
    if response.status_code in (400, 403, 404):
        return None
    response.raise_for_status()
    return response.json()


def _member_role_ids(guild_id: str, user_id: str):
    """Role IDs of a guild member, read with the bot token. None if unknown."""
    member = _guild_member(guild_id, user_id)
    if member is None:
        return None
    return [str(role_id) for role_id in member.get("roles", [])]


def _member_option(member: dict):
    """Picker entry for a guild member object (None for bots)."""
    user = member.get("user") or {}
    if not user.get("id") or user.get("bot"):
        return None
    username = user.get("username") or str(user["id"])
    display = member.get("nick") or user.get("global_name") or username
    return {"id": str(user["id"]), "name": display, "username": username}


def _bot_members(guild_id: str):
    """Human members of a guild (first 1000).

    Discord only allows this with the Server Members privileged intent enabled
    for the bot; callers fall back to typing a user ID when it fails.
    """
    bot_token = os.getenv("DISCORD_TOKEN")
    if not bot_token:
        raise RuntimeError(_t("DISCORD_TOKEN chưa được cấu hình."))
    response = requests.get(
        f"{DISCORD_API}/guilds/{guild_id}/members",
        params={"limit": 1000},
        headers={"Authorization": f"Bot {bot_token}"},
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    members = [option for option in map(_member_option, response.json()) if option]
    return sorted(members, key=lambda member: member["name"].lower())


def _picker_labels(items, label):
    """Give every item a unique `label` (the text shown and typed in the picker)."""
    seen = {}
    for item in items:
        text = label(item)
        if text in seen:
            text = f"{text} ({item['id']})"
        seen[text] = True
        item["label"] = text
    return items


def _admin_guilds():
    """Servers where the user may manage feeds, each with an access `level`.

    owner / admin come from the user's Discord permissions (Administrator and
    Manage Server, including those granted by roles). feed_manager comes from
    a user or role the server granted feed management. Every guild route goes
    through _authorized_guild.
    """
    guild_rows = _discord_user_request("users/@me/guilds")
    user_id = str(session.get("user", {}).get("discord_id", ""))
    server_bll = ServerBLL()
    guilds = []
    for row in guild_rows:
        guild_id = str(row["id"])
        level = access_level_from_bits(row.get("permissions"), bool(row.get("owner", False)))
        if level is None and user_id and is_feed_user(guild_id, user_id):
            level = LEVEL_FEED_MANAGER
        if level is None and user_id and server_bll.get_feed_roles(guild_id):
            try:
                role_ids = _member_role_ids(guild_id, user_id)
            except requests.RequestException:
                logger.exception("Unable to read roles of %s in guild %s", user_id, guild_id)
                role_ids = None
            if role_ids and has_feed_role(guild_id, role_ids):
                level = LEVEL_FEED_MANAGER
        if level is not None:
            guilds.append({
                "id": guild_id,
                "name": row["name"],
                "icon": row.get("icon"),
                "level": level,
            })
    return guilds


def _authorized_guild(guild_id: str):
    guild = next((item for item in _admin_guilds() if item["id"] == guild_id), None)
    if not guild:
        abort(403, description=_t("Bạn không có quyền quản trị server này."))
    return guild


def _bot_roles(guild_id: str):
    """Assignable roles of a guild (no @everyone, no bot-managed roles)."""
    bot_token = os.getenv("DISCORD_TOKEN")
    if not bot_token:
        raise RuntimeError(_t("DISCORD_TOKEN chưa được cấu hình."))
    response = requests.get(
        f"{DISCORD_API}/guilds/{guild_id}/roles",
        headers={"Authorization": f"Bot {bot_token}"},
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    roles = [
        {"id": str(row["id"]), "name": row["name"], "position": row.get("position", 0)}
        for row in response.json()
        if str(row["id"]) != guild_id and not row.get("managed", False)
    ]
    return sorted(roles, key=lambda role: -role["position"])


def _active_guild_channel(guild_id: str, channel_id: str):
    channel = ChannelBLL().get_channel_by_channel_id(channel_id)
    if (
        not channel
        or channel.get_state() != 1
        or channel.get_server_id() != guild_id
    ):
        abort(404)
    return channel


def _bot_channels(guild_id: str):
    bot_token = os.getenv("DISCORD_TOKEN")
    if not bot_token:
        raise RuntimeError(_t("DISCORD_TOKEN chưa được cấu hình."))
    response = requests.get(
        f"{DISCORD_API}/guilds/{guild_id}/channels",
        headers={"Authorization": f"Bot {bot_token}"},
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    return [
        {"id": str(row["id"]), "name": row["name"], "type": row["type"]}
        for row in response.json()
        if row.get("type") in (0, 5)
    ]


def _bot_is_in_guild(guild_id: str):
    bot_token = os.getenv("DISCORD_TOKEN")
    if not bot_token:
        return None
    response = requests.get(
        f"{DISCORD_API}/guilds/{guild_id}",
        headers={"Authorization": f"Bot {bot_token}"},
        timeout=REQUEST_TIMEOUT,
    )
    if response.status_code in (403, 404):
        return False
    response.raise_for_status()
    return True


def _bot_invite_url(guild_id: str) -> str:
    client_id = os.getenv("DISCORD_BOT_CLIENT_ID") or os.getenv("DISCORD_CLIENT_ID")
    if not client_id:
        raise RuntimeError(_t("DISCORD_BOT_CLIENT_ID chưa được cấu hình."))
    params = {
        "client_id": client_id,
        "scope": "bot applications.commands",
        "permissions": "19456",
        "guild_id": guild_id,
        "disable_guild_select": "true",
    }
    return f"{DISCORD_OAUTH}/authorize?{urlencode(params)}"


def _validate_feed_url(value: str) -> str:
    value = value.strip()
    parsed = urlparse(value)
    if (
        len(value) > 2048
        or parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
    ):
        raise ValueError(_t("Hãy nhập URL RSS/Atom hoặc website hợp lệ (http/https)."))

    hostname = parsed.hostname.lower()
    if hostname == "localhost" or hostname.endswith(".localhost") or hostname.endswith(".local"):
        raise ValueError(_t("Không thể dùng địa chỉ máy nội bộ làm nguồn feed."))
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        raise ValueError(_t("Không thể dùng địa chỉ IP nội bộ làm nguồn feed."))
    return value


def _safe_display_link(value: str) -> str:
    """URL usable in href/src: http(s) only, and not an internal host."""
    value = safe_http_url(value)
    if not value:
        return ""
    try:
        return _validate_feed_url(value)
    except ValueError:
        return ""


# Templates: {{ some_url|safe_url }} yields "" for javascript:, data:, etc.
app.add_template_filter(_safe_display_link, name="safe_url")


def _read_feed_or_none(url: str):
    """Read a feed; return None if the URL is reachable but is not a feed.

    Blocked (SSRF) and network errors are turned into user-facing ValueErrors.
    """
    from utils.handle_rss import (
        FeedFetchError,
        TransientFeedFetchError,
        UnsafeFeedURLError,
        read_rss_link,
    )

    try:
        feed_data = read_rss_link(rss_link=url)
    except UnsafeFeedURLError as exc:
        raise ValueError(_t("Không thể dùng địa chỉ nội bộ làm nguồn feed.")) from exc
    except TransientFeedFetchError as exc:
        raise ValueError(_t("Không thể kết nối tới nguồn tin. Hãy thử lại sau.")) from exc
    except FeedFetchError:
        return None
    feed_dto = feed_data[0] if feed_data else None
    if not feed_dto or not feed_dto.get_title_feed().strip():
        return None
    return feed_dto


def _resolve_feed(value: str):
    from utils.handle_rss import FeedFetchError, UnsafeFeedURLError, discover_rss_link

    feed_dto = _read_feed_or_none(value)
    resolved_url = value
    if feed_dto is None:
        try:
            discovered_url = discover_rss_link(value)
        except UnsafeFeedURLError as exc:
            raise ValueError(_t("Không thể dùng địa chỉ nội bộ làm nguồn feed.")) from exc
        except FeedFetchError as exc:
            raise ValueError(_t("Không thể kết nối tới nguồn tin. Hãy thử lại sau.")) from exc
        if not discovered_url:
            raise ValueError(_t("Không tìm thấy nguồn RSS/Atom hợp lệ trên website này."))
        discovered_url = _validate_feed_url(urljoin(value, discovered_url))
        feed_dto = _read_feed_or_none(discovered_url)
        resolved_url = discovered_url
    if not feed_dto or not feed_dto.get_title_feed().strip():
        raise ValueError(_t("Nguồn không có tiêu đề feed hợp lệ."))
    try:
        feed_dto.set_link_feed(_validate_feed_url(feed_dto.get_link_feed()))
    except ValueError:
        feed_dto.set_link_feed(resolved_url)
    feed_dto.set_link_atom_feed(resolved_url)
    return feed_dto, resolved_url


def _ensure_active_server_channel(guild, selected_channel):
    server_bll = ServerBLL()
    server_bll.insert_server(ServerDTO(guild["id"], guild["name"]))
    server = server_bll.get_server_by_server_id(guild["id"])
    if not server:
        raise RuntimeError(_t("Không thể lưu server Discord vào database."))
    if server and (server.get_state() != 1 or server.get_server_name() != guild["name"]):
        server.set_state(1)
        server.set_server_name(guild["name"])
        if not server_bll.update_server(server):
            raise RuntimeError(_t("Không thể kích hoạt server Discord trong database."))

    channel_bll = ChannelBLL()
    channel_bll.insert_channel(ChannelDTO(
        selected_channel["id"], guild["id"], selected_channel["name"]
    ))
    channel = channel_bll.get_channel_by_channel_id(selected_channel["id"])
    if not channel:
        raise RuntimeError(_t("Không thể lưu channel Discord vào database."))
    if channel and (
        channel.get_state() != 1
        or channel.get_channel_name() != selected_channel["name"]
        or channel.get_server_id() != guild["id"]
    ):
        channel.set_state(1)
        channel.set_channel_name(selected_channel["name"])
        channel.set_server_id(guild["id"])
        if not channel_bll.update_channel(channel):
            raise RuntimeError(_t("Không thể kích hoạt channel Discord trong database."))


@app.route("/")
def index():
    if session.get("user") and _current_oauth_session():
        return redirect(url_for("dashboard"))
    return render_template("landing.html")


@app.route("/login")
def login():
    if not os.getenv("FLASK_SECRET_KEY"):
        flash(
            _t("Hãy cấu hình FLASK_SECRET_KEY cố định để duy trì đăng nhập sau khi khởi động lại."),
            "error",
        )
        return redirect(url_for("index"))
    if not _oauth_configured():
        flash(_t("Discord OAuth chưa được cấu hình trong biến môi trường."), "error")
        return redirect(url_for("index"))
    state = secrets.token_urlsafe(32)
    session["oauth_state"] = state
    params = {
        "client_id": os.getenv("DISCORD_CLIENT_ID"),
        "response_type": "code",
        "redirect_uri": _redirect_uri(),
        "scope": "identify guilds",
        "state": state,
    }
    return redirect(f"{DISCORD_OAUTH}/authorize?{urlencode(params)}")


@app.route("/auth/discord/callback")
def discord_callback():
    error = request.args.get("error")
    if error:
        flash(_t("Bạn đã hủy hoặc không thể hoàn tất đăng nhập Discord."), "warning")
        return redirect(url_for("index"))
    expected_state = session.pop("oauth_state", None)
    supplied_state = request.args.get("state", "")
    if not expected_state or not secrets.compare_digest(expected_state, supplied_state):
        flash(
            _t("Không thể xác minh phiên đăng nhập Discord. Hãy bắt đầu đăng nhập từ nút trên Ali Feed Hub và dùng cùng một địa chỉ truy cập (localhost hoặc 127.0.0.1)."),
            "warning",
        )
        return redirect(url_for("index"))
    if not os.getenv("FLASK_SECRET_KEY"):
        flash(
            _t("Hãy cấu hình FLASK_SECRET_KEY cố định để duy trì đăng nhập sau khi khởi động lại."),
            "error",
        )
        return redirect(url_for("index"))
    if not request.args.get("code") or not _oauth_configured():
        abort(400, description=_t("Thiếu mã xác thực Discord."))

    try:
        token_response = requests.post(
            DISCORD_TOKEN_ENDPOINT,
            data={
                "client_id": os.getenv("DISCORD_CLIENT_ID"),
                "client_secret": os.getenv("DISCORD_CLIENT_SECRET"),
                "grant_type": "authorization_code",
                "code": request.args["code"],
                "redirect_uri": _redirect_uri(),
            },
            timeout=REQUEST_TIMEOUT,
        )
        token_response.raise_for_status()
        token_data = token_response.json()
        access_token = token_data["access_token"]
        headers = {"Authorization": f"Bearer {access_token}"}
        profile_response = requests.get(
            f"{DISCORD_API}/users/@me", headers=headers, timeout=REQUEST_TIMEOUT
        )
        profile_response.raise_for_status()
        profile = profile_response.json()

        discord_id = str(profile["id"])
        username = profile["username"]
        avatar_hash = profile.get("avatar")
        avatar_url = (
            f"https://cdn.discordapp.com/avatars/{discord_id}/{avatar_hash}.png?size=128"
            if avatar_hash else None
        )
        user = UserDTO(
            discord_id=discord_id,
            username=username,
            global_name=profile.get("global_name"),
            avatar_url=avatar_url,
        )
        if not UserBLL().save_user(user):
            raise RuntimeError(_t("Không thể lưu hồ sơ Discord vào database."))
        saved_user = UserBLL().get_user(discord_id)
        if saved_user and not saved_user.is_active():
            flash(_t("Tài khoản của bạn đã bị khóa. Vui lòng liên hệ quản trị viên."), "error")
            return redirect(url_for("index"))
        if not SubscriptionBLL().ensure_free_plan(discord_id):
            raise RuntimeError(_t("Không thể khởi tạo gói tài khoản."))
        if not UserBLL().record_login(discord_id):
            raise RuntimeError(_t("Không thể lưu lịch sử đăng nhập."))

        auth_id = secrets.token_urlsafe(32)
        auth_session = {
            "access_token": access_token,
            "refresh_token": token_data.get("refresh_token"),
            "expires_at": time.time() + int(token_data.get("expires_in", 0)),
            "discord_id": discord_id,
        }
        _persist_oauth_session(auth_id, auth_session)
        with _oauth_sessions_lock:
            _oauth_sessions[auth_id] = auth_session
        session.clear()
        session.permanent = True
        session["auth_session_id"] = auth_id
        session["user"] = {
            "discord_id": discord_id,
            "username": profile.get("global_name") or username,
            "avatar_url": avatar_url,
        }
        _csrf_token()
        flash(_t("Đăng nhập Discord thành công."), "success")
        return redirect(url_for("dashboard"))
    except (requests.RequestException, KeyError, RuntimeError) as error:
        logger.exception("Discord OAuth callback failed")
        flash(_t("Không thể đăng nhập Discord: {error}", error=error), "error")
        return redirect(url_for("index"))


@app.route("/logout", methods=["POST"])
def logout():
    _validate_csrf()
    auth_id = session.get("auth_session_id")
    session_deleted = True
    if auth_id:
        with _oauth_sessions_lock:
            _oauth_sessions.pop(auth_id, None)
        if not OAuthSessionDAL().delete_session(auth_id):
            logger.error("Unable to delete persisted OAuth session %s", auth_id)
            session_deleted = False
    session.clear()
    if session_deleted:
        flash(_t("Bạn đã đăng xuất."), "success")
    else:
        flash(
            _t("Đã đăng xuất khỏi trình duyệt nhưng không thể xóa phiên đã lưu."),
            "warning",
        )
    return redirect(url_for("index"))


@app.route("/dashboard")
def dashboard():
    login_redirect = _login_required()
    if login_redirect:
        return login_redirect
    try:
        guilds = _admin_guilds()
    except (requests.RequestException, RuntimeError) as error:
        logger.exception("Unable to load Discord guilds")
        flash(_t("Không thể tải danh sách server Discord: {error}", error=error), "error")
        guilds = []

    for guild in guilds:
        try:
            guild["bot_invited"] = _bot_is_in_guild(guild["id"])
            if guild["bot_invited"] is False:
                try:
                    guild["invite_url"] = _bot_invite_url(guild["id"])
                except RuntimeError:
                    logger.exception("Unable to create bot invite URL")
        except requests.RequestException:
            logger.exception("Unable to check bot membership for guild %s", guild["id"])
            guild["bot_invited"] = None

    allowed_guild_ids = {guild["id"] for guild in guilds}
    channels = {
        channel.get_channel_id(): channel
        for channel in ChannelBLL().get_all_channel()
        if channel.get_state() == 1 and channel.get_server_id() in allowed_guild_ids
    }
    guild_by_id = {guild["id"]: guild for guild in guilds}
    feed_rows = []
    for feed in FeedBLL().get_all_feed():
        channel = channels.get(feed.get_channel_id())
        if channel:
            guild = guild_by_id[channel.get_server_id()]
            feed_rows.append({
                "feed": feed,
                "feed_url": _safe_display_link(feed.get_link_feed()),
                "channel_name": channel.get_channel_name(),
                "guild_name": guild["name"],
                "guild_id": guild["id"],
                "detail_url": url_for(
                    "feed_detail",
                    guild_id=guild["id"],
                    channel_id=feed.get_channel_id(),
                    link_atom_feed=feed.get_link_atom_feed(),
                ),
            })
    subscription = SubscriptionBLL().get_subscription(session["user"]["discord_id"])
    recent_entries = EntryBLL().get_recent_entries_by_channel_ids(
        list(channels.keys()),
        limit=5,
    )
    recent_entry_rows = [
        {
            "entry": entry,
            "entry_url": _safe_display_link(entry.get_link_entry()),
            "channel_name": channels[entry.get_channel_id()].get_channel_name(),
            "detail_url": url_for(
                "entry_detail",
                guild_id=channels[entry.get_channel_id()].get_server_id(),
                channel_id=entry.get_channel_id(),
                entry_key=entry.get_entry_key(),
            ),
        }
        for entry in recent_entries
    ]
    return render_template(
        "dashboard.html",
        guilds=guilds,
        feeds=feed_rows,
        recent_entries=recent_entry_rows,
        subscription=subscription,
    )


@app.route("/guilds/<guild_id>/feeds", methods=["GET", "POST"])
def guild_feeds(guild_id: str):
    login_redirect = _login_required()
    if login_redirect:
        return login_redirect
    try:
        guild = _authorized_guild(guild_id)
        discord_channels = _bot_channels(guild_id)
    except (requests.RequestException, RuntimeError) as error:
        logger.exception("Unable to load channels for guild %s", guild_id)
        flash(_t("Không thể tải channel. Hãy kiểm tra bot đã được mời vào server: {error}", error=error), "error")
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        _validate_csrf()
        channel_id = request.form.get("channel_id", "")
        selected_channel = next(
            (channel for channel in discord_channels if channel["id"] == channel_id),
            None,
        )
        if not selected_channel:
            abort(400, description=_t("Channel không hợp lệ."))
        try:
            source_url = _validate_feed_url(request.form.get("feed_url", ""))
            feed_dto, resolved_url = _resolve_feed(source_url)
            _ensure_active_server_channel(guild, selected_channel)
            denial = QuotaBLL().check_can_add_feed(
                session["user"]["discord_id"], guild_id
            )
            if denial:
                noun = _t("server") if denial.kind == "servers" else _t("feed")
                raise ValueError(_t(
                    "Gói {plan} chỉ cho phép tối đa {limit} {noun}. Hãy nâng cấp gói hoặc xóa bớt trước khi thêm.",
                    plan=denial.plan_name, limit=denial.limit, noun=noun,
                ))
            feed_dto.set_channel_id(channel_id)
            result = FeedBLL().insert_feed(feed_dto)
            if result:
                flash(_t("Đã thêm nguồn {title} vào #{channel}.", title=feed_dto.get_title_feed(), channel=selected_channel['name']), "success")
            else:
                flash(_t("Nguồn này đã được đăng ký và đang hoạt động trong channel."), "warning")
        except (ValueError, RuntimeError, requests.RequestException) as error:
            logger.exception("Unable to add feed for guild %s", guild_id)
            flash(str(error), "error")
        return redirect(url_for("guild_feeds", guild_id=guild_id))

    active_channel_ids = {
        channel.get_channel_id()
        for channel in ChannelBLL().get_all_channel()
        if channel.get_state() == 1 and channel.get_server_id() == guild_id
    }
    feeds = [
        feed for feed in FeedBLL().get_all_feed()
        if feed.get_channel_id() in active_channel_ids
    ]
    can_configure = guild.get("level") in (LEVEL_OWNER, LEVEL_ADMIN)
    access = _feed_access_view(guild_id) if can_configure else {}
    return render_template(
        "guild_feeds.html",
        guild=guild,
        channels=discord_channels,
        feeds=feeds,
        can_configure=can_configure,
        **access,
    )


_MAX_FEED_USERS = 100


def _feed_access_view(guild_id: str) -> dict:
    """Picker data for the feed access panel: options plus what is saved now."""
    server_bll = ServerBLL()
    roles, members, members_loaded = [], [], True
    try:
        roles = _picker_labels(_bot_roles(guild_id), lambda role: role["name"])
    except (requests.RequestException, RuntimeError):
        logger.exception("Unable to load roles for guild %s", guild_id)
        flash(_t("Không thể tải danh sách role của server."), "warning")
    try:
        members = _bot_members(guild_id)
    except (requests.RequestException, RuntimeError):
        logger.warning("Unable to list members of guild %s", guild_id, exc_info=True)
        members_loaded = False
    member_by_id = {member["id"]: member for member in members}
    selected_users = []
    for user_id in server_bll.get_feed_users(guild_id):
        member = member_by_id.get(user_id)
        if member is None:
            try:
                raw = _guild_member(guild_id, user_id)
            except requests.RequestException:
                raw = None
            member = (raw and _member_option(raw)) or {"id": user_id, "name": user_id, "username": user_id}
            members.append(member)
            member_by_id[user_id] = member
        selected_users.append(member)
    _picker_labels(members, lambda member: f"{member['name']} (@{member['username']})")
    role_by_id = {role["id"]: role for role in roles}
    selected_roles = [
        role_by_id.get(role_id) or {"id": role_id, "label": role_id}
        for role_id in server_bll.get_feed_roles(guild_id)
    ]
    return {
        "roles": roles,
        "members": members,
        "members_loaded": members_loaded,
        "selected_roles": selected_roles,
        "selected_users": selected_users,
    }


@app.route("/guilds/<guild_id>/feed-access", methods=["POST"])
def guild_feed_access(guild_id: str):
    login_redirect = _login_required()
    if login_redirect:
        return login_redirect
    try:
        guild = _authorized_guild(guild_id)
    except (requests.RequestException, RuntimeError) as error:
        logger.exception("Unable to authorize guild %s", guild_id)
        flash(_t("Không thể xác minh quyền truy cập server: {error}", error=error), "error")
        return redirect(url_for("dashboard"))
    _validate_csrf()
    # Only the owner and admins may decide who else can manage feeds.
    if guild.get("level") not in (LEVEL_OWNER, LEVEL_ADMIN):
        abort(403, description=_t("Chỉ chủ server hoặc quản trị viên mới được phân quyền quản lý feed."))
    back = redirect(url_for("guild_feeds", guild_id=guild_id))
    requested_roles = list(dict.fromkeys(request.form.getlist("role_ids")))
    requested_users = list(dict.fromkeys(
        uid.strip() for uid in request.form.getlist("user_ids") if uid.strip()
    ))
    if len(requested_users) > _MAX_FEED_USERS:
        flash(_t("Chỉ được chọn tối đa {limit} user.", limit=_MAX_FEED_USERS), "error")
        return back
    try:
        valid_roles = {role["id"] for role in _bot_roles(guild_id)} if requested_roles else set()
    except (requests.RequestException, RuntimeError):
        logger.exception("Unable to load roles for guild %s", guild_id)
        flash(_t("Không thể tải danh sách role của server."), "error")
        return back
    role_ids = [rid for rid in requested_roles if rid in valid_roles]
    # Every user must be a member of this server. Check each ID directly: it
    # works without the Server Members intent and covers typed IDs too.
    user_ids, rejected = [], []
    try:
        for uid in requested_users:
            member = _guild_member(guild_id, uid)
            if member and _member_option(member):
                user_ids.append(uid)
            else:
                rejected.append(uid)
    except requests.RequestException:
        logger.exception("Unable to verify members of guild %s", guild_id)
        flash(_t("Không thể kiểm tra thành viên của server."), "error")
        return back
    if rejected:
        flash(_t("Bỏ qua user không thuộc server: {ids}", ids=", ".join(rejected)), "warning")
    if ServerBLL().set_feed_access(guild_id, role_ids, user_ids):
        flash(_t("Đã cập nhật quyền quản lý feed."), "success")
    else:
        flash(_t("Không thể lưu quyền quản lý feed."), "error")
    return back


@app.route("/guilds/<guild_id>/feeds/detail")
def feed_detail(guild_id: str):
    login_redirect = _login_required()
    if login_redirect:
        return login_redirect
    try:
        guild = _authorized_guild(guild_id)
    except (requests.RequestException, RuntimeError) as error:
        logger.exception("Unable to authorize guild %s", guild_id)
        flash(_t("Không thể xác minh quyền truy cập server: {error}", error=error), "error")
        return redirect(url_for("dashboard"))

    channel_id = request.args.get("channel_id", "")
    link_atom_feed = request.args.get("link_atom_feed", "")
    if not channel_id or not link_atom_feed:
        abort(404)
    channel = _active_guild_channel(guild_id, channel_id)
    feed = FeedBLL().get_feed_by_link_atom_feed_and_channel_id(
        link_atom_feed, channel_id
    )
    if not feed:
        abort(404)

    entry_rows = [
        {
            "entry": entry,
            "entry_url": _safe_display_link(entry.get_link_entry()),
            "detail_url": url_for(
                "entry_detail",
                guild_id=guild_id,
                channel_id=channel_id,
                entry_key=entry.get_entry_key(),
            ),
        }
        for entry in EntryBLL().get_entries_by_feed_and_channel_id(
            link_atom_feed, channel_id
        )
    ]
    return render_template(
        "feed_detail.html",
        guild=guild,
        channel=channel,
        feed=feed,
        feed_url=_safe_display_link(feed.get_link_feed()),
        feed_atom_url=_safe_display_link(feed.get_link_atom_feed()),
        feed_logo_url=_safe_display_link(feed.get_logo_feed()),
        entries=entry_rows,
    )


@app.route("/guilds/<guild_id>/entries/detail")
def entry_detail(guild_id: str):
    login_redirect = _login_required()
    if login_redirect:
        return login_redirect
    try:
        guild = _authorized_guild(guild_id)
    except (requests.RequestException, RuntimeError) as error:
        logger.exception("Unable to authorize guild %s", guild_id)
        flash(_t("Không thể xác minh quyền truy cập server: {error}", error=error), "error")
        return redirect(url_for("dashboard"))

    channel_id = request.args.get("channel_id", "")
    entry_key = request.args.get("entry_key", "")
    if not channel_id or not entry_key:
        abort(404)
    channel = _active_guild_channel(guild_id, channel_id)
    entry = EntryBLL().get_entry_by_entry_key_and_channel_id(
        entry_key, channel_id
    )
    if not entry:
        abort(404)
    feed = FeedBLL().get_feed_by_link_atom_feed_and_channel_id(
        entry.get_link_atom_feed(), channel_id
    )
    return render_template(
        "entry_detail.html",
        guild=guild,
        channel=channel,
        entry=entry,
        entry_url=_safe_display_link(entry.get_link_entry()),
        entry_image_url=_safe_display_link(entry.get_image_entry()),
        feed=feed,
    )


@app.route("/guilds/<guild_id>/feeds/delete", methods=["POST"])
def delete_feed(guild_id: str):
    login_redirect = _login_required()
    if login_redirect:
        return login_redirect
    _authorized_guild(guild_id)
    _validate_csrf()
    channel_id = request.form.get("channel_id", "")
    link_atom_feed = request.form.get("link_atom_feed", "")
    channel = ChannelBLL().get_channel_by_channel_id(channel_id)
    if not channel or channel.get_server_id() != guild_id:
        abort(404)
    if not FeedBLL().get_feed_by_link_atom_feed_and_channel_id(link_atom_feed, channel_id):
        abort(404)
    if FeedBLL().delete_feed_by_link_atom_feed_and_channel_id(link_atom_feed, channel_id):
        flash(_t("Đã tắt feed. Dữ liệu feed và bài đăng cũ vẫn được giữ lại."), "success")
    else:
        flash(_t("Không thể cập nhật trạng thái feed."), "error")
    return redirect(url_for("guild_feeds", guild_id=guild_id))


@app.route("/billing", methods=["GET", "POST"])
def billing():
    login_redirect = _login_required()
    if login_redirect:
        return login_redirect
    discord_id = session["user"]["discord_id"]
    subscription_bll = SubscriptionBLL()
    subscription_bll.ensure_free_plan(discord_id)
    if request.method == "POST":
        _validate_csrf()
        current = subscription_bll.get_subscription(discord_id)
        if request.form.get("action") == "cancel":
            # The user withdraws their pending request and keeps the plan in effect.
            if current and current.get_status() == "pending" and subscription_bll.resolve_request(
                discord_id, approve=False
            ):
                flash(_t("Đã hủy yêu cầu đăng ký gói."), "success")
            else:
                flash(_t("Không có yêu cầu nào đang chờ xử lý."), "warning")
            return redirect(url_for("billing"))
        plan_code = request.form.get("plan_code", "").strip().lower()
        plan = PlanBLL().get_plan(plan_code) if plan_code else None
        if not plan or plan.plan_code == "free":
            abort(400, description=_t("Gói đăng ký không hợp lệ."))
        if plan.is_active != 1:
            flash(_t("Gói {plan} hiện không mở đăng ký.", plan=plan.name), "warning")
            return redirect(url_for("billing"))
        if QuotaBLL().effective_plan(discord_id).plan_code == plan.plan_code:
            # Also covers a pending user re-requesting the plan they still use.
            flash(_t("Bạn đang dùng gói {plan}.", plan=plan.name), "warning")
            return redirect(url_for("billing"))
        if current and current.get_status() == "pending" and current.get_plan_code() == plan.plan_code:
            flash(_t("Yêu cầu gói {plan} đang chờ xử lý.", plan=plan.name), "warning")
            return redirect(url_for("billing"))
        if subscription_bll.request_plan(discord_id, plan.plan_code):
            flash(_t("Đã ghi nhận yêu cầu gói {plan}. Thanh toán trực tuyến chưa được bật.", plan=plan.name), "success")
        else:
            flash(_t("Không thể lưu yêu cầu đăng ký gói."), "error")
        return redirect(url_for("billing"))
    plans = [plan for plan in PlanBLL().get_all_plans() if plan.is_active == 1]
    subscription = subscription_bll.get_subscription(discord_id)
    usage = QuotaBLL().usage(discord_id)
    # A user keeps seeing their own plan even if an admin has hidden it.
    if not any(plan.plan_code == usage.plan.plan_code for plan in plans):
        plans.insert(0, usage.plan)
    # ...and the plan they are waiting for, so the pending status and cancel button stay visible.
    if subscription and subscription.get_status() == "pending" and not any(
        plan.plan_code == subscription.get_plan_code() for plan in plans
    ):
        requested = PlanBLL().get_plan(subscription.get_plan_code())
        if requested:
            plans.append(requested)
    return render_template(
        "billing.html",
        subscription=subscription,
        plans=plans,
        usage=usage,
        pro_available=_plan_available("pro"),
    )


def _plan_available(plan_code: str) -> bool:
    plan = PlanBLL().get_plan(plan_code)
    return bool(plan and plan.is_active == 1)


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
def handle_http_error(error):
    message = error.description
    if message == type(error).description:
        # Replace Werkzeug's built-in English text with a translatable one.
        message = {
            400: _t("Yêu cầu không hợp lệ."),
            403: _t("Bạn không có quyền truy cập trang này."),
            404: _t("Không tìm thấy trang hoặc dữ liệu được yêu cầu."),
        }.get(error.code, message)
    return render_template(
        "error.html",
        error_code=error.code,
        error_message=message,
    ), error.code


# ---------------------------------------------------------------- Admin area
_ADMIN_MAX_FAILURES = 5
_ADMIN_LOCK_SECONDS = 300
_admin_failures = {}
_admin_failures_lock = threading.Lock()


def _admin_required():
    if not session.get("admin"):
        flash(_t("Vui lòng đăng nhập quản trị."), "warning")
        return redirect(url_for("admin_login"))
    return None


def _admin_throttled(ip: str) -> bool:
    now = time.time()
    with _admin_failures_lock:
        attempts = [t for t in _admin_failures.get(ip, []) if now - t < _ADMIN_LOCK_SECONDS]
        _admin_failures[ip] = attempts
        return len(attempts) >= _ADMIN_MAX_FAILURES


def _admin_record_failure(ip: str) -> None:
    with _admin_failures_lock:
        _admin_failures.setdefault(ip, []).append(time.time())


def _matches(query: str, *fields) -> bool:
    if not query:
        return True
    needle = query.casefold()
    return any(needle in str(field).casefold() for field in fields if field is not None)


@app.route("/admin/admins")
def admin_admins():
    redirect_response = _admin_required()
    if redirect_response:
        return redirect_response
    query = request.args.get("q", "").strip()
    admins = [a for a in AdminBLL().get_all_admins() if _matches(query, a.username)]
    return render_template("admin/admins.html", admins=admins, q=query)


@app.route("/admin/admins/new", methods=["GET", "POST"])
def admin_admin_new():
    redirect_response = _admin_required()
    if redirect_response:
        return redirect_response
    if request.method == "POST":
        _validate_csrf()
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        try:
            if not re.fullmatch(r"[A-Za-z0-9_.-]{3,32}", username):
                raise ValueError(_t("Tên đăng nhập gồm 3-32 ký tự chữ, số, '.', '-' hoặc '_'."))
            _check_password_strength(password)
            if password != request.form.get("confirm", ""):
                raise ValueError(_t("Mật khẩu xác nhận không khớp."))
            if AdminBLL().exists(username):
                raise ValueError(_t("Tên đăng nhập đã tồn tại."))
            if not AdminBLL().insert_admin(username, password):
                raise ValueError(_t("Không thể tạo admin."))
            flash(_t("Đã tạo admin {username}.", username=username), "success")
            return redirect(url_for("admin_admins"))
        except ValueError as error:
            flash(str(error), "error")
    return render_template("admin/admin_new.html")


def _check_password_strength(password: str) -> None:
    if len(password) < 8:
        raise ValueError(_t("Mật khẩu phải có ít nhất 8 ký tự."))


@app.route("/admin/password", methods=["GET", "POST"])
def admin_password():
    redirect_response = _admin_required()
    if redirect_response:
        return redirect_response
    if request.method == "POST":
        _validate_csrf()
        try:
            new = request.form.get("new_password", "")
            _check_password_strength(new)
            if new != request.form.get("confirm", ""):
                raise ValueError(_t("Mật khẩu xác nhận không khớp."))
            if not AdminBLL().change_password(
                session["admin"], request.form.get("current_password", ""), new
            ):
                raise ValueError(_t("Mật khẩu hiện tại không đúng."))
            flash(_t("Đã đổi mật khẩu."), "success")
            return redirect(url_for("admin_home"))
        except ValueError as error:
            flash(str(error), "error")
    return render_template("admin/password.html")


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if session.get("admin"):
        return redirect(url_for("admin_home"))
    if request.method == "POST":
        _validate_csrf()
        ip = request.remote_addr or "unknown"
        if _admin_throttled(ip):
            flash(_t("Đăng nhập sai quá nhiều lần. Hãy thử lại sau vài phút."), "error")
            return render_template("admin/login.html"), 429
        username = AdminBLL().authenticate(
            request.form.get("username", "").strip(), request.form.get("password", "")
        )
        if not username:
            _admin_record_failure(ip)
            flash(_t("Tên đăng nhập hoặc mật khẩu không đúng."), "error")
            return render_template("admin/login.html"), 401
        session.clear()
        session["admin"] = username
        _csrf_token()
        return redirect(url_for("admin_home"))
    return render_template("admin/login.html")


@app.route("/admin/logout", methods=["POST"])
def admin_logout():
    _validate_csrf()
    session.pop("admin", None)
    flash(_t("Đã đăng xuất quản trị."), "success")
    return redirect(url_for("admin_login"))


@app.route("/admin")
def admin_home():
    redirect_response = _admin_required()
    if redirect_response:
        return redirect_response
    return render_template("admin/home.html", stats=StatsBLL().get_dashboard())


@app.route("/admin/account", methods=["GET", "POST"])
def admin_account():
    redirect_response = _admin_required()
    if redirect_response:
        return redirect_response
    if request.method == "POST":
        _validate_csrf()
        action = request.form.get("action")
        try:
            if action == "change_password":
                new_password = request.form.get("new_password", "")
                _check_password_strength(new_password)
                if new_password != request.form.get("confirm_password", ""):
                    raise ValueError(_t("Mật khẩu xác nhận không khớp."))
                if not AdminBLL().change_password(
                    session["admin"], request.form.get("current_password", ""), new_password
                ):
                    raise ValueError(_t("Mật khẩu hiện tại không đúng."))
                flash(_t("Đã đổi mật khẩu."), "success")
            elif action == "create_admin":
                AdminBLL().add_admin(
                    request.form.get("username", "").strip(), request.form.get("password", "")
                )
                flash(_t("Đã tạo tài khoản admin mới."), "success")
            else:
                abort(400, description=_t("Thao tác không hợp lệ."))
        except ValueError as error:
            flash(str(error), "error")
        return redirect(url_for("admin_account"))
    return render_template("admin/account.html")


@app.route("/admin/users")
def admin_users():
    redirect_response = _admin_required()
    if redirect_response:
        return redirect_response
    query = request.args.get("q", "").strip()
    pending_only = request.args.get("status") == "pending"
    subscriptions = SubscriptionBLL().get_all_subscriptions()
    users = [
        user for user in UserBLL().get_all_users()
        if _matches(query, user.get_discord_id(), user.get_username(), user.get_global_name())
        and (not pending_only or (
            user.get_discord_id() in subscriptions
            and subscriptions[user.get_discord_id()].get_status() == "pending"
        ))
    ]
    pending_count = sum(1 for sub in subscriptions.values() if sub.get_status() == "pending")
    return render_template(
        "admin/users.html", users=users, q=query, subscriptions=subscriptions,
        plan_names=_plan_names(), pending_only=pending_only, pending_count=pending_count,
    )


def _plan_names() -> dict:
    return {plan.plan_code: plan.name for plan in PlanBLL().get_all_plans()}


@app.route("/admin/users/<discord_id>")
def admin_user_detail(discord_id: str):
    redirect_response = _admin_required()
    if redirect_response:
        return redirect_response
    user = UserBLL().get_user(discord_id)
    if not user:
        abort(404)
    return render_template(
        "admin/user_detail.html",
        user=user,
        subscription=SubscriptionBLL().get_subscription(discord_id),
        effective_plan=QuotaBLL().effective_plan(discord_id),
        plan_names=_plan_names(),
        logins=UserBLL().get_login_history(discord_id),
    )


@app.route("/admin/users/<discord_id>/toggle", methods=["POST"])
def admin_user_toggle(discord_id: str):
    redirect_response = _admin_required()
    if redirect_response:
        return redirect_response
    _validate_csrf()
    user = UserBLL().get_user(discord_id)
    if not user:
        abort(404)
    new_state = not user.is_active()
    if UserBLL().set_active(discord_id, new_state):
        if not new_state:
            _revoke_user_sessions(discord_id)
        flash(_t("Đã mở khóa user.") if new_state else _t("Đã khóa user."), "success")
    else:
        flash(_t("Không thể cập nhật trạng thái user."), "error")
    return redirect(request.form.get("next") == "list"
                    and url_for("admin_users")
                    or url_for("admin_user_detail", discord_id=discord_id))


def _revoke_user_sessions(discord_id: str) -> None:
    with _oauth_sessions_lock:
        for auth_id in [k for k, v in _oauth_sessions.items() if v.get("discord_id") == discord_id]:
            _oauth_sessions.pop(auth_id, None)


@app.route("/admin/users/<discord_id>/subscription", methods=["POST"])
def admin_user_subscription(discord_id: str):
    redirect_response = _admin_required()
    if redirect_response:
        return redirect_response
    _validate_csrf()
    subscription = SubscriptionBLL().get_subscription(discord_id)
    if not subscription:
        abort(404)
    action = request.form.get("action")
    if action == "approve" and subscription.get_status() == "pending":
        ok = SubscriptionBLL().resolve_request(discord_id, approve=True)
    elif action == "reject" and subscription.get_status() == "pending":
        # Rejecting restores the plan the user had before the request.
        ok = SubscriptionBLL().resolve_request(discord_id, approve=False)
    elif action == "downgrade":
        ok = SubscriptionBLL().set_status(discord_id, "free", "active")
    else:
        abort(400, description=_t("Thao tác không hợp lệ."))
    flash(_t("Đã cập nhật gói của user.") if ok else _t("Không thể cập nhật gói."), "success" if ok else "error")
    return redirect(url_for("admin_user_detail", discord_id=discord_id))


@app.route("/admin/plans/new", methods=["GET", "POST"])
def admin_plan_new():
    redirect_response = _admin_required()
    if redirect_response:
        return redirect_response
    if request.method == "POST":
        _validate_csrf()
        try:
            plan = _plan_from_form(request.form, require_code=True)
            if plan.plan_code == "new":
                raise ValueError(_t("Mã gói không hợp lệ."))
            if PlanBLL().get_plan(plan.plan_code):
                raise ValueError(_t("Mã gói đã tồn tại."))
            if not PlanBLL().insert_plan(plan):
                raise ValueError(_t("Không thể tạo gói."))
            flash(_t("Đã tạo gói mới."), "success")
            return redirect(url_for("admin_plans"))
        except ValueError as error:
            flash(str(error), "error")
    return render_template("admin/plan_new.html")


@app.route("/admin/plans")
def admin_plans():
    redirect_response = _admin_required()
    if redirect_response:
        return redirect_response
    query = request.args.get("q", "").strip()
    plans = [
        plan for plan in PlanBLL().get_all_plans()
        if _matches(query, plan.plan_code, plan.name, plan.description)
    ]
    return render_template("admin/plans.html", plans=plans, q=query)


def _plan_from_form(form, require_code=False, code=None) -> PlanDTO:
    code = (code or form.get("plan_code", "")).strip().lower()
    name = form.get("name", "").strip()
    if require_code and not re.fullmatch(r"[a-z0-9_-]{2,32}", code):
        raise ValueError(_t("Mã gói chỉ gồm chữ thường, số, '-' hoặc '_' (2-32 ký tự)."))
    if not name or len(name) > 100:
        raise ValueError(_t("Tên gói không hợp lệ."))
    try:
        price = float(form.get("price", "0") or 0)
        duration = int(form.get("duration_days", "0") or 0)
        max_servers = int(form.get("max_servers", "0") or 0)
        max_feeds = int(form.get("max_feeds", "0") or 0)
        interval_minutes = int(form.get("update_interval_minutes", "0") or 0)
    except ValueError:
        raise ValueError(_t("Giá, thời hạn và giới hạn phải là số."))
    if not math.isfinite(price) or price > 1_000_000_000:
        raise ValueError(_t("Giá không hợp lệ."))
    if price < 0 or duration < 0:
        raise ValueError(_t("Giá và thời hạn không được âm."))
    if min(max_servers, max_feeds, interval_minutes) < 0:
        raise ValueError(_t("Giá và thời hạn không được âm."))
    if max(max_servers, max_feeds) > 1_000_000 or interval_minutes > 525_600:
        raise ValueError(_t("Giới hạn quá lớn."))
    return PlanDTO(
        code, name, form.get("description", "").strip()[:500], price, duration,
        max_servers=max_servers, max_feeds=max_feeds,
        update_interval_seconds=interval_minutes * 60,
    )


@app.route("/admin/plans/<plan_code>", methods=["GET", "POST"])
def admin_plan_detail(plan_code: str):
    redirect_response = _admin_required()
    if redirect_response:
        return redirect_response
    plan = PlanBLL().get_plan(plan_code)
    if not plan:
        abort(404)
    if request.method == "POST":
        _validate_csrf()
        try:
            updated = _plan_from_form(request.form, code=plan_code)
            flash(_t("Đã lưu gói.") if PlanBLL().update_plan(updated) else _t("Không thể lưu gói."), "success")
        except ValueError as error:
            flash(str(error), "error")
        return redirect(url_for("admin_plan_detail", plan_code=plan_code))
    return render_template(
        "admin/plan_detail.html",
        plan=plan,
        subscribers=PlanBLL().count_subscribers(plan_code),
    )


@app.route("/admin/plans/<plan_code>/toggle", methods=["POST"])
def admin_plan_toggle(plan_code: str):
    redirect_response = _admin_required()
    if redirect_response:
        return redirect_response
    _validate_csrf()
    plan = PlanBLL().get_plan(plan_code)
    if not plan:
        abort(404)
    new_state = plan.is_active != 1
    ok = PlanBLL().set_active(plan_code, new_state)
    flash((_t("Đã hiện gói.") if new_state else _t("Đã ẩn gói.")) if ok else _t("Không thể cập nhật gói."),
          "success" if ok else "error")
    return redirect(request.form.get("next") == "list"
                    and url_for("admin_plans")
                    or url_for("admin_plan_detail", plan_code=plan_code))


@app.route("/admin/promotions/new", methods=["GET", "POST"])
def admin_promotion_new():
    redirect_response = _admin_required()
    if redirect_response:
        return redirect_response
    if request.method == "POST":
        _validate_csrf()
        try:
            promo = _promotion_from_form(request.form, require_code=True)
            if promo.code == "NEW":
                raise ValueError(_t("Mã khuyến mãi không hợp lệ."))
            if PromotionBLL().get_promotion(promo.code):
                raise ValueError(_t("Mã khuyến mãi đã tồn tại."))
            if not PromotionBLL().insert_promotion(promo):
                raise ValueError(_t("Không thể tạo khuyến mãi."))
            flash(_t("Đã tạo khuyến mãi."), "success")
            return redirect(url_for("admin_promotions"))
        except ValueError as error:
            flash(str(error), "error")
    return render_template("admin/promotion_new.html")


@app.route("/admin/promotions")
def admin_promotions():
    redirect_response = _admin_required()
    if redirect_response:
        return redirect_response
    query = request.args.get("q", "").strip()
    promotions = [
        promo for promo in PromotionBLL().get_all_promotions()
        if _matches(query, promo.code, promo.name, promo.description)
    ]
    return render_template("admin/promotions.html", promotions=promotions, q=query)


def _promotion_from_form(form, require_code=False, code=None) -> PromotionDTO:
    code = (code or form.get("code", "")).strip().upper()
    name = form.get("name", "").strip()
    if require_code and not re.fullmatch(r"[A-Z0-9_-]{2,32}", code):
        raise ValueError(_t("Mã khuyến mãi chỉ gồm chữ, số, '-' hoặc '_' (2-32 ký tự)."))
    if not name or len(name) > 100:
        raise ValueError(_t("Tên khuyến mãi không hợp lệ."))
    try:
        percent = int(form.get("discount_percent", "0") or 0)
    except ValueError:
        raise ValueError(_t("Phần trăm giảm phải là số nguyên."))
    if not 0 <= percent <= 100:
        raise ValueError(_t("Phần trăm giảm phải từ 0 đến 100."))
    dates = []
    for field in ("start_date", "end_date"):
        value = form.get(field, "").strip()
        if value:
            try:
                datetime.strptime(value, "%Y-%m-%d")
            except ValueError:
                raise ValueError(_t("Ngày phải có dạng YYYY-MM-DD."))
        dates.append(value)
    if dates[0] and dates[1] and dates[0] > dates[1]:
        raise ValueError(_t("Ngày kết thúc phải sau ngày bắt đầu."))
    return PromotionDTO(code, name, form.get("description", "").strip()[:500], percent, *dates)


@app.route("/admin/promotions/<code>", methods=["GET", "POST"])
def admin_promotion_detail(code: str):
    redirect_response = _admin_required()
    if redirect_response:
        return redirect_response
    promo = PromotionBLL().get_promotion(code)
    if not promo:
        abort(404)
    if request.method == "POST":
        _validate_csrf()
        try:
            updated = _promotion_from_form(request.form, code=code)
            ok = PromotionBLL().update_promotion(updated)
            flash(_t("Đã lưu khuyến mãi.") if ok else _t("Không thể lưu khuyến mãi."), "success" if ok else "error")
        except ValueError as error:
            flash(str(error), "error")
        return redirect(url_for("admin_promotion_detail", code=code))
    return render_template("admin/promotion_detail.html", promo=promo)


@app.route("/admin/promotions/<code>/toggle", methods=["POST"])
def admin_promotion_toggle(code: str):
    redirect_response = _admin_required()
    if redirect_response:
        return redirect_response
    _validate_csrf()
    promo = PromotionBLL().get_promotion(code)
    if not promo:
        abort(404)
    new_state = promo.is_active != 1
    ok = PromotionBLL().set_active(code, new_state)
    flash((_t("Đã hiện khuyến mãi.") if new_state else _t("Đã ẩn khuyến mãi.")) if ok else _t("Không thể cập nhật."),
          "success" if ok else "error")
    return redirect(request.form.get("next") == "list"
                    and url_for("admin_promotions")
                    or url_for("admin_promotion_detail", code=code))
