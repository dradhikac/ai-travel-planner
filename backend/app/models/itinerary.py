"""SQLAlchemy model for immutable itinerary version snapshots (`itineraries`)."""

import uuid
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.types import ALLOWED_CREATED_BY_SQL, JSONB_TYPE


class ItineraryVersion(Base):
    """Immutable itinerary snapshot stored in the `itineraries` table.

    Design Note: Kept table name `itineraries` per Task 22 consolidation decision.
    Snapshots are append-only by convention (create new version rather than mutating).
    """

    __tablename__ = "itineraries"
    __table_args__ = (
        sa.UniqueConstraint("trip_id", "version", name="uq_itineraries_trip_version"),
        sa.CheckConstraint(
            "version >= 1",
            name="ck_itineraries_version_positive",
        ),
        sa.CheckConstraint(
            "parent_version IS NULL OR parent_version >= 1",
            name="ck_itineraries_parent_version_positive",
        ),
        sa.CheckConstraint(
            f"created_by IN {ALLOWED_CREATED_BY_SQL}",
            name="ck_itineraries_created_by_allowed",
        ),
        sa.CheckConstraint(
            "change_summary IS NULL OR length(change_summary) <= 300",
            name="ck_itineraries_change_summary_length",
        ),
        sa.CheckConstraint(
            "schema_version IN (1, 2)",
            name="ck_itineraries_schema_version_allowed",
        ),
        sa.Index(
            "ix_itineraries_trip_version_desc",
            "trip_id",
            sa.desc("version"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    trip_id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(as_uuid=True),
        sa.ForeignKey("trips.id", ondelete="CASCADE"),
        nullable=False,
    )
    version: Mapped[int] = mapped_column(
        sa.Integer(),
        nullable=False,
    )
    parent_version: Mapped[int | None] = mapped_column(
        sa.Integer(),
        nullable=True,
    )
    created_by: Mapped[str] = mapped_column(
        sa.String(16),
        nullable=False,
        server_default="generator",
        default="generator",
    )
    change_summary: Mapped[str | None] = mapped_column(
        sa.String(300),
        nullable=True,
    )
    schema_version: Mapped[int] = mapped_column(
        sa.Integer(),
        nullable=False,
        server_default=sa.text("2"),
        default=2,
    )
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB_TYPE,
        nullable=False,
    )
    weather_snapshot: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB_TYPE,
        nullable=True,
    )
    sources: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB_TYPE,
        nullable=False,
        server_default=sa.text("'[]'"),
        default=list,
    )
    warnings: Mapped[list[str]] = mapped_column(
        JSONB_TYPE,
        nullable=False,
        server_default=sa.text("'[]'"),
        default=list,
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
        default=lambda: datetime.now(UTC),
    )

    trip = relationship("Trip", back_populates="itineraries")

    def __repr__(self) -> str:
        return (
            f"<ItineraryVersion id={self.id} trip_id={self.trip_id} "
            f"version={self.version} schema_version={self.schema_version}>"
        )
