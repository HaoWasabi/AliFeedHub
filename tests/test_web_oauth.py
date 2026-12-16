import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from unittest.mock import Mock, patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from dal.user_dal import UserDAL
from dto.user_dto import UserDTO
from web.app import _bot_is_in_guild, _refresh_access_token, app


class DiscordOAuthTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True, SECRET_KEY="test-secret")
        self.client = app.test_client()

    def test_login_stores_and_sends_oauth_state(self):
        with patch.dict(os.environ, {
            "DISCORD_CLIENT_ID": "test-client",
            "DISCORD_CLIENT_SECRET": "test-secret",
            "DISCORD_REDIRECT_URI": "http://localhost:8080/auth/discord/callback",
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


if __name__ == "__main__":
    unittest.main()
