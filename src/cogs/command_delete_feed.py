import logging
import sqlite3
import nextcord
from nextcord.ext import commands
from nextcord import Interaction, SlashOption, TextChannel
from typing import Optional
from bll.feed_bll import FeedBLL
from utils.commands_cog import CommandsCog
from utils.handle_rss import get_rss_link
from utils.permissions import feed_change_denial

logger = logging.getLogger("CommandDeleteFeed")

class CommandDeleteFeed(CommandsCog):
    def __init__(self, bot):
        super().__init__(bot)

    @commands.command(name="deletefeed")
    async def command_delete_feed(self, ctx, channel: TextChannel, link_rss: Optional[str] = None):
        '''Delete feed notification channel.'''
        await self._delete_feed(ctx, ctx.guild, channel, ctx.author, link_rss)

    @nextcord.slash_command(
        name="deletefeed",
        description="Delete feed notification channel",
        dm_permission=False,
        # No default permission: feed manager roles are configured per server, so
        # feed_change_denial decides at run time.
    )
    async def slash_delete_feed(self, interaction: Interaction,
                                channel: TextChannel = SlashOption(description="Target channel"),
                                link_rss: Optional[str] = SlashOption(description="The RSS feed link", required=False),
                                url: Optional[str] = SlashOption(description="Website URL", required=False)):
        await interaction.response.defer()

        denial = feed_change_denial(interaction.guild, interaction.user, channel)
        if denial:
            await interaction.followup.send(denial, ephemeral=True)
            return

        if link_rss and url:
            await interaction.followup.send('Please provide either an RSS link or a URL, not both.')
            return

        if url:
            link_rss = get_rss_link(url)
            if not link_rss:
                await interaction.followup.send('RSS link not found for the provided URL.')
                return
        await self._delete_feed(interaction.followup, interaction.guild, channel, interaction.user, link_rss)

    async def _delete_feed(self, source, guild, channel, user, link_rss: Optional[str] = None):
        """Disable one feed (or all feeds) of `channel`.

        `guild` is where the command was invoked. In a DM it is None and the
        request is refused, which also blocks reaching other servers' channels
        by ID from a private message.
        """
        try:
            denial = feed_change_denial(guild, user, channel)
            if denial:
                await source.send(denial)
                return

            feed_bll = FeedBLL()
            channel_id = str(channel.id)
            if link_rss:
                if not feed_bll.get_feed_by_link_atom_feed_and_channel_id(link_rss, channel_id):
                    await source.send(f"RSS feed not found in {channel.mention}.")
                    return
                feed_bll.delete_feed_by_link_atom_feed_and_channel_id(link_rss, channel_id)
            else:
                feed_bll.delete_feed_by_channel_id(channel_id)

            await source.send("Successfully deleted feed(s) from channel.")

        except (sqlite3.Error, nextcord.HTTPException) as exc:
            await source.send(f"Unable to delete the feed: {exc}")
            logger.exception("Could not delete feed")

async def setup(bot):
    try:
        await bot.add_cog(CommandDeleteFeed(bot))
    except TypeError:
        # Fallback for older nextcord versions
        bot.add_cog(CommandDeleteFeed(bot))
