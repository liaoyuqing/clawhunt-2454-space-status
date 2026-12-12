"""Shared scaffolding: the platform column contract every business table carries.

id(UUID), org_id, site_id, created_at, created_by, updated_at, deleted_at (soft delete).

IDs are generated in Python (not by the database) because services and tests
need an id before the first flush, e.g. to build workstation rows that point at
a brand new unit inside one transaction.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, Index, MetaData, Uuid, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, declared_attr

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class SiteScopedMixin:
    """Adds the per-site index with a table-specific name (no duplicate indexes)."""

    @declared_attr.directive
    def __table_args__(cls):  # noqa: N805
        return (Index(f"ix_{cls.__tablename__}_site_id", "site_id"),)


class TimestampMixin:
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    # ix_<table>_site_id is the single most used access path (every report is scoped
    # by site), so it is declared here instead of with index=True.
    site_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    created_by: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class IdMixin:
    """UUID primary key generated client-side before flush."""

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)

