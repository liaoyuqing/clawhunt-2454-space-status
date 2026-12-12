"""Space domain: units (whole-room products) -> stations (workstations), leases, reservations."""
from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, SiteScopedMixin, TimestampMixin

# kind=floor  -> a workstation area; kind=office/suite -> rented as a whole room
UNIT_KINDS = ("office", "suite", "floor")


class SpaceUnit(IdMixin, SiteScopedMixin, TimestampMixin, Base):
    __tablename__ = "space_unit"
    __table_args__ = (
        CheckConstraint("kind IN ('office', 'suite', 'floor')", name="kind"),
        Index("ix_space_unit_site_kind", "site_id", "kind"),
    )

    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    floor_no: Mapped[int] = mapped_column(nullable=False)
    product_type: Mapped[str] = mapped_column(String(32), nullable=False)
    rentable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    total_price_cents: Mapped[int | None] = mapped_column(nullable=True)


class Space(IdMixin, SiteScopedMixin, TimestampMixin, Base):
    __tablename__ = "space"
    __table_args__ = (
        Index("ix_space_site_unit", "site_id", "unit_id"),
        Index("ix_space_site_rentable", "site_id", "rentable"),
    )

    unit_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("space_unit.id"), nullable=False)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    floor_no: Mapped[int] = mapped_column(nullable=False)
    product_type: Mapped[str] = mapped_column(String(32), nullable=False)
    rentable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    list_price_cents: Mapped[int] = mapped_column(nullable=False, default=0)


class Lease(IdMixin, SiteScopedMixin, TimestampMixin, Base):
    __tablename__ = "lease"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'ended', 'cancelled')", name="status"),
        CheckConstraint("end_date > start_date", name="date_order"),
        Index("ix_lease_site_space_status", "site_id", "space_id", "status"),
        Index("ix_lease_site_status_start", "site_id", "status", "start_date"),
    )

    space_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("space.id"), nullable=False)
    unit_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("space_unit.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    monthly_rent_cents: Mapped[int] = mapped_column(nullable=False, default=0)


class Reservation(IdMixin, SiteScopedMixin, TimestampMixin, Base):
    __tablename__ = "reservation"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'expired', 'cancelled', 'converted')", name="status"),
        Index("ix_reservation_site_space_status", "site_id", "space_id", "status"),
        Index("ix_reservation_site_status_expires", "site_id", "status", "expires_at"),
    )

    space_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("space.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    # timestamptz: compared against the injected "now" clock, never against server time
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
