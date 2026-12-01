"""Transactional trip service layer coordinating generation and persistence.

TRANSACTION BOUNDARY OWNERSHIP:
All database commits happen in this service layer via ``transaction_scope(session)``.
Repositories flush changes cleanly and never call ``session.commit()``.
"""

import time
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.errors import DomainAPIError
from app.db.session import transaction_scope
from app.models.trip import Trip
from app.providers.errors import ErrorCode, ProviderError
from app.providers.open_meteo.client import OpenMeteoClient
from app.repositories.trips import (
    _UNSET,
    TripConflictError,
    TripSnapshot,
    create_trip,
    get_trip,
    list_trips,
    soft_delete_trip,
    update_trip_metadata,
)
from app.schemas.itinerary_v2 import parse_itinerary_payload
from app.schemas.provider import SourceInfo, WeatherSummary
from app.schemas.trip import (
    ToolActivity,
    TripMetadataUpdate,
    TripRequest,
    TripResponse,
    TripSummaryItem,
)
from app.services.itinerary import generate_itinerary


def _ensure_database(session: Session | None) -> Session:
    """Verify an active SQLAlchemy session is available or raise HTTP 503."""
    if session is None:
        raise DomainAPIError(
            status_code=503,
            code="database_unavailable",
            message="Database service is unavailable.",
        )
    return session


