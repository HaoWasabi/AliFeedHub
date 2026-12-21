import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from unittest.mock import Mock, patch

from flask import session as flask_session


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from dal.user_dal import UserDAL
from dto.user_dto import UserDTO
from web.app import (
    _bot_invite_url,
    _bot_is_in_guild,
    _current_oauth_session,
    _oauth_sessions,
    _persist_oauth_session,
    _refresh_access_token,
    app,
)


try:
    from tests._support import isolate_database
except ImportError:  # run directly: python tests/<file>.py
    from _support import isolate_database


def setUpModule():
    isolate_database()


class DiscordOAuthTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True, SECRET_KEY="test-secret")
        self.client = app.test_client()

    def test_login_stores_and_sends_oauth_state(self):
        with patch.dict(os.environ, {
            "DISCORD_CLIENT_ID": "test-client",
            "DISCORD_CLIENT_SECRET": "test-secret",
            "DISCORD_REDIRECT_URI": "http://localhost:8080/auth/discord/callback",
            "FLASK_SECRET_KEY": "stable-test-secret",
        }):
            response = self.client.get("/login")

        self.assertEqual(response.status_code, 302)
        query = parse_qs(urlparse(response.location).query)
        self.assertIn("state", query)
        with self.client.session_transaction() as session:
            self.assertEqual(session["oauth_state"], query["state"][0])

    def test_callback_without_state_returns_to_login_page_with_guidance(self):
        response = self.client.get(
            "/auth/discord/callback?code=unused",
            follow_redirects=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            "Không thể xác minh phiên đăng nhập Discord".encode("utf-8"),
            response.data,
        )
        self.assertIn(b"10000", response.data)

    @patch("web.app.requests.post")
    def test_refresh_uses_discord_api_token_endpoint(self, mock_post):
        response = Mock()
        response.json.return_value = {
            "access_token": "new-access-token",
            "expires_in": 3600,
        }
        mock_post.return_value = response
        auth_session = {"expires_at": 0, "refresh_token": "refresh-token"}

        with patch.dict(os.environ, {
            "DISCORD_CLIENT_ID": "test-client",
            "DISCORD_CLIENT_SECRET": "test-secret",
        }):
            access_token = _refresh_access_token(auth_session)

        self.assertEqual(access_token, "new-access-token")
        self.assertEqual(
            mock_post.call_args.args[0],
            "https://discord.com/api/v10/oauth2/token",
        )

    def test_bot_membership_distinguishes_missing_access(self):
        response = Mock()
        response.status_code = 404

        with (
            patch.dict(os.environ, {"DISCORD_TOKEN": "bot-token"}),
            patch("web.app.requests.get", return_value=response),
        ):
            self.assertFalse(_bot_is_in_guild("guild-1"))

        response.status_code = 200
        with (
            patch.dict(os.environ, {"DISCORD_TOKEN": "bot-token"}),
            patch("web.app.requests.get", return_value=response),
        ):
            self.assertTrue(_bot_is_in_guild("guild-1"))

    def test_bot_invite_url_is_limited_to_selected_guild(self):
        with patch.dict(os.environ, {"DISCORD_BOT_CLIENT_ID": "test-bot-client"}):
            query = parse_qs(urlparse(_bot_invite_url("guild-1")).query)

        self.assertEqual(query["client_id"], ["test-bot-client"])
        self.assertEqual(query["guild_id"], ["guild-1"])
        self.assertEqual(query["disable_guild_select"], ["true"])
        self.assertEqual(query["scope"], ["bot applications.commands"])

    def test_bot_invite_url_uses_oauth_client_id_as_fallback(self):
        with patch.dict(os.environ, {"DISCORD_CLIENT_ID": "oauth-client"}):
            with patch.dict(os.environ, {"DISCORD_BOT_CLIENT_ID": ""}):
                query = parse_qs(urlparse(_bot_invite_url("guild-1")).query)

        self.assertEqual(query["client_id"], ["oauth-client"])

    def test_bot_invite_url_requires_a_configured_client_id(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError):
                _bot_invite_url("guild-1")

    def test_successful_logins_are_persisted(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = str(Path(temp_dir) / "login-history.sqlite3")
            with patch("dal.base_dal.db_path", db_path):
                dal = UserDAL()
                user = UserDTO("discord-user", "user")
                self.assertTrue(dal.save_user(user))
                self.assertTrue(dal.record_login("discord-user"))
                self.assertTrue(dal.record_login("discord-user"))

            connection = sqlite3.connect(db_path)
            try:
                rows = connection.execute(
                    "SELECT discord_id, login_time FROM tbl_login_history "
                    "ORDER BY id"
                ).fetchall()
            finally:
                connection.close()

        self.assertEqual(len(rows), 2)
        self.assertEqual([row[0] for row in rows], ["discord-user", "discord-user"])
        self.assertTrue(all(row[1] for row in rows))

    def test_oauth_session_survives_in_memory_cache_loss(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = str(Path(temp_dir) / "oauth-session.sqlite3")
            with patch("dal.base_dal.db_path", db_path):
                UserDAL().save_user(UserDTO("discord-user", "user"))
                auth_session = {
                    "access_token": "access-secret",
                    "refresh_token": "refresh-secret",
                    "expires_at": 12345,
                    "discord_id": "discord-user",
                }
                _persist_oauth_session("auth-session", auth_session)
                _oauth_sessions.clear()

                with app.test_request_context("/"):
                    flask_session["auth_session_id"] = "auth-session"
                    restored_session = _current_oauth_session()

                connection = sqlite3.connect(db_path)
                try:
                    encrypted_tokens = connection.execute(
                        "SELECT encrypted_tokens FROM tbl_oauth_session "
                        "WHERE auth_id = ?",
                        ("auth-session",),
                    ).fetchone()[0]
                finally:
                    connection.close()

        self.assertEqual(restored_session, auth_session)
        self.assertNotIn(b"refresh-secret", encrypted_tokens)
        _oauth_sessions.clear()

    def test_logout_deletes_persisted_oauth_session(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = str(Path(temp_dir) / "oauth-logout.sqlite3")
            with patch("dal.base_dal.db_path", db_path):
                UserDAL().save_user(UserDTO("discord-user", "user"))
                _persist_oauth_session("auth-session", {
                    "access_token": "access-secret",
                    "refresh_token": "refresh-secret",
                    "expires_at": 12345,
                    "discord_id": "discord-user",
                })
                with self.client.session_transaction() as browser_session:
                    browser_session["auth_session_id"] = "auth-session"
                    browser_session["csrf_token"] = "test-csrf"
                    browser_session["user"] = {"discord_id": "discord-user"}

                response = self.client.post(
                    "/logout",
                    data={"csrf_token": "test-csrf"},
                )

                self.assertEqual(response.status_code, 302)
                connection = sqlite3.connect(db_path)
                try:
                    remaining = connection.execute(
                        "SELECT COUNT(*) FROM tbl_oauth_session"
                    ).fetchone()[0]
                finally:
                    connection.close()

        self.assertEqual(remaining, 0)
        _oauth_sessions.clear()


if __name__ == "__main__":
    unittest.main()
