import os
from urllib.parse import urlencode

import nextcord
from nextcord import Interaction
from nextcord.ui import View, Button, button

class ButtonOfHelpCommnad(View):
    def __init__(self):
        super().__init__(timeout=None)
        link_server_button = Button(style=nextcord.ButtonStyle.link, label="Our server", url="https://discord.com/invite/Q7NXBFpZeM")
        self.add_item(link_server_button)
        bot_client_id = os.getenv("DISCORD_BOT_CLIENT_ID") or os.getenv("DISCORD_CLIENT_ID")
        if bot_client_id:
            invite_url = "https://discord.com/oauth2/authorize?" + urlencode({
                "client_id": bot_client_id,
                "permissions": "19456",
                "integration_type": "0",
                "scope": "bot applications.commands",
            })
            link_bot_button = Button(
                style=nextcord.ButtonStyle.link,
                label="Link invite",
                url=invite_url,
            )
            self.add_item(link_bot_button)

    @button(label="Infor", style=nextcord.ButtonStyle.primary)
    async def send_message(self, button: Button, interaction: Interaction):
        await interaction.response.defer()
        await interaction.followup.send(''' 
```This is a Discord bot built with Python. ReadRSS bot brings RSS feeds 
to your Discord server. Receive notifications from news sources 
including Youtube and much more. 
        ```''')