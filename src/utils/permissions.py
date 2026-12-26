"""Single authorization rule for changing feeds, shared by the bot and the dashboard.

A user may add, disable or delete feeds of a server only if they are the
server owner, have the Administrator or Manage Server permission there (a role
can grant these), hold a role the server configured as "feed manager", or were
granted feed management in that server directly.
The target channel must belong to the server the request is made for.
"""
from typing import Optional

ADMINISTRATOR = 0x8
MANAGE_GUILD = 0x20
FEED_MANAGER_PERMISSIONS = ADMINISTRATOR | MANAGE_GUILD

NOT_IN_SERVER = "This command can only be used inside a server."
MISSING_PERMISSION = "You need the Manage Server permission or a feed manager role in this server to manage feeds."
WRONG_CHANNEL = "The target channel must be a text channel in this server."


LEVEL_OWNER = "owner"
LEVEL_ADMIN = "admin"
LEVEL_FEED_MANAGER = "feed_manager"


def access_level_from_bits(permissions, owner: bool = False):
    """Dashboard: LEVEL_OWNER, LEVEL_ADMIN or None from /users/@me/guilds fields."""
    if owner:
        return LEVEL_OWNER
    try:
        bits = int(permissions or 0)
    except (TypeError, ValueError):
        return None
    return LEVEL_ADMIN if bits & FEED_MANAGER_PERMISSIONS else None


BILLING_LEVELS = (LEVEL_OWNER, LEVEL_ADMIN, LEVEL_FEED_MANAGER)


def can_manage_billing(level) -> bool:
    """Anyone who can manage the server's feeds may subscribe, change or cancel its plan.

    Single place to tighten the rule (e.g. owner only) if the policy changes.
    """
    return level in BILLING_LEVELS


def can_manage_feeds_from_bits(permissions, owner: bool = False) -> bool:
    """Dashboard: decide from the `permissions` / `owner` fields of /users/@me/guilds."""
    return access_level_from_bits(permissions, owner) is not None


def has_feed_role(guild_id, role_ids) -> bool:
    """True when one of `role_ids` is a feed-manager role configured for the server."""
    from bll.server_bll import ServerBLL  # local import: keeps this module light
    configured = set(ServerBLL().get_feed_roles(str(guild_id)))
    return bool(configured and configured & {str(r) for r in role_ids or ()})


def is_feed_user(guild_id, user_id) -> bool:
    """True when the user was granted feed management in the server directly."""
    from bll.server_bll import ServerBLL
    return str(user_id) in set(ServerBLL().get_feed_users(str(guild_id)))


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
    if perms and (getattr(perms, "administrator", False) or getattr(perms, "manage_guild", False)):
        return True
    if is_feed_user(guild.id, member.id):
        return True
    roles = getattr(member, "roles", None) or []
    return has_feed_role(guild.id, [getattr(role, "id", role) for role in roles])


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
