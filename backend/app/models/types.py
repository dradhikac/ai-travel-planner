"""Shared cross-dialect SQLAlchemy column types and schema constants."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# Cross-dialect JSON type: native JSONB on PostgreSQL, standard JSON on SQLite.
JSONB_TYPE = sa.JSON().with_variant(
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
