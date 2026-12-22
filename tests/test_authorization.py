"""Authorization matrix for changing feeds, via Discord commands and the dashboard.

Personas
- regular:   member of the server without Manage Server / Administrator
- outsider:  not a member of the server (DM, another server, or not in the guild list)
- manager:   server owner, Administrator, or Manage Server

Every unauthorized attempt must be refused *and* leave stored feeds unchanged.
"""
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import nextcord

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from utils import permissions  # noqa: E402
from utils.permissions import (  # noqa: E402
    MISSING_PERMISSION,
    NOT_IN_SERVER,
    WRONG_CHANNEL,
    can_manage_feeds_from_bits,
    feed_change_denial,
)

try:
    from tests._support import isolate_database
except ImportError:  # run directly: python tests/<file>.py
    from _support import isolate_database


def setUpModule():
    isolate_database()


FEED_URL = "https://feed.example/rss.xml"
OWNER_ID, ADMIN_ID, MANAGER_ID, MEMBER_ID, OUTSIDER_ID = 1, 2, 3, 4, 5


# ---------------------------------------------------------------- fake Discord objects
def make_guild(guild_id, members):
    guild = Mock(spec=nextcord.Guild)
    guild.id, guild.name, guild.owner_id = guild_id, f"Guild {guild_id}", OWNER_ID
    guild.get_member.side_effect = lambda uid: members.get(uid)
    return guild


def make_member(user_id, guild, **perms):
    member = Mock(spec=nextcord.Member)
    member.id, member.name, member.guild = user_id, f"user{user_id}", guild
    member.guild_permissions = nextcord.Permissions(**perms)
    return member


def make_channel(channel_id, guild, cls=nextcord.TextChannel):
    channel = Mock(spec=cls)
    channel.id, channel.name, channel.guild = channel_id, f"ch{channel_id}", guild
    channel.mention = f"<#{channel_id}>"
    return channel


class World:
    """Server A (where feeds live) and server B (the outsider's own server)."""

    def __init__(self):
        members_a, members_b = {}, {}
        self.guild_a = make_guild(100, members_a)
        self.guild_b = make_guild(200, members_b)
        self.owner = make_member(OWNER_ID, self.guild_a)
        self.admin = make_member(ADMIN_ID, self.guild_a, administrator=True)
        self.manager = make_member(MANAGER_ID, self.guild_a, manage_guild=True)
        self.member = make_member(MEMBER_ID, self.guild_a, send_messages=True, manage_channels=True)
        self.outsider_in_b = make_member(OUTSIDER_ID, self.guild_b, administrator=True)
        self.outsider_user = Mock(spec=nextcord.User)
        self.outsider_user.id = OUTSIDER_ID
        for m in (self.owner, self.admin, self.manager, self.member):
            members_a[m.id] = m
        members_b[OUTSIDER_ID] = self.outsider_in_b
        self.channel_a = make_channel(1001, self.guild_a)
        self.channel_b = make_channel(2001, self.guild_b)
        self.voice_a = make_channel(1002, self.guild_a, cls=nextcord.VoiceChannel)


# ---------------------------------------------------------------- rule unit tests
class PermissionRuleTests(unittest.TestCase):
    def setUp(self):
        self.w = World()

    def test_managers_allowed(self):
        for user in (self.w.owner, self.w.admin, self.w.manager):
            self.assertIsNone(feed_change_denial(self.w.guild_a, user, self.w.channel_a), user.id)

    def test_regular_member_denied_even_with_other_permissions(self):
        self.assertEqual(feed_change_denial(self.w.guild_a, self.w.member, self.w.channel_a), MISSING_PERMISSION)

    def test_outsider_denied_in_every_form(self):
        w = self.w
        # From a DM (no guild): the prefix converter can resolve any channel by ID there.
        self.assertEqual(feed_change_denial(None, w.outsider_user, w.channel_a), NOT_IN_SERVER)
        # Plain User object that is not a member of server A.
        self.assertEqual(feed_change_denial(w.guild_a, w.outsider_user, w.channel_a), MISSING_PERMISSION)
        # Admin of server B targeting a channel of server A from server B.
        self.assertEqual(feed_change_denial(w.guild_b, w.outsider_in_b, w.channel_a), WRONG_CHANNEL)
        # Member object of B presented in A's context does not count as A's member.
        self.assertEqual(feed_change_denial(w.guild_a, w.outsider_in_b, w.channel_a), MISSING_PERMISSION)

    def test_manager_cannot_target_other_server_or_non_text_channel(self):
        self.assertEqual(feed_change_denial(self.w.guild_a, self.w.manager, self.w.channel_b), WRONG_CHANNEL)
        self.assertEqual(feed_change_denial(self.w.guild_a, self.w.manager, self.w.voice_a), WRONG_CHANNEL)
        self.assertEqual(feed_change_denial(self.w.guild_a, self.w.manager, None), WRONG_CHANNEL)

    def test_dashboard_permission_bits(self):
        self.assertTrue(can_manage_feeds_from_bits("0", owner=True))
        self.assertTrue(can_manage_feeds_from_bits(str(permissions.ADMINISTRATOR)))
        self.assertTrue(can_manage_feeds_from_bits(str(permissions.MANAGE_GUILD)))
        for bits in ("0", str(0x10 | 0x800 | 0x2000), None, "abc", "-"):
            self.assertFalse(can_manage_feeds_from_bits(bits), bits)


