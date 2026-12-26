import logging
from typing import Optional
import nextcord
from nextcord.ext import commands
from nextcord import Interaction, SlashOption, TextChannel
from bll.feed_bll import FeedBLL
from bll.channel_bll import ChannelBLL
from bll.quota_bll import QuotaBLL, format_denial_en
from bll.server_bll import ServerBLL
from dto.server_dto import ServerDTO
from dto.channel_dto import ChannelDTO
from utils.commands_cog import CommandsCog
from utils.handle_rss import FeedFetchError, get_rss_link, read_rss_link
from utils.permissions import feed_change_denial
from utils.url_safety import safe_http_url

logger = logging.getLogger("CommandSetFeed")

class CommandSetFeed(CommandsCog):
    def __init__(self, bot):
        super().__init__(bot)

    @commands.command(name="setfeed")
    async def set_feed(self, ctx, link_rss: str, channel: Optional[TextChannel] = None):
        """Set the feed notification channel."""
        if not link_rss:
            await ctx.send('Please provide an RSS link.')
            return
        await self._handle_feed(ctx, ctx.guild, channel or ctx.channel, ctx.author, link_rss)

    @nextcord.slash_command(
        name="setfeed",
        description="Set feed notification channel",
        dm_permission=False,
        # No default permission: feed manager roles are configured per server, so
        # feed_change_denial decides at run time.
    )
    async def slash_set_feed(self, interaction: Interaction,
                             link_rss: str = SlashOption(description="The RSS feed link", required=False),
                             url: str = SlashOption(description="Website URL", required=False),
                             channel: Optional[TextChannel] = SlashOption(description="Kênh thông báo RSS", required=False)):
        """Lệnh slash dùng để thiết lập kênh nhận thông báo từ RSS feed. Nếu không chỉ định kênh, sẽ mặc định dùng kênh hiện tại."""
        await interaction.response.defer()
        target = channel or interaction.channel

        # Check permission before doing any network work for the user.
        denial = feed_change_denial(interaction.guild, interaction.user, target)
        if denial:
            await interaction.followup.send(denial, ephemeral=True)
            return

        if link_rss and url:
            await interaction.followup.send('Please provide either an RSS link or a URL, not both.')
            return

        if not link_rss and not url:
            await interaction.followup.send('Please provide either an RSS link or a URL.')
            return

        if not link_rss and url:
            link_rss = get_rss_link(url)  # type: ignore
            if not link_rss:
                await interaction.followup.send('Not found any RSS link for the provided URL.')
                return

        await self._handle_feed(interaction.followup, interaction.guild, target, interaction.user, link_rss)

    async def _handle_feed(self, source, guild, channel, user, link_rss: str):
        """Xử lý cài đặt feed và lưu vào cơ sở dữ liệu.

        `guild` is the server where the command was invoked; the user must be
        allowed to manage feeds there and `channel` must belong to it.
        """
        try:
            denial = feed_change_denial(guild, user, channel)
            if denial:
                await source.send(denial)
                return

            link_rss = safe_http_url(link_rss)
            if not link_rss:
                await source.send("Only http:// or https:// feed URLs are allowed.")
                return

            feed_data = read_rss_link(rss_link=link_rss)
            if not feed_data or not feed_data[0]:
                await source.send("Not found any feed data.")
                return

            feed_dto = feed_data[0]
            server_dto = ServerDTO(str(guild.id), guild.name)
            channel_dto = ChannelDTO(str(channel.id), server_dto.get_server_id(), channel.name)

            ServerBLL().insert_server(server_dto)
            ChannelBLL().insert_channel(channel_dto)

            feed_dto.set_channel_id(channel_dto.get_channel_id())
            feed_dto.set_link_atom_feed(link_rss)
            # Same rule as the web dashboard: the stored website link is http(s) or
            # falls back to the feed URL itself.
            feed_dto.set_link_feed(safe_http_url(feed_dto.get_link_feed()) or link_rss)
            result, denial = QuotaBLL().add_feed(feed_dto, server_dto.get_server_id())
            if denial:
                await source.send(format_denial_en(denial))
                return
            if result != "ok":
                await source.send("This feed is already set up in that channel."
                                  if result == "exists" else "Could not save the feed.")
                return

            await source.send(f"RSS feed has been set up for {channel.mention}.")

        except (FeedFetchError, ValueError, nextcord.HTTPException) as exc:
            await source.send(f"Unable to set up this feed: {exc}")
            logger.exception("Could not set up feed %s", link_rss)

async def setup(bot):
    """Hàm khởi tạo để thêm cog vào bot."""
    try:
        await bot.add_cog(CommandSetFeed(bot))
    except TypeError:
        # Fallback for older nextcord versions
        bot.add_cog(CommandSetFeed(bot))
