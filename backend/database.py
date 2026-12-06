from __future__ import annotations

from typing import Any

from .telemetry import utc_today_key


def compute_recommended_level(elo: int) -> str:
    if elo < 1100:
        return "beginner"
    if elo < 1750:
        return "intermediate"
    if elo < 2150:
        return "advanced"
    return "expert"


def compute_xp_level(xp: int) -> int:
    return max(1, (max(0, xp) // 150) + 1)


def default_daily_challenge(date_key: str | None = None) -> dict[str, Any]:
    dk = date_key or utc_today_key()
    return {
        "date": dk,
        "title": "?????? ???: ???????? 3 ????????????? ?????? ??? ?????????? ??????",
        "target": 3,
        "progress": 0,
        "completed": False,
        "reward_xp": 80,
    }


from .db.ai_usage_repo import AiUsageRepoMixin
from .db.games_repo import GamesRepoMixin
from .db.schema import DatabaseBase
from .db.users_repo import UsersRepoMixin


class Database(UsersRepoMixin, GamesRepoMixin, AiUsageRepoMixin, DatabaseBase):
    pass


db = Database()
