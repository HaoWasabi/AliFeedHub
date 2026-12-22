import logging
from nextcord.ext import commands
from utils.check_cogs import CheckCogs
from typing import Optional
from nextcord.ext.commands import Context
from nextcord import Interaction

class CommandsCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        
        
    async def is_dm_channel(self, ctx):
        if await CheckCogs.is_dm_channel(ctx):
            await ctx.send("Can not send DMChannels")
            return True
        else: 
            return False

    # Feed permission checks live in utils.permissions.feed_change_denial.