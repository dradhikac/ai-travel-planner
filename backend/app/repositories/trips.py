"""User-scoped repository operations for trips, itineraries, messages, and telemetry.

TRANSACTION BOUNDARY POLICY:
Repository functions NEVER call ``session.commit()`` or ``session.rollback()``.
All writes use ``session.add(...)`` and ``session.flush()`` so callers/services can
compose multi-table writes within a single ``transaction_scope(session)``.
"""

import base64
import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.models.itinerary import ItineraryVersion
from app.models.tool_run_metadata import ToolRunMetadata
from app.models.trip import Trip
from app.models.trip_message import TripMessage
from app.repositories.scoping import scoped, user_scoped
from app.schemas.provider import SourceInfo, WeatherSummary
from app.schemas.trip import Itinerary, TripRequest

_UNSET: Final[object] = object()


class TripConflictError(Exception):
    """Raised when optimistic concurrency validation detects a stale update."""


@dataclass(frozen=True)
class TripSnapshot:
    """Bundled view of a trip row with its latest immutable itinerary snapshot."""

    trip: Trip
    latest_itinerary: ItineraryVersion
    tool_runs: list[ToolRunMetadata]


def _ensure_utc(value: datetime) -> datetime:
    """Normalize naive or offset datetimes to timezone-aware UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _encode_cursor(created_at: datetime, trip_id: uuid.UUID) -> str:
    """Encode an opaque keyset pagination cursor from (created_at, id)."""
    payload = json.dumps(
        {"c": _ensure_utc(created_at).isoformat(), "i": str(trip_id)},
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii")


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    """Decode keyset cursor into (created_at, trip_id), raising ValueError on error."""
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict) or "c" not in data or "i" not in data:
            raise ValueError("Missing cursor keys")
        cursor_ts = _ensure_utc(datetime.fromisoformat(str(data["c"])))
        cursor_id = uuid.UUID(str(data["i"]))
        return cursor_ts, cursor_id
    except Exception as exc:
        raise ValueError("Invalid pagination cursor") from exc


@user_scoped
def create_trip(
    session: Session,
    *,
    user_id: uuid.UUID,
    request: TripRequest,
    itinerary: Itinerary,
    title: str | None = None,
    weather: WeatherSummary | None = None,
    sources: Sequence[SourceInfo] | None = None,
    warnings: Sequence[str] | None = None,
    schema_version: int = 2,
    created_by: str = "generator",
    messages: Sequence[tuple[str, str, str | None]] | None = None,
    tool_runs: Sequence[dict[str, Any]] | None = None,
    trip_id: uuid.UUID | None = None,
) -> TripSnapshot:
    """Insert a Trip, initial ItineraryVersion (v1), and optional messages/telemetry.

    Does not commit; relies on the surrounding transaction_scope.
    """
    now = datetime.now(UTC)
    resolved_trip_id = trip_id or uuid.uuid4()

    trip = Trip(
        id=resolved_trip_id,
        user_id=user_id,
        title=title,
        origin=request.origin,
        destination=request.destination,
        start_date=request.start_date,
        end_date=request.end_date,
        party_size=request.party_size,
        budget_amount=request.budget_amount,
        currency=request.currency,
        pace=request.pace.value,
        interests=list(request.interests),
        request_payload=request.model_dump(mode="json"),
        status="active",
        created_at=now,
        updated_at=now,
    )
    session.add(trip)
    session.flush()

    itinerary_version = ItineraryVersion(
        id=uuid.uuid4(),
        trip_id=trip.id,
        version=1,
        parent_version=None,
        created_by=created_by,
        change_summary="Initial itinerary snapshot",
        schema_version=schema_version,
        payload=itinerary.model_dump(mode="json"),
        weather_snapshot=weather.model_dump(mode="json") if weather else None,
        sources=[s.model_dump(mode="json") for s in (sources or [])],
        warnings=list(warnings or []),
        created_at=now,
    )
    session.add(itinerary_version)

    for role, content, request_id in messages or ():
        session.add(
            TripMessage(
                id=uuid.uuid4(),
                trip_id=trip.id,
                role=role,
                content=content,
                request_id=request_id,
                created_at=now,
            )
        )

    persisted_runs: list[ToolRunMetadata] = []
    for run in tool_runs or ():
        meta_row = ToolRunMetadata(
            id=uuid.uuid4(),
            trip_id=trip.id,
            user_id=user_id,
            request_id=str(run["request_id"]),
            tool_name=str(run["tool_name"]),
            status=str(run["status"]),
            error_code=run.get("error_code"),
            latency_ms=run.get("latency_ms"),
            attempts=int(run.get("attempts", 1)),
            source=run.get("source"),
            data_origin=str(run.get("data_origin", "none")),
            fetched_at=run.get("fetched_at"),
            created_at=now,
        )
        session.add(meta_row)
        persisted_runs.append(meta_row)

    session.flush()
    return TripSnapshot(
        trip=trip,
        latest_itinerary=itinerary_version,
        tool_runs=persisted_runs,
    )


@user_scoped
def get_trip(
    session: Session,
    *,
    user_id: uuid.UUID,
    trip_id: uuid.UUID,
    include_deleted: bool = False,
) -> TripSnapshot | None:
    """Retrieve a user-owned trip and its latest immutable itinerary snapshot."""
    stmt = sa.select(Trip).where(Trip.id == trip_id)
    if not include_deleted:
        stmt = stmt.where(Trip.deleted_at.is_(None))
    trip = session.scalar(scoped(stmt, user_id))
    if trip is None:
        return None

    latest_itinerary = session.scalar(
        sa.select(ItineraryVersion)
        .where(ItineraryVersion.trip_id == trip.id)
        .order_by(ItineraryVersion.version.desc())
        .limit(1)
    )
    if latest_itinerary is None:
        return None

    tool_runs = list(
        session.scalars(
            scoped(
                sa.select(ToolRunMetadata).where(ToolRunMetadata.trip_id == trip.id),
                user_id,
            ).order_by(ToolRunMetadata.created_at.asc())
        ).all()
    )

    return TripSnapshot(
        trip=trip,
        latest_itinerary=latest_itinerary,
        tool_runs=tool_runs,
    )


@user_scoped
def list_trips(
    session: Session,
    *,
    user_id: uuid.UUID,
    limit: int = 10,
    cursor: str | None = None,
    offset: int = 0,
    include_archived: bool = False,
) -> tuple[list[Trip], str | None]:
    """List non-deleted user trips ordered newest first with keyset cursor paging."""
    if not (1 <= limit <= 50):
        raise ValueError("limit must be between 1 and 50")
    if offset < 0:
        raise ValueError("offset must be non-negative")

    stmt = scoped(
        sa.select(Trip).where(Trip.deleted_at.is_(None)),
        user_id,
    )
    if not include_archived:
        stmt = stmt.where(Trip.status == "active")

    if cursor is not None:
        cursor_ts, cursor_id = _decode_cursor(cursor)
        stmt = stmt.where(
            sa.or_(
                Trip.created_at < cursor_ts,
                sa.and_(Trip.created_at == cursor_ts, Trip.id < cursor_id),
            )
        )
    elif offset > 0:
        stmt = stmt.offset(offset)

    stmt = stmt.order_by(Trip.created_at.desc(), Trip.id.desc()).limit(limit + 1)
    rows = list(session.scalars(stmt).all())

    has_more = len(rows) > limit
    items = rows[:limit]
    next_cursor = (
        _encode_cursor(items[-1].created_at, items[-1].id)
        if has_more and items
        else None
    )
    return items, next_cursor


@user_scoped
def update_trip_metadata(
    session: Session,
    *,
    user_id: uuid.UUID,
    trip_id: uuid.UUID,
    title: str | None | object = _UNSET,
    status: str | None | object = _UNSET,
    expected_updated_at: datetime | None = None,
) -> Trip | None:
    """Update trip metadata (`title` / `status`) for owned non-deleted trip.

    Raises TripConflictError if optimistic concurrency check fails.
    Does not commit; relies on surrounding transaction_scope.
    """
    trip = session.scalar(
        scoped(
            sa.select(Trip).where(Trip.id == trip_id, Trip.deleted_at.is_(None)),
            user_id,
        )
    )
    if trip is None:
        return None

    current_updated = _ensure_utc(trip.updated_at)
    if expected_updated_at is not None:
        expected_utc = _ensure_utc(expected_updated_at)
        if current_updated != expected_utc:
            raise TripConflictError(
                "Trip was modified concurrently; refresh and retry with "
                "latest updated_at."
            )

    if title is not _UNSET:
        trip.title = title  # type: ignore[assignment]
    if status is not _UNSET:
        trip.status = status  # type: ignore[assignment]

    next_updated = datetime.now(UTC)
    if next_updated <= current_updated:
        next_updated = current_updated + timedelta(microseconds=1)
    trip.updated_at = next_updated

    session.flush()
    return trip


@user_scoped
def soft_delete_trip(
    session: Session,
    *,
    user_id: uuid.UUID,
    trip_id: uuid.UUID,
) -> bool:
    """Soft-delete a user-owned non-deleted trip by stamping deleted_at.

    Returns False if missing, already deleted, or owned by another user.
    Does not commit; relies on surrounding transaction_scope.
    """
    trip = session.scalar(
        scoped(
            sa.select(Trip).where(Trip.id == trip_id, Trip.deleted_at.is_(None)),
            user_id,
        )
    )
    if trip is None:
        return False

    now = datetime.now(UTC)
    trip.deleted_at = now
    trip.updated_at = now
    session.flush()
    return True