# ---------------------------------------------------------------- Discord commands
class BotCommandAuthorizationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.w = World()
        self.patches = {
            name: patch(f"cogs.command_set_feed.{name}")
            for name in ("read_rss_link", "FeedBLL", "ServerBLL", "ChannelBLL", "get_rss_link")
        }
        self.mocks = {name: p.start() for name, p in self.patches.items()}
        feed_dto = Mock()
        feed_dto.get_link_feed.return_value = "https://feed.example/"
        self.mocks["read_rss_link"].return_value = (feed_dto, None)
        self.delete_bll = patch("cogs.command_delete_feed.FeedBLL").start()
        self.delete_bll.return_value.get_feed_by_link_atom_feed_and_channel_id.return_value = object()
        self.addCleanup(patch.stopall)

    def set_cog(self):
        from cogs.command_set_feed import CommandSetFeed

        return CommandSetFeed(Mock())

    def delete_cog(self):
        from cogs.command_delete_feed import CommandDeleteFeed

        return CommandDeleteFeed(Mock())

    def inserted(self):
        return self.mocks["FeedBLL"].return_value.insert_feed.called

    def deleted(self):
        bll = self.delete_bll.return_value
        return bll.delete_feed_by_channel_id.called or bll.delete_feed_by_link_atom_feed_and_channel_id.called

    # --- setfeed
    async def test_setfeed_denied_cases(self):
        w = self.w
        cases = [
            ("regular member", w.guild_a, w.member, w.channel_a),
            ("outsider via DM", None, w.outsider_user, w.channel_a),
            ("outsider admin of B", w.guild_b, w.outsider_in_b, w.channel_a),
            ("non-member user", w.guild_a, w.outsider_user, w.channel_a),
            ("manager, foreign channel", w.guild_a, w.manager, w.channel_b),
        ]
        for label, guild, user, channel in cases:
            with self.subTest(label):
                source = Mock(send=AsyncMock())
                await self.set_cog()._handle_feed(source, guild, channel, user, FEED_URL)
                self.assertFalse(self.inserted(), label)
                self.mocks["read_rss_link"].assert_not_called()
                source.send.assert_awaited_once()

    async def test_setfeed_allowed_for_managers(self):
        for user in (self.w.owner, self.w.admin, self.w.manager):
            with self.subTest(user.id):
                self.mocks["FeedBLL"].return_value.insert_feed.reset_mock()
                await self.set_cog()._handle_feed(Mock(send=AsyncMock()), self.w.guild_a, self.w.channel_a, user, FEED_URL)
                stored = self.mocks["FeedBLL"].return_value.insert_feed.call_args.args[0]
                stored.set_channel_id.assert_called_with("1001")

    async def test_prefix_setfeed_from_dm_with_foreign_channel_id(self):
        ctx = Mock(guild=None, author=self.w.outsider_user, channel=Mock(), send=AsyncMock())
        cog = self.set_cog()
        await cog.set_feed.callback(cog, ctx, FEED_URL, self.w.channel_a)
        self.assertFalse(self.inserted())
        self.assertEqual(ctx.send.await_args.args[0], NOT_IN_SERVER)

    async def test_slash_setfeed_checks_before_network(self):
        interaction = Mock(guild=self.w.guild_a, user=self.w.member, channel=self.w.channel_a)
        interaction.response.defer = AsyncMock()
        interaction.followup.send = AsyncMock()
        cog = self.set_cog()
        await cog.slash_set_feed.callback(cog, interaction, None, "https://site.example/", None)
        self.mocks["get_rss_link"].assert_not_called()
        self.assertFalse(self.inserted())
        self.assertEqual(interaction.followup.send.await_args.args[0], MISSING_PERMISSION)

    # --- deletefeed
    async def test_deletefeed_denied_cases(self):
        w = self.w
        cases = [
            ("regular member, one feed", w.guild_a, w.member, w.channel_a, FEED_URL),
            ("regular member, all feeds", w.guild_a, w.member, w.channel_a, None),
            ("outsider via DM", None, w.outsider_user, w.channel_a, None),
            ("outsider admin of B", w.guild_b, w.outsider_in_b, w.channel_a, None),
            ("manager, foreign channel", w.guild_a, w.manager, w.channel_b, None),
        ]
        for label, guild, user, channel, link in cases:
            with self.subTest(label):
                await self.delete_cog()._delete_feed(Mock(send=AsyncMock()), guild, channel, user, link)
                self.assertFalse(self.deleted(), label)

    async def test_deletefeed_allowed_for_managers(self):
        for user in (self.w.owner, self.w.admin, self.w.manager):
            with self.subTest(user.id):
                bll = self.delete_bll.return_value
                bll.delete_feed_by_link_atom_feed_and_channel_id.reset_mock()
                await self.delete_cog()._delete_feed(Mock(send=AsyncMock()), self.w.guild_a, self.w.channel_a, user, FEED_URL)
                bll.delete_feed_by_link_atom_feed_and_channel_id.assert_called_once_with(FEED_URL, "1001")

    async def test_prefix_deletefeed_from_dm_is_refused(self):
        ctx = Mock(guild=None, author=self.w.outsider_user, send=AsyncMock())
        cog = self.delete_cog()
        await cog.command_delete_feed.callback(cog, ctx, self.w.channel_a, None)
        self.assertFalse(self.deleted())

    async def test_slash_deletefeed_refused_for_regular_member(self):
        interaction = Mock(guild=self.w.guild_a, user=self.w.member)
        interaction.response.defer = AsyncMock()
        interaction.followup.send = AsyncMock()
        cog = self.delete_cog()
        await cog.slash_delete_feed.callback(cog, interaction, self.w.channel_a, None, None)
        self.assertFalse(self.deleted())

    def test_slash_commands_hidden_from_non_managers_and_dms(self):
        from cogs.command_delete_feed import CommandDeleteFeed
        from cogs.command_set_feed import CommandSetFeed

        for command in (CommandSetFeed.slash_set_feed, CommandDeleteFeed.slash_delete_feed):
            perms = command.default_member_permissions
            self.assertEqual(getattr(perms, "value", perms), nextcord.Permissions(manage_guild=True).value)
            self.assertFalse(command.dm_permission)


