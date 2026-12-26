import logging
import asyncio
import os
import time
from typing import List, Optional, Tuple
import nextcord
from nextcord.ext import commands, tasks
from dto.channel_dto import ChannelDTO
from dto.server_dto import ServerDTO
from bll.channel_bll import ChannelBLL
from bll.server_bll import ServerBLL
from bll.feed_bll import FeedBLL
from bll.quota_bll import QuotaBLL
from bll.entry_bll import EntryBLL
from bll.legacy_plan_bll import LegacyPlanBLL, format_reminder_en
from bll.plan_bll import PlanBLL
from gui.embed_feed import EmbedFeed
from dto.entry_dto import EntryDTO
from dto.feed_dto import FeedDTO
from utils.commands_cog import CommandsCog
from utils.handle_rss import FeedFetchError, TransientFeedFetchError, read_rss_entries

logger = logging.getLogger("Events")
FEED_FETCH_ATTEMPTS = 3
FEED_FAILURE_ALERT_AFTER_SECONDS = 24 * 60 * 60
# Messages sent per feed per 60-second cycle. A larger backlog (e.g. after an
# outage) is delivered oldest-first over the following cycles.
FEED_MAX_SEND_PER_CYCLE = max(1, int(os.getenv("FEED_MAX_SEND_PER_CYCLE", "10")))
HEARTBEAT_FILE = os.getenv("HEARTBEAT_FILE", "")


def _write_heartbeat() -> None:
    """Touch a file after each poll cycle so a container health check can see progress."""
    if not HEARTBEAT_FILE:
        return
    try:
        with open(HEARTBEAT_FILE, "w", encoding="utf-8") as handle:
            handle.write(str(int(time.time())))
    except OSError:
        logger.exception("Could not write heartbeat file %s", HEARTBEAT_FILE)


def _limit_backlog(entries_to_deliver: List[EntryDTO], feed_url: str) -> List[EntryDTO]:
    """Keep the oldest FEED_MAX_SEND_PER_CYCLE entries (list is newest-first)."""
    if len(entries_to_deliver) <= FEED_MAX_SEND_PER_CYCLE:
        return entries_to_deliver
    logger.warning(
        "Feed %s has a backlog of %s entries; delivering the oldest %s this cycle",
        feed_url,
        len(entries_to_deliver),
        FEED_MAX_SEND_PER_CYCLE,
    )
    return entries_to_deliver[-FEED_MAX_SEND_PER_CYCLE:]


async def _read_feed_with_retry(
    rss_link: str,
) -> Tuple[FeedDTO, List[EntryDTO]]:
    for attempt in range(FEED_FETCH_ATTEMPTS):
        try:
            return await asyncio.to_thread(read_rss_entries, rss_link, limit=None)
        except TransientFeedFetchError as exc:
            if attempt == FEED_FETCH_ATTEMPTS - 1:
                raise
            delay = 2 ** attempt
            logger.warning(
                "Transient feed failure; retrying %s/%s in %s seconds for %s: %s",
                attempt + 1,
                FEED_FETCH_ATTEMPTS,
                delay,
                rss_link,
                exc,
            )
            await asyncio.sleep(delay)
    raise RuntimeError("Feed retry loop exited without a result")


def _select_entries_to_deliver(
    entries: List[EntryDTO],
    statuses: List[Optional[str]],
    has_history: bool,
) -> List[EntryDTO]:
    sent_index = next(
        (index for index, status in enumerate(statuses) if status == "sent"),
        None,
    )
    pending_indexes = {
        index for index, status in enumerate(statuses) if status == "pending"
    }

    if sent_index is not None:
        selected_indexes = set(range(sent_index)) | pending_indexes
    elif pending_indexes:
        selected_indexes = set(range(max(pending_indexes) + 1))
    elif has_history:
        selected_indexes = set(range(len(entries)))
    else:
        selected_indexes = {0} if entries else set()

    return [entries[index] for index in sorted(selected_indexes)]


def _feed_is_due(feed: FeedDTO, interval: int) -> bool:
    """Apply the plan's update interval, counted from the feed's first delivery.

    Before the first post is sent the feed is checked every cycle. Afterwards it
    is checked at most once per `interval` seconds (0 = every cycle).
    """
    first_sent = feed.get_first_sent_time()
    if interval <= 0 or first_sent is None:
        return True
    last_fetch = feed.get_last_fetch_time() or first_sent
    if time.time() - last_fetch < interval:
        return False
    FeedBLL().touch_feed_fetch(feed.get_link_atom_feed(), feed.get_channel_id())
    return True


LEGACY_REMINDER_CHECK_SECONDS = 3600


