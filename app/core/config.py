"""Runtime configuration. Every value comes from environment variables only."""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str
    db_schema: str
    # The 30-day expiry window; the requirement fixes it, the column lets ops re-tune.
    expiring_window_days: int = 30

    @classmethod
    def from_env(cls) -> "Settings":
        url = os.environ.get("DATABASE_URL", "")
        if not url:
            raise RuntimeError("DATABASE_URL is not set")
        return cls(
            database_url=url,
            db_schema=os.environ.get("DB_SCHEMA", "public"),
            expiring_window_days=int(os.environ.get("EXPIRING_WINDOW_DAYS", "30")),
        )
