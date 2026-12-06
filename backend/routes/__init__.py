from .admin_routes import handle_admin_routes
from .auth_routes import handle_auth_routes
from .coach_routes import handle_coach_routes
from .game_routes import handle_game_routes
from .stats_routes import handle_stats_routes

__all__ = ["handle_admin_routes", "handle_auth_routes", "handle_coach_routes", "handle_game_routes", "handle_stats_routes"]