class Events(CommandsCog):
    def __init__(self, bot: commands.Bot):
        super().__init__(bot)
        self._last_reminder_check = 0.0

    # ---------------- Legacy plan reminders ---------------- #
    async def send_legacy_reminders(self):
        """DM the payer of each legacy grant 30, 7 and 1 day(s) before it ends."""
        if time.time() - self._last_reminder_check < LEGACY_REMINDER_CHECK_SECONDS:
            return
        self._last_reminder_check = time.time()
        legacy = LegacyPlanBLL()
        for reminder in legacy.due_reminders():
            if not legacy.claim_reminder(reminder):
                continue
            if not reminder.get("recipient"):
                legacy.finish_reminder(reminder, "no_recipient")
                continue
            guild = self.bot.get_guild(int(reminder["server_id"])) if reminder["server_id"].isdigit() else None
            plan = PlanBLL().get_plan(reminder["plan_code"])
            message = format_reminder_en(
                reminder, guild.name if guild else reminder["server_id"],
                plan.name if plan else reminder["plan_code"],
            )
            try:
                user = self.bot.get_user(int(reminder["recipient"])) or \
                    await self.bot.fetch_user(int(reminder["recipient"]))
                await user.send(message)
                legacy.finish_reminder(reminder, "sent")
            except (nextcord.HTTPException, ValueError):
                # DMs closed or user gone: the billing page still shows the deadline.
                logger.warning("Could not send legacy reminder for server %s", reminder["server_id"])
                legacy.finish_reminder(reminder, "failed")

    # ---------------- Guilds ---------------- #
    async def load_guilds(self):
        """Cập nhật server & channel trong DB dựa vào guilds hiện có."""
        try:
            guilds = self.bot.guilds
            channel_bll = ChannelBLL()
            server_bll = ServerBLL()
            list_channel = channel_bll.get_all_channel()
            list_server = server_bll.get_all_server()

            for guild in guilds:
                server_dto = ServerDTO(str(guild.id), str(guild.name))

                # Insert or update server
                matching_server = next((s for s in list_server if s.get_server_id() == server_dto.get_server_id()), None)
                if not matching_server:
                    server_bll.insert_server(server_dto)
                elif matching_server.get_server_name() != server_dto.get_server_name():
                    server_bll.update_server(server_dto)

                # Handle each channel
                for channel in guild.channels:
                    channel_dto = ChannelDTO(str(channel.id), str(guild.id), channel.name)
                    matching_channel = next((ch for ch in list_channel if ch.get_channel_id() == channel_dto.get_channel_id()), None)

                    if matching_channel and matching_channel.get_channel_name() != channel_dto.get_channel_name():
                        channel_bll.update_channel(channel_dto)

        except Exception:
            logger.exception("Unexpected error loading guilds")

    # ---------------- Feed Helpers ---------------- #
    async def _process_feed_and_send(self, feed, entry_bll: EntryBLL, target, id_server: str):
        """Đọc RSS feed và gửi embed đến target (channel hoặc user)."""
        try:
            feed_url = feed.get_link_atom_feed()
            channel_id = str(target.id)
            try:
                feed_data = await _read_feed_with_retry(feed_url)
            except FeedFetchError as exc:
                state = FeedBLL().record_feed_failure(feed_url, channel_id, str(exc))
                failure_since, last_error, alert_sent = state
                logger.error("Feed unavailable: %s (%s)", feed_url, exc)
                if (
                    not alert_sent
                    and time.time() - failure_since >= FEED_FAILURE_ALERT_AFTER_SECONDS
                ):
                    try:
                        await target.send(
                            f"⚠️ Feed **{feed.get_title_feed()}** has been unavailable "
                            f"for at least 24 hours. Last error: {last_error[:300]}"
                        )
                    except nextcord.HTTPException:
                        logger.exception("Could not send prolonged feed failure alert for %s", feed_url)
                    else:
                        FeedBLL().mark_feed_failure_alerted(feed_url, channel_id)
                        logger.error("Feed has been unavailable for at least 24 hours: %s", feed_url)
                return

            FeedBLL().clear_feed_failure(feed_url, channel_id)
            feed_dto, entries = feed_data
            if not entries:
                return

            parsed_feed_id = feed_dto.get_link_atom_feed()
            if not entry_bll.normalize_entries_feed_link(
                parsed_feed_id, feed_url, channel_id
            ):
                logger.error("Could not normalize stored entry feed IDs for %s", feed_url)
                return
            for entry in entries:
                entry.set_link_atom_entry(feed_url)

            statuses = [
                entry_bll.get_entry_delivery_status(entry, channel_id)
                for entry in entries
            ]
            has_history = entry_bll.has_entries_by_feed(
                feed_url, channel_id
            )
            send_latest_on_reactivation = (
                feed.get_send_latest_on_reactivation()
            )
            if send_latest_on_reactivation:
                entries_to_deliver = entries[:1]
            else:
                entries_to_deliver = _limit_backlog(
                    _select_entries_to_deliver(entries, statuses, has_history),
                    feed_url,
                )

            for entry_dto in reversed(entries_to_deliver):
                entry_dto.set_channel_id(channel_id)
                delivery_status = entry_bll.get_entry_delivery_status(
                    entry_dto, channel_id
                )
                if send_latest_on_reactivation and delivery_status == "sent":
                    if entry_bll.prepare_entry_for_redelivery(entry_dto, channel_id):
                        delivery_status = "pending"
                    else:
                        delivery_status = entry_bll.get_entry_delivery_status(
                            entry_dto, channel_id
                        )
                        if delivery_status == "sent":
                            logger.error(
                                "Could not reset latest entry for reactivated feed %s",
                                feed_url,
                            )
                            return
                if delivery_status is None:
                    entry_bll.insert_entry(entry_dto)
                    delivery_status = entry_bll.get_entry_delivery_status(
                        entry_dto, channel_id
                    )
                if delivery_status != "pending":
                    continue

                if send_latest_on_reactivation:
                    if not FeedBLL().clear_reactivation_flag(
                        feed_url, channel_id
                    ):
                        logger.error(
                            "Could not clear reactivation flag for feed %s",
                            feed_url,
                        )
                        return
                    send_latest_on_reactivation = False

                embed = EmbedFeed(
                    id_server=id_server,
                    feed_dto=feed_dto,
                    entry_dto=entry_dto,
                )
                await target.send(embed=embed)
                if not entry_bll.mark_entry_sent(entry_dto, channel_id):
                    logger.error(
                        "Entry was sent but its delivery status remains pending: %s",
                        entry_dto.get_entry_key(),
                    )
                    continue

                entry_dto.set_delivery_status("sent")
                FeedBLL().mark_feed_sent(feed_url, channel_id)
                logger.info(
                    "Sent feed entry %s to %s (%s)",
                    entry_dto.get_entry_key(),
                    getattr(target, "name", "DM"),
                    target.id,
                )

        except Exception:
            logger.exception("Unexpected error processing feed %s", feed.get_link_atom_feed())

    async def load_dm_feed(self, list_feed, user_id: int):
        """Load và gửi feed đến user qua DM."""
        entry_bll = EntryBLL()
        try:
            user = await self.bot.fetch_user(user_id)
            for feed in list_feed:
                await self._process_feed_and_send(feed, entry_bll, user, id_server=str(user.id))
        except Exception:
            logger.exception("Unexpected error fetching user for DM %s", user_id)

    async def load_server_feed(self, list_feed, channel):
        """Load và gửi feed đến channel trong server."""
        entry_bll = EntryBLL()
        try:
            server_id = str(channel.guild.id)
            interval = QuotaBLL().update_interval_for_server(server_id)
            for feed in list_feed:
                if not _feed_is_due(feed, interval):
                    continue
                await self._process_feed_and_send(feed, entry_bll, channel, id_server=server_id)
        except Exception:
            logger.exception("Unexpected error processing server channel %s", channel.id)

    async def load_list_feed(self):
        """Lấy danh sách feed từ DB và gửi đến các channel/DM tương ứng."""
        try:
            channel_bll = ChannelBLL()
            feed_bll = FeedBLL()
            list_channel = channel_bll.get_all_channel()

            for channel in list_channel:
                channel_id = channel.get_channel_id()
                target_channel = self.bot.get_channel(int(channel_id))
                list_feed = feed_bll.get_all_feed_by_channel_id(channel_id)

                if not list_feed:
                    continue

                if target_channel:  # Server channel
                    await self.load_server_feed(list_feed, target_channel)
                else:  # DM channel
                    await self.load_dm_feed(list_feed, int(channel_id))

        except Exception:
            logger.exception("Unexpected error loading feed list")

    # ---------------- Background Task ---------------- #
    @tasks.loop(seconds=60)
    async def push_noti(self):
        logger.debug("⏳ Running background task push_noti")
        await self.load_guilds()
        await self.load_list_feed()
        try:
            await self.send_legacy_reminders()
        except Exception:
            logger.exception("Unexpected error sending legacy plan reminders")
        _write_heartbeat()

    @push_noti.before_loop
    async def before_push_noti(self):
        await self.bot.wait_until_ready()
        logger.info("push_noti loop is starting...")

    # ---------------- Events ---------------- #
    @commands.Cog.listener()
    async def on_ready(self):
        logger.info(f"🤖 Bot {self.bot.user} is ready")
        logger.info("Commands: %s", [c.name for c in self.bot.commands])
        logger.info("Slash Commands: %s", [c.name for c in self.bot.get_application_commands()])

        await self.bot.sync_all_application_commands()
        logger.info("✅ Slash commands synced.")

        if not self.push_noti.is_running():
            self.push_noti.start()

async def setup(bot: commands.Bot):
    try:
        await bot.add_cog(Events(bot))
    except TypeError:
        # Fallback for older nextcord versions
        bot.add_cog(Events(bot))
