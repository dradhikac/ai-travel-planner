"""SQLAlchemy model for user-owned travel planning trips."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.types import (
    ALLOWED_CURRENCY_SQL,
    ALLOWED_PACE_SQL,
    ALLOWED_TRIP_STATUS_SQL,
    JSONB_TYPE,
)


class Trip(Base):
    """User-owned trip planning record with soft-delete support."""

    __tablename__ = "trips"
    __table_args__ = (
        sa.CheckConstraint(
            "title IS NULL OR length(title) <= 120",
            name="ck_trips_title_length",
        ),
        sa.CheckConstraint(
            "length(origin) >= 1 AND length(origin) <= 100",
            name="ck_trips_origin_length",
        ),
        sa.CheckConstraint(
            "length(destination) >= 1 AND length(destination) <= 100",
            name="ck_trips_destination_length",
        ),
        sa.CheckConstraint(
            "end_date >= start_date",
            name="ck_trips_date_order",
        ),
        sa.CheckConstraint(
            "party_size >= 1 AND party_size <= 20",
            name="ck_trips_party_size_range",
        ),
        sa.CheckConstraint(
            "budget_amount IS NULL OR budget_amount > 0",
            name="ck_trips_budget_positive",
        ),
        sa.CheckConstraint(
            f"currency IS NULL OR currency IN {ALLOWED_CURRENCY_SQL}",
            name="ck_trips_currency_allowed",
        ),
        sa.CheckConstraint(
            f"pace IN {ALLOWED_PACE_SQL}",
            name="ck_trips_pace_allowed",
        ),
        sa.CheckConstraint(
            f"status IN {ALLOWED_TRIP_STATUS_SQL}",
            name="ck_trips_status_allowed",
        ),
        sa.Index(
            "ix_trips_user_created_active",
            "user_id",
            sa.desc("created_at"),
            postgresql_where=sa.text("deleted_at IS NULL"),
            sqlite_where=sa.text("deleted_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    title: Mapped[str | None] = mapped_column(
        sa.String(120),
        nullable=True,
    )
    origin: Mapped[str] = mapped_column(
        sa.String(100),
        nullable=False,
    )
    destination: Mapped[str] = mapped_column(
        sa.String(100),
        nullable=False,
    )
    start_date: Mapped[date] = mapped_column(
        sa.Date(),
        nullable=False,
    )
    end_date: Mapped[date] = mapped_column(
        sa.Date(),
        nullable=False,
    )
    party_size: Mapped[int] = mapped_column(
        sa.Integer(),
        nullable=False,
        server_default=sa.text("1"),
        default=1,
    )
    budget_amount: Mapped[Decimal | None] = mapped_column(
        sa.Numeric(12, 2),
        nullable=True,
    )
    currency: Mapped[str | None] = mapped_column(
        sa.String(3),
        nullable=True,
    )
    pace: Mapped[str] = mapped_column(
        sa.String(16),
        nullable=False,
        server_default="balanced",
        default="balanced",
    )
    interests: Mapped[list[str]] = mapped_column(
        JSONB_TYPE,
        nullable=False,
        server_default=sa.text("'[]'"),
        default=list,
    )
    request_payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB_TYPE,
        nullable=False,
        server_default=sa.text("'{}'"),
        default=dict,
    )
    status: Mapped[str] = mapped_column(
        sa.String(16),
        nullable=False,
        server_default="active",
        default="active",
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        sa.DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
        default=lambda: datetime.now(UTC),
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    user = relationship("User", back_populates="trips")
    itineraries = relationship(
        "ItineraryVersion",
        back_populates="trip",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    messages = relationship(
        "TripMessage",
        back_populates="trip",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    tool_runs = relationship(
        "ToolRunMetadata",
        back_populates="trip",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return (
            f"<Trip id={self.id} destination={self.destination!r} "
            f"status={self.status!r}>"
        )
