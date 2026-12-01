"""SQLAlchemy model for user travel preferences."""

import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.types import (
    ALLOWED_CURRENCY_SQL,
    ALLOWED_PACE_SQL,
    ALLOWED_UNITS_SQL,
    JSONB_TYPE,
)


class UserPreference(Base):
    """Per-user planning preferences (currency, pace, interests, units).

    Stores only planning preferences explicitly consumed by the application.
    """

    __tablename__ = "user_preferences"
    __table_args__ = (
        sa.CheckConstraint(
            f"default_currency IS NULL OR default_currency IN {ALLOWED_CURRENCY_SQL}",
            name="ck_user_preferences_default_currency",
        ),
        sa.CheckConstraint(
            f"default_pace IN {ALLOWED_PACE_SQL}",
            name="ck_user_preferences_default_pace",
        ),
        sa.CheckConstraint(
            f"units IN {ALLOWED_UNITS_SQL}",
            name="ck_user_preferences_units",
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
        unique=True,
        nullable=False,
    )
    default_currency: Mapped[str | None] = mapped_column(
        sa.String(3),
        nullable=True,
    )
    default_pace: Mapped[str] = mapped_column(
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
    units: Mapped[str] = mapped_column(
        sa.String(16),
        nullable=False,
        server_default="metric",
        default="metric",
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    user = relationship("User", back_populates="preferences")

    def __repr__(self) -> str:
        return (
            f"<UserPreference id={self.id} user_id={self.user_id} units={self.units!r}>"
        )