# ---------------------------------------------------------------- dashboard
class DashboardAuthorizationTests(unittest.TestCase):
    """The same three personas against every feed-changing web route."""

    @classmethod
    def setUpClass(cls):
        from bll.channel_bll import ChannelBLL
        from bll.feed_bll import FeedBLL
        from bll.server_bll import ServerBLL
        from bll.user_bll import UserBLL
        from dto.channel_dto import ChannelDTO
        from dto.feed_dto import FeedDTO
        from dto.server_dto import ServerDTO
        from dto.user_dto import UserDTO

        for gid, cid in (("g1", "c1"), ("g2", "c2")):
            ServerBLL().insert_server(ServerDTO(gid, gid))
            ChannelBLL().insert_channel(ChannelDTO(cid, gid, cid))
            FeedBLL().insert_feed(FeedDTO("https://site.example/", f"{FEED_URL}?{cid}", f"Feed {cid}", "", "", "", cid))
        for uid in ("u-member", "u-outsider", "u-manager"):
            UserBLL().save_user(UserDTO(uid, uid))

    GUILDS = {
        "u-member": [{"id": "g1", "name": "G1", "owner": False, "permissions": str(0x400 | 0x800 | 0x10)}],
        "u-outsider": [{"id": "g9", "name": "Elsewhere", "owner": True, "permissions": "8"}],
        "u-manager": [
            {"id": "g1", "name": "G1", "owner": False, "permissions": str(0x20)},
            {"id": "g3", "name": "G3", "owner": False, "permissions": "0"},
        ],
    }

    def setUp(self):
        from web.app import app

        app.config.update(TESTING=True, SECRET_KEY="authz-secret")
        self.app = app
        patch("web.app._current_oauth_session", return_value={"access_token": "t"}).start()
        patch("web.app._bot_is_in_guild", return_value=True).start()
        patch("web.app._bot_channels", side_effect=lambda gid: [{"id": "c1", "name": "c1", "type": 0}] if gid == "g1" else []).start()
        self.resolve = patch("web.app._resolve_feed").start()
        self.addCleanup(patch.stopall)

    def client_for(self, persona):
        client = self.app.test_client()
        with client.session_transaction() as sess:
            sess["user"] = {"discord_id": persona, "username": persona}
            sess["auth_session_id"] = "x"
            sess["csrf_token"] = "tok"
        patch("web.app._discord_user_request", return_value=self.GUILDS[persona]).start()
        return client

    @staticmethod
    def active_feeds(channel_id):
        from bll.feed_bll import FeedBLL

        return [f.get_link_atom_feed() for f in FeedBLL().get_all_feed_by_channel_id(channel_id)]

    def feed_routes(self, client):
        detail = f"/guilds/g1/feeds/detail?channel_id=c1&link_atom_feed={FEED_URL}?c1"
        return {
            "list": client.get("/guilds/g1/feeds").status_code,
            "detail": client.get(detail).status_code,
            "entry": client.get("/guilds/g1/entries/detail?channel_id=c1&entry_key=x").status_code,
            "add": client.post("/guilds/g1/feeds", data={
                "csrf_token": "tok", "channel_id": "c1", "feed_url": "https://new.example/rss"}).status_code,
            "delete": client.post("/guilds/g1/feeds/delete", data={
                "csrf_token": "tok", "channel_id": "c1", "link_atom_feed": f"{FEED_URL}?c1"}).status_code,
        }

    def test_anonymous_is_sent_to_login(self):
        client = self.app.test_client()
        for path in ("/guilds/g1/feeds", "/dashboard"):
            self.assertEqual(client.get(path).status_code, 302)
        self.assertEqual(client.post("/guilds/g1/feeds/delete", data={"channel_id": "c1"}).status_code, 302)
        self.assertEqual(self.active_feeds("c1"), [f"{FEED_URL}?c1"])

    def test_regular_member_and_outsider_are_forbidden_everywhere(self):
        for persona in ("u-member", "u-outsider"):
            with self.subTest(persona):
                client = self.client_for(persona)
                self.assertEqual(set(self.feed_routes(client).values()), {403})
                self.assertNotIn(b"/guilds/g1/feeds", client.get("/dashboard").data)
                self.resolve.assert_not_called()
                self.assertEqual(self.active_feeds("c1"), [f"{FEED_URL}?c1"])

    def test_manager_without_permission_on_other_server_is_forbidden_there(self):
        client = self.client_for("u-manager")
        self.assertEqual(client.get("/guilds/g3/feeds").status_code, 403)
        self.assertEqual(client.get("/guilds/g2/feeds").status_code, 403)

    def test_manager_cannot_touch_other_servers_channels_through_own_server(self):
        client = self.client_for("u-manager")
        # c2 belongs to g2; addressing it through g1 must fail and leave it intact.
        response = client.post("/guilds/g1/feeds/delete", data={
            "csrf_token": "tok", "channel_id": "c2", "link_atom_feed": f"{FEED_URL}?c2"})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(client.get(f"/guilds/g1/feeds/detail?channel_id=c2&link_atom_feed={FEED_URL}?c2").status_code, 404)
        response = client.post("/guilds/g1/feeds", data={
            "csrf_token": "tok", "channel_id": "c2", "feed_url": "https://new.example/rss"})
        self.assertEqual(response.status_code, 400)
        self.resolve.assert_not_called()
        self.assertEqual(self.active_feeds("c2"), [f"{FEED_URL}?c2"])

    def test_manager_requests_without_csrf_are_rejected(self):
        client = self.client_for("u-manager")
        response = client.post("/guilds/g1/feeds/delete", data={"channel_id": "c1", "link_atom_feed": f"{FEED_URL}?c1"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.active_feeds("c1"), [f"{FEED_URL}?c1"])

    def test_manager_can_view_add_and_disable(self):
        from dto.feed_dto import FeedDTO

        client = self.client_for("u-manager")
        self.assertIn(b"/guilds/g1/feeds", client.get("/dashboard").data)
        self.assertEqual(client.get("/guilds/g1/feeds").status_code, 200)
        new_feed = FeedDTO("https://new.example/", "https://new.example/rss", "New", "", "", "", "")
        self.resolve.return_value = (new_feed, "https://new.example/rss")
        client.post("/guilds/g1/feeds", data={"csrf_token": "tok", "channel_id": "c1", "feed_url": "https://new.example/rss"})
        self.assertIn("https://new.example/rss", self.active_feeds("c1"))
        response = client.post("/guilds/g1/feeds/delete", data={
            "csrf_token": "tok", "channel_id": "c1", "link_atom_feed": "https://new.example/rss"})
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("https://new.example/rss", self.active_feeds("c1"))

    def test_locked_manager_is_logged_out(self):
        from bll.user_bll import UserBLL

        UserBLL().set_active("u-manager", False)
        try:
            client = self.client_for("u-manager")
            self.assertEqual(client.get("/guilds/g1/feeds").status_code, 302)
            client.post("/guilds/g1/feeds/delete", data={
                "csrf_token": "tok", "channel_id": "c1", "link_atom_feed": f"{FEED_URL}?c1"})
            self.assertEqual(self.active_feeds("c1"), [f"{FEED_URL}?c1"])
        finally:
            UserBLL().set_active("u-manager", True)


if __name__ == "__main__":
    unittest.main()
