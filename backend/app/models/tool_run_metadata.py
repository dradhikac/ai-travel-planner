"""SQLAlchemy model for sanitized external tool execution telemetry."""

import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.types import ALLOWED_DATA_ORIGIN_SQL, ALLOWED_TOOL_STATUS_SQL


class ToolRunMetadata(Base):
    """Sanitized telemetry record for a single agent tool invocation.

    STRICT SECURITY INVARIANT: Never store tool arguments, response payloads,
    raw provider URLs (with query parameters), API keys, or credentials.
    Only sanitized metadata (`source` provider name, status, timing) is retained.
    """

    __tablename__ = "tool_run_metadata"
    __table_args__ = (
        sa.CheckConstraint(
            "length(request_id) >= 1 AND length(request_id) <= 64",
            name="ck_tool_run_metadata_request_id_length",
        ),
        sa.CheckConstraint(
            "length(tool_name) >= 1 AND length(tool_name) <= 100",
            name="ck_tool_run_metadata_tool_name_length",
        ),
        sa.CheckConstraint(
            f"status IN {ALLOWED_TOOL_STATUS_SQL}",
            name="ck_tool_run_metadata_status_allowed",
        ),
        sa.CheckConstraint(
            "error_code IS NULL OR length(error_code) <= 64",
            name="ck_tool_run_metadata_error_code_length",
        ),
        sa.CheckConstraint(
            "latency_ms IS NULL OR latency_ms >= 0",
            name="ck_tool_run_metadata_latency_non_negative",
        ),
        sa.CheckConstraint(
            "attempts >= 1",
            name="ck_tool_run_metadata_attempts_positive",
        ),
        sa.CheckConstraint(
            "source IS NULL OR length(source) <= 120",
            name="ck_tool_run_metadata_source_length",
        ),
        sa.CheckConstraint(
            f"data_origin IN {ALLOWED_DATA_ORIGIN_SQL}",
            name="ck_tool_run_metadata_data_origin_allowed",
        ),
        sa.Index("ix_tool_run_metadata_request_id", "request_id"),
        sa.Index("ix_tool_run_metadata_trip_id", "trip_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    trip_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.Uuid(as_uuid=True),
        sa.ForeignKey("trips.id", ondelete="SET NULL"),
        nullable=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    request_id: Mapped[str] = mapped_column(
        sa.String(64),
        nullable=False,
    )
    tool_name: Mapped[str] = mapped_column(
        sa.String(100),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        sa.String(24),
        nullable=False,
    )
    error_code: Mapped[str | None] = mapped_column(
        sa.String(64),
        nullable=True,
    )
    latency_ms: Mapped[int | None] = mapped_column(
        sa.Integer(),
        nullable=True,
    )
    attempts: Mapped[int] = mapped_column(
        sa.Integer(),
        nullable=False,
        server_default=sa.text("1"),
        default=1,
    )
    source: Mapped[str | None] = mapped_column(
        sa.String(120),
        nullable=True,
    )
    data_origin: Mapped[str] = mapped_column(
        sa.String(16),
        nullable=False,
        server_default="none",
        default="none",
    )
    fetched_at: Mapped[datetime | None] = mapped_column(
        sa.DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
        default=lambda: datetime.now(UTC),
    )

    trip = relationship("Trip", back_populates="tool_runs")
    user = relationship("User", back_populates="tool_runs")

    def __repr__(self) -> str:
        return (
            f"<ToolRunMetadata id={self.id} tool_name={self.tool_name!r} "
            f"status={self.status!r}>"
        )
