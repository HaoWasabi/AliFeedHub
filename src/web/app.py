import base64
import hashlib
import ipaddress
import json
import logging
import os
import secrets
import threading
import time
from datetime import timedelta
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

from bll.channel_bll import ChannelBLL
from bll.entry_bll import EntryBLL
from bll.feed_bll import FeedBLL
from bll.server_bll import ServerBLL
from bll.subscription_bll import SubscriptionBLL
from bll.user_bll import UserBLL
from dal.oauth_session_dal import OAuthSessionDAL
from dto.channel_dto import ChannelDTO
from dto.feed_dto import FeedDTO
from dto.server_dto import ServerDTO
from dto.user_dto import UserDTO


load_dotenv()
logger = logging.getLogger(__name__)
DISCORD_API = "https://discord.com/api/v10"
DISCORD_OAUTH = "https://discord.com/oauth2"
DISCORD_TOKEN_ENDPOINT = f"{DISCORD_API}/oauth2/token"
REQUEST_TIMEOUT = 12

app = Flask(__name__, template_folder="templates", static_folder="static")
app.config.update(
    SECRET_KEY=os.getenv("FLASK_SECRET_KEY") or secrets.token_hex(32),
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", "").lower() in {"1", "true", "yes"},
)
if not os.getenv("FLASK_SECRET_KEY"):
    logger.warning("FLASK_SECRET_KEY is unset; persistent Discord login is disabled.")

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
        raise RuntimeError("Không thể lưu phiên đăng nhập Discord.")


def _login_required():
    if not session.get("user") or not _current_oauth_session():
        session.clear()
        flash("Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.", "warning")
        return redirect(url_for("login"))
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
        abort(400, description="Yêu cầu không hợp lệ. Hãy tải lại trang và thử lại.")


@app.context_processor
def inject_template_data():
    return {
        "csrf_token": _csrf_token,
        "current_user": session.get("user"),
    }


def _refresh_access_token(auth_session, auth_id=None) -> str:
    if auth_session["expires_at"] > time.time() + 30:
        return auth_session["access_token"]

    refresh_token = auth_session.get("refresh_token")
    if not refresh_token:
        raise RuntimeError("Phiên Discord đã hết hạn. Vui lòng đăng nhập lại.")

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


def _admin_guilds():
    guild_rows = _discord_user_request("users/@me/guilds")
    guilds = []
    for row in guild_rows:
        try:
            has_admin = row.get("owner", False) or (int(row.get("permissions", "0")) & 8) == 8
        except (TypeError, ValueError):
            has_admin = bool(row.get("owner", False))
        if has_admin:
            guilds.append({
                "id": str(row["id"]),
                "name": row["name"],
                "icon": row.get("icon"),
            })
    return guilds


def _authorized_guild(guild_id: str):
    guild = next((item for item in _admin_guilds() if item["id"] == guild_id), None)
    if not guild:
        abort(403, description="Bạn không có quyền quản trị server này.")
    return guild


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
        raise RuntimeError("DISCORD_TOKEN chưa được cấu hình.")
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
        raise RuntimeError("DISCORD_BOT_CLIENT_ID chưa được cấu hình.")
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
        raise ValueError("Hãy nhập URL RSS/Atom hoặc website hợp lệ (http/https).")

    hostname = parsed.hostname.lower()
    if hostname == "localhost" or hostname.endswith(".localhost") or hostname.endswith(".local"):
        raise ValueError("Không thể dùng địa chỉ máy nội bộ làm nguồn feed.")
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        raise ValueError("Không thể dùng địa chỉ IP nội bộ làm nguồn feed.")
    return value


def _safe_display_link(value: str) -> str:
    if not isinstance(value, str):
        return ""
    try:
        return _validate_feed_url(value)
    except ValueError:
        return ""


def _resolve_feed(value: str):
    from utils.handle_rss import get_rss_link, read_rss_link

    feed_data = read_rss_link(rss_link=value)
    feed_dto = feed_data[0] if feed_data else None
    resolved_url = value
    if not feed_dto or not feed_dto.get_title_feed().strip():
        discovered_url = get_rss_link(value)
        if not discovered_url:
            raise ValueError("Không tìm thấy nguồn RSS/Atom hợp lệ trên website này.")
        discovered_url = _validate_feed_url(urljoin(value, discovered_url))
        feed_data = read_rss_link(rss_link=discovered_url)
        feed_dto = feed_data[0] if feed_data else None
        resolved_url = discovered_url
    if not feed_dto or not feed_dto.get_title_feed().strip():
        raise ValueError("Nguồn không có tiêu đề feed hợp lệ.")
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
        raise RuntimeError("Không thể lưu server Discord vào database.")
    if server and (server.get_state() != 1 or server.get_server_name() != guild["name"]):
        server.set_state(1)
        server.set_server_name(guild["name"])
        if not server_bll.update_server(server):
            raise RuntimeError("Không thể kích hoạt server Discord trong database.")

    channel_bll = ChannelBLL()
    channel_bll.insert_channel(ChannelDTO(
        selected_channel["id"], guild["id"], selected_channel["name"]
    ))
    channel = channel_bll.get_channel_by_channel_id(selected_channel["id"])
    if not channel:
        raise RuntimeError("Không thể lưu channel Discord vào database.")
    if channel and (
        channel.get_state() != 1
        or channel.get_channel_name() != selected_channel["name"]
        or channel.get_server_id() != guild["id"]
    ):
        channel.set_state(1)
        channel.set_channel_name(selected_channel["name"])
        channel.set_server_id(guild["id"])
        if not channel_bll.update_channel(channel):
            raise RuntimeError("Không thể kích hoạt channel Discord trong database.")


