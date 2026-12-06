from __future__ import annotations

from .db.helpers import compute_recommended_level, compute_xp_level, default_daily_challenge
from .db.ai_usage_repo import AiUsageRepoMixin
from .db.games_repo import GamesRepoMixin
from .db.schema import DatabaseBase
from .db.users_repo import UsersRepoMixin


class Database(UsersRepoMixin, GamesRepoMixin, AiUsageRepoMixin, DatabaseBase):
    pass


db = Database()
