"""SQLAlchemy model for trip conversation messages."""

import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.types import ALLOWED_MESSAGE_ROLE_SQL

MAX_TRIP_MESSAGE_CONTENT_LENGTH = 8000


class TripMessage(Base):
    """Conversational turn linked to a Trip (`user` or `assistant`).

    Privacy / Retention Note: Contents represent user free text and assistant
    planning replies; persist minimal content bounded to 8000 characters.
    """

    __tablename__ = "trip_messages"
    __table_args__ = (
        sa.CheckConstraint(
            f"role IN {ALLOWED_MESSAGE_ROLE_SQL}",
            name="ck_trip_messages_role_allowed",
        ),
        sa.CheckConstraint(
            (
                "length(content) >= 1 AND "
                f"length(content) <= {MAX_TRIP_MESSAGE_CONTENT_LENGTH}"
            ),
            name="ck_trip_messages_content_length",
        ),
        sa.CheckConstraint(
            "request_id IS NULL OR length(request_id) <= 64",
            name="ck_trip_messages_request_id_length",
        ),
        sa.Index(
            "ix_trip_messages_trip_created",
            "trip_id",
            "created_at",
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
    role: Mapped[str] = mapped_column(
        sa.String(16),
        nullable=False,
    )
    content: Mapped[str] = mapped_column(
        sa.Text(),
        nullable=False,
    )
    request_id: Mapped[str | None] = mapped_column(
        sa.String(64),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
        default=lambda: datetime.now(UTC),
    )

    trip = relationship("Trip", back_populates="messages")

    def __repr__(self) -> str:
        return f"<TripMessage id={self.id} trip_id={self.trip_id} role={self.role!r}>"