def _ensure_utc(dt: datetime) -> datetime:
    """Normalize naive or offset timestamps to UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def format_etag(updated_at: datetime) -> str:
    """Format an HTTP ETag token from Trip.updated_at."""
    return f'"{_ensure_utc(updated_at).isoformat()}"'


def parse_if_match_header(raw_header: str | None) -> datetime | None:
    """Parse HTTP If-Match header value into an expected UTC updated_at timestamp."""
    if raw_header is None or not raw_header.strip():
        return None
    cleaned = raw_header.strip()
    if cleaned == "*":
        return None
    if cleaned.startswith("W/"):
        cleaned = cleaned[2:].strip()
    if cleaned.startswith('"') and cleaned.endswith('"') and len(cleaned) >= 2:
        cleaned = cleaned[1:-1]
    try:
        return _ensure_utc(datetime.fromisoformat(cleaned))
    except ValueError as exc:
        raise DomainAPIError(
            status_code=409,
            code="trip_conflict",
            message="Invalid or stale If-Match concurrency precondition.",
        ) from exc


def snapshot_to_trip_response(snapshot: TripSnapshot) -> TripResponse:
    """Map persisted TripSnapshot into Schema v2 TripResponse."""
    trip = snapshot.trip
    version_row = snapshot.latest_itinerary

    # Always upgrade stored v1/v2 itinerary payload dynamically to Schema v2
    itinerary_v2 = parse_itinerary_payload(version_row.payload)
    request_model = TripRequest.model_validate(trip.request_payload)
    weather_model = (
        WeatherSummary.model_validate(version_row.weather_snapshot)
        if version_row.weather_snapshot is not None
        else None
    )
    sources = [SourceInfo.model_validate(s) for s in (version_row.sources or [])]
    warnings = list(version_row.warnings or [])

    tool_activity = [
        ToolActivity(
            tool_label=run.tool_name,
            status=run.status,
            source=run.source or "Internal",
            fetched_at=run.fetched_at,
            data_origin=run.data_origin,
            explanation=f"Executed {run.tool_name} ({run.status}).",
        )
        for run in snapshot.tool_runs
    ]

    return TripResponse(
        id=trip.id,
        request=request_model,
        itinerary=itinerary_v2,
        weather=weather_model,
        sources=sources,
        tool_activity=tool_activity,
        warnings=warnings,
        metadata={
            "version": version_row.version,
            "schema_version": itinerary_v2.schema_version,
            "created_by": version_row.created_by,
        },
        title=trip.title,
        status=trip.status,  # type: ignore[arg-type]
        created_at=trip.created_at,
        updated_at=trip.updated_at,
    )


def trip_to_summary_item(trip: Trip) -> TripSummaryItem:
    """Map Trip ORM entity to compact TripSummaryItem."""
    return TripSummaryItem(
        id=trip.id,
        title=trip.title,
        destination=trip.destination,
        start_date=trip.start_date,
        end_date=trip.end_date,
        status=trip.status,  # type: ignore[arg-type]
        created_at=trip.created_at,
        updated_at=trip.updated_at,
    )


def _raise_for_geocoding_error(err: ProviderError) -> None:
    """Translate Open-Meteo geocoding ProviderError into uniform API error."""
    if err.code == ErrorCode.RATE_LIMITED:
        details = (
            [{"retry_after": err.retry_after_seconds}]
            if err.retry_after_seconds is not None
            else None
        )
        raise DomainAPIError(
            status_code=503,
            code="provider_rate_limited",
            message=err.safe_message,
            details=details,
        ) from err
    raise DomainAPIError(
        status_code=503,
        code="provider_unavailable",
        message=err.safe_message,
    ) from err


async def create_and_persist_trip(
    session: Session | None,
    *,
    user_id: uuid.UUID,
    request: TripRequest,
    settings: Settings | None = None,
    weather_client: OpenMeteoClient | None = None,
    request_id: str | None = None,
) -> TripResponse:
    """Geocode destination, fetch weather cleanly, and persist trip atomically."""
    db = _ensure_database(session)
    cfg = settings or get_settings()
    client = weather_client or OpenMeteoClient(settings=cfg)
    corr_id = request_id or f"trip-{uuid.uuid4().hex[:12]}"

    tool_runs: list[dict[str, Any]] = []

    # 1. Geocode destination (fatal if unavailable or 0 results)
    geo_start = time.monotonic()
    try:
        geo_results = await client.search_destination(request.destination, count=1)
    except ProviderError as err:
        _raise_for_geocoding_error(err)

    geo_ms = max(0, int((time.monotonic() - geo_start) * 1000))
    if not geo_results:
        raise DomainAPIError(
            status_code=422,
            code="destination_not_found",
            message=(
                f"Unable to geocode destination '{request.destination}'; "
                "verify location spelling."
            ),
        )

    geocode_result = geo_results[0]
    tool_runs.append(
        {
            "request_id": corr_id,
            "tool_name": "geocode_destination",
            "status": "ok",
            "error_code": None,
            "latency_ms": geo_ms,
            "attempts": 1,
            "source": geocode_result.source.provider,
            "data_origin": geocode_result.source.data_origin,
            "fetched_at": geocode_result.fetched_at,
        }
    )

    # 2. Fetch weather forecast (non-fatal graceful degradation)
    weather_summary: WeatherSummary | None = None
    extra_warnings: list[str] = []
    weather_start = time.monotonic()
    try:
        weather_summary = await client.get_daily_forecast(
            latitude=geocode_result.latitude,
            longitude=geocode_result.longitude,
            start=request.start_date,
            end=request.end_date,
            location_name=geocode_result.name,
        )
        w_ms = max(0, int((time.monotonic() - weather_start) * 1000))
        tool_runs.append(
            {
                "request_id": corr_id,
                "tool_name": "get_weather",
                "status": "ok",
                "error_code": None,
                "latency_ms": w_ms,
                "attempts": 1,
                "source": weather_summary.source.provider,
                "data_origin": weather_summary.source.data_origin,
                "fetched_at": weather_summary.fetched_at,
            }
        )
    except ProviderError as err:
        w_ms = max(0, int((time.monotonic() - weather_start) * 1000))
        status_label = (
            "rate_limited"
            if err.code == ErrorCode.RATE_LIMITED
            else ("timeout" if err.code == ErrorCode.TIMEOUT else "error")
        )
        tool_runs.append(
            {
                "request_id": corr_id,
                "tool_name": "get_weather",
                "status": status_label,
                "error_code": str(err.code),
                "latency_ms": w_ms,
                "attempts": 1,
                "source": err.provider,
                "data_origin": "none",
                "fetched_at": None,
            }
        )
        extra_warnings.append(
            "weather_unavailable: Weather forecast could not be retrieved; "
            "itinerary generated with seasonal estimates."
        )

    # 3. Generate deterministic Schema v2 itinerary
    itinerary = generate_itinerary(
        request=request,
        destination=geocode_result,
        weather=weather_summary,
    )
    combined_warnings = list(itinerary.warnings)
    for warning in extra_warnings:
        if warning not in combined_warnings:
            combined_warnings.append(warning)

    itinerary = itinerary.model_copy(update={"warnings": combined_warnings})
    sources = list(itinerary.sources)
    default_title = f"{geocode_result.name} ({request.start_date.isoformat()})"

    # 4. Persist atomically within a single service-owned transaction
    with transaction_scope(db):
        snapshot = create_trip(
            db,
            user_id=user_id,
            title=default_title[:120],
            request=request,
            itinerary=itinerary,
            weather=weather_summary,
            sources=sources,
            warnings=combined_warnings,
            schema_version=itinerary.schema_version,
            created_by="generator",
            tool_runs=tool_runs,
        )

    return snapshot_to_trip_response(snapshot)


def get_owned_trip(
    session: Session | None,
    *,
    user_id: uuid.UUID,
    trip_id: uuid.UUID,
) -> TripResponse:
    """Retrieve a trip owned by user_id, returning 404 if missing or unowned."""
    db = _ensure_database(session)
    snapshot = get_trip(db, user_id=user_id, trip_id=trip_id)
    if snapshot is None:
        raise DomainAPIError(
            status_code=404,
            code="trip_not_found",
            message=f"Trip with id '{trip_id}' was not found.",
        )
    return snapshot_to_trip_response(snapshot)


def list_owned_trips(
    session: Session | None,
    *,
    user_id: uuid.UUID,
    limit: int = 10,
    cursor: str | None = None,
    offset: int = 0,
    include_archived: bool = False,
) -> tuple[list[TripSummaryItem], str | None]:
    """List owned non-deleted trips newest first with keyset cursor pagination."""
    db = _ensure_database(session)
    try:
        trips, next_cursor = list_trips(
            db,
            user_id=user_id,
            limit=limit,
            cursor=cursor,
            offset=offset,
            include_archived=include_archived,
        )
    except ValueError as exc:
        raise DomainAPIError(
            status_code=422,
            code="validation_error",
            message=str(exc),
        ) from exc
    return [trip_to_summary_item(t) for t in trips], next_cursor


def patch_owned_trip(
    session: Session | None,
    *,
    user_id: uuid.UUID,
    trip_id: uuid.UUID,
    patch: TripMetadataUpdate,
    if_match: str | None = None,
) -> TripResponse:
    """Update trip title and/or status with optimistic concurrency checks."""
    db = _ensure_database(session)

    header_ts = parse_if_match_header(if_match)
    expected_ts = header_ts if header_ts is not None else patch.expected_updated_at
    if (
        header_ts is not None
        and patch.expected_updated_at is not None
        and _ensure_utc(header_ts) != _ensure_utc(patch.expected_updated_at)
    ):
        raise DomainAPIError(
            status_code=409,
            code="trip_conflict",
            message="Conflicting optimistic concurrency tokens in header and body.",
        )

    title_arg: str | None | object = (
        patch.title if "title" in patch.model_fields_set else _UNSET
    )
    status_arg: str | None | object = (
        patch.status if "status" in patch.model_fields_set else _UNSET
    )

    try:
        with transaction_scope(db):
            updated_trip = update_trip_metadata(
                db,
                user_id=user_id,
                trip_id=trip_id,
                title=title_arg,
                status=status_arg,
                expected_updated_at=expected_ts,
            )
            if updated_trip is None:
                raise DomainAPIError(
                    status_code=404,
                    code="trip_not_found",
                    message=f"Trip with id '{trip_id}' was not found.",
                )
    except TripConflictError as exc:
        raise DomainAPIError(
            status_code=409,
            code="trip_conflict",
            message=str(exc),
        ) from exc

    snapshot = get_trip(db, user_id=user_id, trip_id=trip_id)
    if snapshot is None:
        raise DomainAPIError(
            status_code=404,
            code="trip_not_found",
            message=f"Trip with id '{trip_id}' was not found.",
        )
    return snapshot_to_trip_response(snapshot)


def delete_owned_trip(
    session: Session | None,
    *,
    user_id: uuid.UUID,
    trip_id: uuid.UUID,
) -> None:
    """Soft-delete a trip owned by user_id inside an atomic transaction."""
    db = _ensure_database(session)
    with transaction_scope(db):
        deleted = soft_delete_trip(db, user_id=user_id, trip_id=trip_id)
        if not deleted:
            raise DomainAPIError(
                status_code=404,
                code="trip_not_found",
                message=f"Trip with id '{trip_id}' was not found.",
            )
