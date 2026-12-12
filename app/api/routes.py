"""HTTP surface reused by the sales workbench UI and the management cockpit boards."""
from __future__ import annotations

import json
import uuid
from datetime import date
from typing import get_type_hints

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_clock, get_db, get_settings
from app.core.config import Settings
from app.services.status_service import compute_space_status, render_stations

router = APIRouter(prefix="/api/v1/sites", tags=["space-status"])



class SiteStatusQuery(BaseModel):
    site_id: uuid.UUID
    at_date: date


@router.get("/{site_id}/space-status")
def get_space_status(
    site_id: uuid.UUID,
    at_date: date | None = Query(default=None, description="business date; defaults to today"),
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    clock=Depends(get_clock),
    response: Response = None,
) -> dict:
    # JSONResponse instead of a dict return: the station list is rendered straight
    # into bytes (see render_stations), so a 3000-row payload is not copied through
    # several dict layers before it reaches the client.
    payload = compute_space_status(
        session,
        site_id,
        at_date=at_date,
        now=clock(),
        window_days=settings.expiring_window_days,
    )
    return Response(content=_encode(payload), media_type="application/json", headers={"X-Compute-Ms": str(payload["meta"]["compute_ms"])})


@router.post("/space-status")
def post_space_status(
    body: SiteStatusQuery,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    clock=Depends(get_clock),
) -> dict:
    """POST flavour for boards that batch several dates; identical payload."""
    payload = compute_space_status(
        session,
        body.site_id,
        at_date=body.at_date,
        now=clock(),
        window_days=settings.expiring_window_days,
    )
    return Response(content=_encode(payload), media_type="application/json", headers={"X-Compute-Ms": str(payload["meta"]["compute_ms"])})


def _encode(payload: dict) -> str:
    """Serialise once: totals/groups first, then the station rows, without dict copies."""
    render_stations(payload)
    return json.dumps(payload, ensure_ascii=False, default=_json_default, separators=(",", ":"))


def _json_default(value):
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError(f"not JSON serialisable: {type(value)!r}")


# Bind the resolved signatures once, at import time: FastAPI then validates the
# query against the real `date` type instead of re-resolving the string
# annotations later (see the note above).
def _bind_signatures() -> None:
    for endpoint in (get_space_status, post_space_status):
        endpoint.__annotations__ = get_type_hints(endpoint)


_bind_signatures()