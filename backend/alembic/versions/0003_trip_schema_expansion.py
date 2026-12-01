"""0003_trip_schema_expansion

Revision ID: 0003_trip_schema_expansion
Revises: 0002_users_table
Create Date: 2026-12-01 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0003_trip_schema_expansion"
down_revision: str | None = "0002_users_table"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONB_VARIANT = sa.JSON().with_variant(
    postgresql.JSONB(astext_type=sa.Text()),
    "postgresql",
)

ALLOWED_CURRENCY_SQL = (
    "('USD', 'EUR', 'GBP', 'CAD', 'AUD', 'JPY', 'INR', 'CHF', 'NZD', 'SGD')"
)
ALLOWED_PACE_SQL = "('relaxed', 'balanced', 'packed')"
ALLOWED_UNITS_SQL = "('metric', 'imperial')"
ALLOWED_TRIP_STATUS_SQL = "('active', 'archived')"
ALLOWED_CREATED_BY_SQL = "('generator', 'agent', 'user_edit')"
ALLOWED_MESSAGE_ROLE_SQL = "('user', 'assistant')"
ALLOWED_TOOL_STATUS_SQL = (
    "('ok', 'empty', 'error', 'timeout', 'rate_limited', 'skipped')"
)
ALLOWED_DATA_ORIGIN_SQL = "('live', 'mock', 'fallback', 'none')"


def upgrade() -> None:
    """Create preferences, trips, itineraries, messages, and telemetry tables."""
    # 1. user_preferences
    op.create_table(
        "user_preferences",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("default_currency", sa.String(length=3), nullable=True),
        sa.Column(
            "default_pace",
            sa.String(length=16),
            server_default="balanced",
            nullable=False,
        ),
        sa.Column(
            "interests",
            JSONB_VARIANT,
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column(
            "units",
            sa.String(length=16),
            server_default="metric",
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", name="uq_user_preferences_user_id"),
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

    # 2. trips
    op.create_table(
        "trips",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=120), nullable=True),
        sa.Column("origin", sa.String(length=100), nullable=False),
        sa.Column("destination", sa.String(length=100), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column(
            "party_size",
            sa.Integer(),
            server_default=sa.text("1"),
            nullable=False,
        ),
        sa.Column("budget_amount", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=True),
        sa.Column(
            "pace",
            sa.String(length=16),
            server_default="balanced",
            nullable=False,
        ),
        sa.Column(
            "interests",
            JSONB_VARIANT,
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column(
            "request_payload",
            JSONB_VARIANT,
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=16),
            server_default="active",
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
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
    )
    op.create_index(
        "ix_trips_user_created_active",
        "trips",
        ["user_id", sa.text("created_at DESC")],
        unique=False,
        postgresql_where=sa.text("deleted_at IS NULL"),
        sqlite_where=sa.text("deleted_at IS NULL"),
    )

    # 3. itineraries (immutable itinerary version snapshots)
    op.create_table(
        "itineraries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("trip_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("parent_version", sa.Integer(), nullable=True),
        sa.Column(
            "created_by",
            sa.String(length=16),
            server_default="generator",
            nullable=False,
        ),
        sa.Column("change_summary", sa.String(length=300), nullable=True),
        sa.Column(
            "schema_version",
            sa.Integer(),
            server_default=sa.text("2"),
            nullable=False,
        ),
        sa.Column("payload", JSONB_VARIANT, nullable=False),
        sa.Column("weather_snapshot", JSONB_VARIANT, nullable=True),
        sa.Column(
            "sources",
            JSONB_VARIANT,
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column(
            "warnings",
            JSONB_VARIANT,
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["trip_id"],
            ["trips.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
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
    )
    op.create_index(
        "ix_itineraries_trip_version_desc",
        "itineraries",
        ["trip_id", sa.text("version DESC")],
        unique=False,
    )

    # 4. trip_messages
    op.create_table(
        "trip_messages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("trip_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["trip_id"],
            ["trips.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            f"role IN {ALLOWED_MESSAGE_ROLE_SQL}",
            name="ck_trip_messages_role_allowed",
        ),
        sa.CheckConstraint(
            "length(content) >= 1 AND length(content) <= 8000",
            name="ck_trip_messages_content_length",
        ),
        sa.CheckConstraint(
            "request_id IS NULL OR length(request_id) <= 64",
            name="ck_trip_messages_request_id_length",
        ),
    )
    op.create_index(
        "ix_trip_messages_trip_created",
        "trip_messages",
        ["trip_id", "created_at"],
        unique=False,
    )

    # 5. tool_run_metadata
    op.create_table(
        "tool_run_metadata",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("trip_id", sa.Uuid(), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("tool_name", sa.String(length=100), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column(
            "attempts",
            sa.Integer(),
            server_default=sa.text("1"),
            nullable=False,
        ),
        sa.Column("source", sa.String(length=120), nullable=True),
        sa.Column(
            "data_origin",
            sa.String(length=16),
            server_default="none",
            nullable=False,
        ),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["trip_id"],
            ["trips.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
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
    )
    op.create_index(
        "ix_tool_run_metadata_request_id",
        "tool_run_metadata",
        ["request_id"],
        unique=False,
    )
    op.create_index(
        "ix_tool_run_metadata_trip_id",
        "tool_run_metadata",
        ["trip_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop preferences, trips, itineraries, messages, and telemetry tables."""
    op.drop_index("ix_tool_run_metadata_trip_id", table_name="tool_run_metadata")
    op.drop_index("ix_tool_run_metadata_request_id", table_name="tool_run_metadata")
    op.drop_table("tool_run_metadata")

    op.drop_index("ix_trip_messages_trip_created", table_name="trip_messages")
    op.drop_table("trip_messages")

    op.drop_index("ix_itineraries_trip_version_desc", table_name="itineraries")
    op.drop_table("itineraries")

    op.drop_index("ix_trips_user_created_active", table_name="trips")
    op.drop_table("trips")

    op.drop_table("user_preferences")
