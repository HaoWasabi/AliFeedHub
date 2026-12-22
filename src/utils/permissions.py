"""Single authorization rule for changing feeds, shared by the bot and the dashboard.

A user may add, disable or delete feeds of a server only if they are the
server owner or have the Administrator or Manage Server permission there.
The target channel must belong to the server the request is made for.
"""
from typing import Optional

ADMINISTRATOR = 0x8
MANAGE_GUILD = 0x20
FEED_MANAGER_PERMISSIONS = ADMINISTRATOR | MANAGE_GUILD

NOT_IN_SERVER = "This command can only be used inside a server."
MISSING_PERMISSION = "You need the Manage Server permission in this server to manage feeds."
WRONG_CHANNEL = "The target channel must be a text channel in this server."


def can_manage_feeds_from_bits(permissions, owner: bool = False) -> bool:
    """Dashboard: decide from the `permissions` / `owner` fields of /users/@me/guilds."""
    if owner:
        return True
    try:
        bits = int(permissions or 0)
    except (TypeError, ValueError):
        return False
    return bool(bits & FEED_MANAGER_PERMISSIONS)


def _member_of(guild, user):
    """Resolve `user` to a Member of `guild` (a plain User has no guild permissions)."""
    if user is None or guild is None:
        return None
    member_guild = getattr(user, "guild", None)
    if member_guild is not None and getattr(member_guild, "id", None) == guild.id:
        return user
    getter = getattr(guild, "get_member", None)
    return getter(user.id) if getter else None


def can_manage_feeds(guild, user) -> bool:
    """Bot: owner, Administrator or Manage Server in `guild`."""
    member = _member_of(guild, user)
    if member is None:
        return False
    if getattr(guild, "owner_id", None) == member.id:
        return True
    perms = getattr(member, "guild_permissions", None)
    return bool(perms and (getattr(perms, "administrator", False) or getattr(perms, "manage_guild", False)))


def feed_change_denial(guild, user, channel) -> Optional[str]:
    """Return why a feed change must be refused, or None when it is allowed.

    `guild` is the server where the command was invoked (None in DMs);
    `channel` is the channel whose feeds would change.
    """
    if guild is None:
        return NOT_IN_SERVER
    if not can_manage_feeds(guild, user):
        return MISSING_PERMISSION
    import nextcord  # local import: the web process does not need the bot library

    # TextChannel covers announcement (news) channels too.
    if not isinstance(channel, nextcord.TextChannel):
        return WRONG_CHANNEL
    if getattr(channel.guild, "id", None) != guild.id:
        return WRONG_CHANNEL
    return None
