from typing import Optional
from nextcord import DMChannel
from nextcord import TextChannel
from nextcord.ext.commands import Context
from nextcord import Interaction
from typing import Optional

class CheckCogs:
    @staticmethod
    async def is_dm_channel(ctx):
        if isinstance(ctx.channel, DMChannel):
            return True
        return False
    
    @staticmethod
    async def is_text_channel(ctx):
        if isinstance(ctx.channel, TextChannel):
            return True
        return False
