from datetime import date, timedelta

from bll.singleton import Singleton
from dal.channel_dal import ChannelDAL
from dal.entry_dal import EntryDAL
from dal.feed_dal import FeedDAL
from dal.plan_dal import PlanDAL
from dal.server_dal import ServerDAL
from dal.promotion_dal import PromotionDAL
from dal.stats_dal import StatsDAL
from dal.server_subscription_dal import ServerSubscriptionDAL
from dal.user_dal import UserDAL
from dto.promotion_dto import PromotionDTO

CHART_COLORS = ["#a78bfa", "#70a7ff", "#6ee7b7", "#f0c77e", "#f87171", "#94a3b8"]


def _daily_series(counts: dict, days: int, today: date) -> list:
    series = []
    for offset in range(days - 1, -1, -1):
        day = today - timedelta(days=offset)
        key = day.isoformat()
        series.append({"date": key, "label": day.strftime("%d/%m"), "value": counts.get(key, 0)})
    peak = max((point["value"] for point in series), default=0)
    for point in series:
        point["percent"] = round(point["value"] * 100 / peak) if peak else 0
    return series


class StatsBLL(Singleton):
    def __init__(self):
        if not hasattr(self, "_initialized"):
            # Make sure every source table exists before querying it.
            for dal in (UserDAL, ServerDAL, ServerSubscriptionDAL, PlanDAL, PromotionDAL,
                        ChannelDAL, FeedDAL, EntryDAL):
                dal()
            self.__dal = StatsDAL()
            self._initialized = True

    def get_dashboard(self, days: int = 14, today: date | None = None) -> dict:
        today = today or date.today()
        since = (today - timedelta(days=days - 1)).isoformat()

        logins = _daily_series(
            self.__dal.count_per_day("tbl_login_history", "login_time", since), days, today)
        new_users = _daily_series(
            self.__dal.count_per_day("tbl_user", "created_time", since), days, today)
        entries = _daily_series(
            self.__dal.count_per_day("tbl_entry", "created_time", since), days, today)

        return {
            "days": days,
            "totals": self.__dal.get_totals(),
            "logins": logins,
            "logins_total": sum(p["value"] for p in logins),
            "new_users_total": sum(p["value"] for p in new_users),
            "entries": entries,
            "entries_total": sum(p["value"] for p in entries),
            "plans": self._plan_distribution(),
            "promotions": self._promotion_periods(today),
        }

    def _plan_distribution(self) -> dict:
        # Vietnamese status notes double as translation keys in the template.
        status_labels = {
            "active": "", "pending": "chờ duyệt", "past_due": "thanh toán lỗi",
            "suspended": "tạm ngưng", "cancelled": "đã hủy", "expired": "hết hạn",
        }
        totals = {}
        for plan_code, name, status, count in self.__dal.subscriptions_by_plan():
            key = (name, status_labels.get(status, status))
            totals[key] = totals.get(key, 0) + count
        total = sum(totals.values())
        slices, start = [], 0.0
        for index, ((name, note), count) in enumerate(sorted(totals.items(), key=lambda i: -i[1])):
            share = count * 100 / total if total else 0
            slices.append({
                "label": f"{name} ({note})" if note else name,
                "name": name,
                "status": note,
                "value": count,
                "percent": round(share, 1),
                "color": CHART_COLORS[index % len(CHART_COLORS)],
                "start": round(start, 2),
                "end": round(start + share, 2),
            })
            start += share
        gradient = ", ".join(f"{s['color']} {s['start']}% {s['end']}%" for s in slices)
        return {"total": total, "slices": slices, "gradient": gradient}

    def _promotion_periods(self, today: date) -> list:
        counts = {"running": 0, "upcoming": 0, "expired": 0}
        for start, end in self.__dal.promotion_dates():
            promo = PromotionDTO("", "", start_date=start or "", end_date=end or "")
            counts[promo.period_status(today.isoformat())] += 1
        labels = {"running": "Đang diễn ra", "upcoming": "Sắp diễn ra", "expired": "Hết hạn"}
        colors = {"running": "#6ee7b7", "upcoming": "#f0c77e", "expired": "#94a3b8"}
        peak = max(counts.values()) or 1
        return [
            {"label": labels[key], "value": value, "color": colors[key],
             "percent": round(value * 100 / peak)}
            for key, value in counts.items()
        ]
