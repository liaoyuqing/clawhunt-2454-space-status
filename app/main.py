from __future__ import annotations

import os
from datetime import datetime, timezone

from fastapi import FastAPI

from app.api.deps import system_clock
from app.api.routes import router
from app.core.config import Settings


def create_app(settings: Settings | None = None, clock=None) -> FastAPI:
    app = FastAPI(title="Member space - room status service", version="1.0.0")
    app.state.settings = settings or Settings.from_env()
    app.state.clock = clock or system_clock
    app.include_router(router)

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok", "utc": datetime.now(timezone.utc).isoformat()}

    return app


def build() -> FastAPI:
    return create_app()


app = build() if os.environ.get("DATABASE_URL") else FastAPI(title="room status (unconfigured)")


if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    uvicorn.run(build(), host=os.environ.get("APP_HOST", "0.0.0.0"), port=int(os.environ.get("APP_PORT", "8000")))