@app.route("/")
def index():
    if session.get("user") and _current_oauth_session():
        return redirect(url_for("dashboard"))
    return render_template("landing.html")


@app.route("/login")
def login():
    if not os.getenv("FLASK_SECRET_KEY"):
        flash(
            "Hãy cấu hình FLASK_SECRET_KEY cố định để duy trì đăng nhập sau khi khởi động lại.",
            "error",
        )
        return redirect(url_for("index"))
    if not _oauth_configured():
        flash("Discord OAuth chưa được cấu hình trong biến môi trường.", "error")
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
        flash("Bạn đã hủy hoặc không thể hoàn tất đăng nhập Discord.", "warning")
        return redirect(url_for("index"))
    expected_state = session.pop("oauth_state", None)
    supplied_state = request.args.get("state", "")
    if not expected_state or not secrets.compare_digest(expected_state, supplied_state):
        flash(
            "Không thể xác minh phiên đăng nhập Discord. Hãy bắt đầu đăng nhập từ nút "
            "trên Ali Feed Hub và dùng cùng một địa chỉ truy cập (localhost hoặc 127.0.0.1).",
            "warning",
        )
        return redirect(url_for("index"))
    if not os.getenv("FLASK_SECRET_KEY"):
        flash(
            "Hãy cấu hình FLASK_SECRET_KEY cố định để duy trì đăng nhập sau khi khởi động lại.",
            "error",
        )
        return redirect(url_for("index"))
    if not request.args.get("code") or not _oauth_configured():
        abort(400, description="Thiếu mã xác thực Discord.")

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
            raise RuntimeError("Không thể lưu hồ sơ Discord vào database.")
        if not SubscriptionBLL().ensure_free_plan(discord_id):
            raise RuntimeError("Không thể khởi tạo gói tài khoản.")
        if not UserBLL().record_login(discord_id):
            raise RuntimeError("Không thể lưu lịch sử đăng nhập.")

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
        flash("Đăng nhập Discord thành công.", "success")
        return redirect(url_for("dashboard"))
    except (requests.RequestException, KeyError, RuntimeError) as error:
        logger.exception("Discord OAuth callback failed")
        flash(f"Không thể đăng nhập Discord: {error}", "error")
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
        flash("Bạn đã đăng xuất.", "success")
    else:
        flash(
            "Đã đăng xuất khỏi trình duyệt nhưng không thể xóa phiên đã lưu.",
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
        flash(f"Không thể tải danh sách server Discord: {error}", "error")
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
        flash(f"Không thể tải channel. Hãy kiểm tra bot đã được mời vào server: {error}", "error")
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        _validate_csrf()
        channel_id = request.form.get("channel_id", "")
        selected_channel = next(
            (channel for channel in discord_channels if channel["id"] == channel_id),
            None,
        )
        if not selected_channel:
            abort(400, description="Channel không hợp lệ.")
        try:
            source_url = _validate_feed_url(request.form.get("feed_url", ""))
            feed_dto, resolved_url = _resolve_feed(source_url)
            _ensure_active_server_channel(guild, selected_channel)
            feed_dto.set_channel_id(channel_id)
            result = FeedBLL().insert_feed(feed_dto)
            if result:
                flash(f"Đã thêm nguồn {feed_dto.get_title_feed()} vào #{selected_channel['name']}.", "success")
            else:
                flash("Nguồn này đã được đăng ký và đang hoạt động trong channel.", "warning")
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
    return render_template(
        "guild_feeds.html",
        guild=guild,
        channels=discord_channels,
        feeds=feeds,
    )


@app.route("/guilds/<guild_id>/feeds/detail")
def feed_detail(guild_id: str):
    login_redirect = _login_required()
    if login_redirect:
        return login_redirect
    try:
        guild = _authorized_guild(guild_id)
    except (requests.RequestException, RuntimeError) as error:
        logger.exception("Unable to authorize guild %s", guild_id)
        flash(f"Không thể xác minh quyền truy cập server: {error}", "error")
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
        flash(f"Không thể xác minh quyền truy cập server: {error}", "error")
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
        flash("Đã tắt feed. Dữ liệu feed và bài đăng cũ vẫn được giữ lại.", "success")
    else:
        flash("Không thể cập nhật trạng thái feed.", "error")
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
        if request.form.get("plan_code") != "pro":
            abort(400, description="Gói đăng ký không hợp lệ.")
        if subscription_bll.request_pro_plan(discord_id):
            flash("Đã ghi nhận yêu cầu gói Pro. Thanh toán trực tuyến chưa được bật.", "success")
        else:
            flash("Yêu cầu Pro đang chờ xử lý hoặc gói đã được kích hoạt.", "warning")
        return redirect(url_for("billing"))
    return render_template(
        "billing.html",
        subscription=subscription_bll.get_subscription(discord_id),
    )


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
def handle_http_error(error):
    return render_template(
        "error.html",
        error_code=error.code,
        error_message=error.description,
    ), error.code
