"""Tests for user-scoped trip repositories, transaction boundaries, and trips API."""

import tempfile
import uuid
from collections.abc import Generator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.db.base import Base
from app.db.session import get_session, transaction_scope
from app.main import create_app
from app.models import ItineraryVersion, ToolRunMetadata, Trip, TripMessage, User
from app.providers.errors import ErrorCode, ProviderError
from app.providers.open_meteo.client import OpenMeteoClient
from app.repositories import trips as trips_repo
from app.repositories.scoping import find_unscoped_repository_functions
from app.schemas.auth import CurrentUser
from app.schemas.itinerary_v2 import ItineraryActivityV2
from app.schemas.provider import Provenance
from app.schemas.trip import (
    Itinerary,
    ItineraryDay,
    PacePreference,
    TripRequest,
)


def _make_sqlite_session_factory(
    db_url: str = "sqlite:///:memory:",
) -> tuple[sa.Engine, sessionmaker[Session]]:
    connect_args: dict[str, object] = {}
    if db_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
    engine = sa.create_engine(
        db_url,
        connect_args=connect_args,
        poolclass=sa.pool.StaticPool if db_url == "sqlite:///:memory:" else None,
    )

    @event.listens_for(engine, "connect")
    def _enable_sqlite_fks(dbapi_connection: object, _record: object) -> None:
        cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    factory = sessionmaker(
        bind=engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    return engine, factory


@pytest.fixture
def db_factory() -> Generator[sessionmaker[Session], None, None]:
    """Provide isolated SQLite in-memory database seeded with two distinct users."""
    engine, factory = _make_sqlite_session_factory()
    yield factory
    engine.dispose()


@pytest.fixture
def two_users(db_factory: sessionmaker[Session]) -> tuple[CurrentUser, CurrentUser]:
    """Create User A and User B in DB and return CurrentUser principals."""
    user_a = User(
        id=uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"),
        auth_subject="auth0|user-a",
        display_name="User A",
    )
    user_b = User(
        id=uuid.UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"),
        auth_subject="auth0|user-b",
        display_name="User B",
    )
    with db_factory() as session:
        session.add_all([user_a, user_b])
        session.commit()
    return (
        CurrentUser(id=user_a.id, auth_subject=user_a.auth_subject),
        CurrentUser(id=user_b.id, auth_subject=user_b.auth_subject),
    )


@pytest.fixture
def api_app(db_factory: sessionmaker[Session]) -> FastAPI:
    """Create FastAPI app wired to isolated SQLite DB and offline mock providers."""
    test_settings = Settings(
        APP_ENV="test",
        AUTH_MODE="disabled-for-tests",
        PROVIDER_MODE="mock",
        CORS_ORIGINS=["http://localhost:3000"],
    )
    app = create_app(settings=test_settings)
    app.dependency_overrides[get_settings] = lambda: test_settings

    def _override_session() -> Generator[Session, None, None]:
        with db_factory() as session:
            yield session

    app.dependency_overrides[get_session] = _override_session
    return app


def _sample_trip_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "origin": "New Delhi",
        "destination": "Paris",
        "start_date": "2026-11-10",
        "end_date": "2026-11-12",
        "party_size": 2,
        "budget_amount": 900,
        "currency": "EUR",
        "interests": ["food", "culture"],
        "pace": "balanced",
    }
    payload.update(overrides)
    return payload


def _sample_itinerary(request: TripRequest) -> Itinerary:
    return Itinerary(
        schema_version=2,
        days=[
            ItineraryDay(
                day_number=1,
                date=request.start_date,
                activities=[
                    ItineraryActivityV2(
                        id="day_1_act_1",
                        title="Explore Historic Quarter",
                        provenance=Provenance.GENERATED_SUGGESTION,
                    )
                ],
            )
        ],
        summary="3-day discovery plan.",
        sources=[],
        warnings=[],
    )


# --- 1. Repository Scoping & Immutability Guardrail Tests ---


def test_trips_repository_all_public_functions_require_user_id() -> None:
    """Every public function in app.repositories.trips must accept user_id."""
    violations = find_unscoped_repository_functions(trips_repo, require_all_public=True)
    assert violations == [], f"Unscoped trip repository functions found: {violations}"


def test_itineraries_snapshots_have_no_repository_update_path() -> None:
    """Verify no repository helper mutates immutable itinerary version rows."""
    repo_names = [name.lower() for name in dir(trips_repo) if not name.startswith("_")]
    assert not any("update_itinerary" in name for name in repo_names)


# --- 2. Transaction Atomicity Tests ---


def test_transaction_atomicity_rolls_back_all_on_failure(
    db_factory: sessionmaker[Session],
    two_users: tuple[CurrentUser, CurrentUser],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Failure after Trip flush inside transaction_scope must roll back everything."""
    user_a, _ = two_users
    req = TripRequest(
        origin="New Delhi",
        destination="Paris",
        start_date=date(2026, 11, 10),
        end_date=date(2026, 11, 12),
        party_size=2,
        pace=PacePreference.BALANCED,
    )
    itin = _sample_itinerary(req)

    # Inject a failure right after Trip is inserted & flushed inside create_trip
    def _failing_itinerary(*args: object, **kwargs: object) -> None:
        raise RuntimeError("Injected failure after trip insert")

    monkeypatch.setattr(trips_repo, "ItineraryVersion", _failing_itinerary)

    with db_factory() as session:
        with pytest.raises(RuntimeError, match="Injected failure after trip insert"):
            with transaction_scope(session):
                trips_repo.create_trip(
                    session,
                    user_id=user_a.id,
                    title="Should Roll Back",
                    request=req,
                    itinerary=itin,
                    messages=[("user", "Plan Paris trip", "req-atom-1")],
                    tool_runs=[
                        {
                            "request_id": "req-atom-1",
                            "tool_name": "geocode_destination",
                            "status": "ok",
                            "data_origin": "mock",
                        }
                    ],
                )

    with db_factory() as verify_session:
        assert verify_session.scalar(sa.select(sa.func.count()).select_from(Trip)) == 0
        assert (
            verify_session.scalar(
                sa.select(sa.func.count()).select_from(ItineraryVersion)
            )
            == 0
        )
        assert (
            verify_session.scalar(sa.select(sa.func.count()).select_from(TripMessage))
            == 0
        )
        assert (
            verify_session.scalar(
                sa.select(sa.func.count()).select_from(ToolRunMetadata)
            )
            == 0
        )


# --- 3. Cross-User Isolation Matrix Tests ---


def test_cross_user_isolation_matrix(
    api_app: FastAPI,
    two_users: tuple[CurrentUser, CurrentUser],
) -> None:
    """User B must never read, list, patch, or delete User A's trip (always 404)."""
    user_a, user_b = two_users
    client = TestClient(api_app)

    # User A creates a trip
    api_app.dependency_overrides[get_current_user] = lambda: user_a
    create_resp = client.post("/api/trips", json=_sample_trip_payload())
    assert create_resp.status_code == 201
    created = create_resp.json()
    trip_id = created["id"]
    etag = create_resp.headers.get("ETag")
    assert etag is not None

    # User B tries every operation -> all behave identically to non-existent trip
    api_app.dependency_overrides[get_current_user] = lambda: user_b

    list_b = client.get("/api/trips")
    assert list_b.status_code == 200
    assert list_b.json() == []

    get_b = client.get(f"/api/trips/{trip_id}")
    assert get_b.status_code == 404
    assert get_b.json()["error"]["code"] == "trip_not_found"

    patch_b = client.patch(
        f"/api/trips/{trip_id}",
        json={"title": "Hijacked"},
        headers={"If-Match": etag},
    )
    assert patch_b.status_code == 404
    assert patch_b.json()["error"]["code"] == "trip_not_found"

    del_b = client.delete(f"/api/trips/{trip_id}")
    assert del_b.status_code == 404
    assert del_b.json()["error"]["code"] == "trip_not_found"

    # Switch back to User A and confirm trip is completely intact
    api_app.dependency_overrides[get_current_user] = lambda: user_a
    get_a = client.get(f"/api/trips/{trip_id}")
    assert get_a.status_code == 200
    assert get_a.json()["id"] == trip_id


# --- 4. Pagination, Cursor Ordering, Soft Delete, and Archived Filtering ---


def test_cursor_pagination_ordering_archived_and_soft_delete(
    api_app: FastAPI,
    db_factory: sessionmaker[Session],
    two_users: tuple[CurrentUser, CurrentUser],
) -> None:
    """Verify newest-first keyset cursor pagination, limit<=50, archived, and delete."""
    user_a, _ = two_users
    api_app.dependency_overrides[get_current_user] = lambda: user_a
    client = TestClient(api_app)

    req = TripRequest(**_sample_trip_payload())  # type: ignore[arg-type]
    itin = _sample_itinerary(req)

    # Seed 5 trips with distinct chronological timestamps
    base_time = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)
    created_ids: list[str] = []
    with db_factory() as session:
        with transaction_scope(session):
            for idx in range(5):
                snap = trips_repo.create_trip(
                    session,
                    user_id=user_a.id,
                    title=f"Trip {idx}",
                    request=req,
                    itinerary=itin,
                )
                snap.trip.created_at = base_time + timedelta(minutes=idx)
                snap.trip.updated_at = base_time + timedelta(minutes=idx)
                created_ids.append(str(snap.trip.id))

    expected_newest_first = list(reversed(created_ids))

    # Page 1: limit=2 -> [Trip 4, Trip 3]
    page1 = client.get("/api/trips?limit=2")
    assert page1.status_code == 200
    assert [row["id"] for row in page1.json()] == expected_newest_first[0:2]
    assert page1.headers.get("X-Has-More") == "true"
    cursor1 = page1.headers.get("X-Next-Cursor")
    assert cursor1

    # Page 2: limit=2 -> [Trip 2, Trip 1]
    page2 = client.get(f"/api/trips?limit=2&cursor={cursor1}")
    assert page2.status_code == 200
    assert [row["id"] for row in page2.json()] == expected_newest_first[2:4]
    assert page2.headers.get("X-Has-More") == "true"
    cursor2 = page2.headers.get("X-Next-Cursor")
    assert cursor2

    # Page 3: limit=2 -> [Trip 0]
    page3 = client.get(f"/api/trips?limit=2&cursor={cursor2}")
    assert page3.status_code == 200
    assert [row["id"] for row in page3.json()] == expected_newest_first[4:5]
    assert page3.headers.get("X-Has-More") == "false"
    assert "X-Next-Cursor" not in page3.headers

    # Reject limit > 50 and tampered cursor
    assert client.get("/api/trips?limit=51").status_code == 422
    assert client.get("/api/trips?cursor=invalid-cursor").status_code == 422

    # Archive Trip 4 -> hidden by default, visible when include_archived=true
    archived_id = expected_newest_first[0]
    patch_arch = client.patch(f"/api/trips/{archived_id}", json={"status": "archived"})
    assert patch_arch.status_code == 200
    assert patch_arch.json()["status"] == "archived"

    default_ids = [r["id"] for r in client.get("/api/trips?limit=20").json()]
    assert archived_id not in default_ids

    with_archived_ids = [
        r["id"] for r in client.get("/api/trips?limit=20&include_archived=true").json()
    ]
    assert archived_id in with_archived_ids

    # Soft delete Trip 3 -> 204, hidden from GET/PATCH/DELETE/LIST even include_archived
    deleted_id = expected_newest_first[1]
    del_resp = client.delete(f"/api/trips/{deleted_id}")
    assert del_resp.status_code == 204

    assert client.get(f"/api/trips/{deleted_id}").status_code == 404
    assert (
        client.patch(f"/api/trips/{deleted_id}", json={"title": "Ghost"}).status_code
        == 404
    )
    assert client.delete(f"/api/trips/{deleted_id}").status_code == 404

    after_del_ids = [
        r["id"] for r in client.get("/api/trips?limit=20&include_archived=true").json()
    ]
    assert deleted_id not in after_del_ids


# --- 5. PATCH Validation & Optimistic Concurrency (409 Conflict) ---


def test_patch_validation_and_optimistic_concurrency_conflict(
    api_app: FastAPI,
    two_users: tuple[CurrentUser, CurrentUser],
) -> None:
    """Verify PATCH validates fields strictly and returns 409 on stale tokens."""
    user_a, _ = two_users
    api_app.dependency_overrides[get_current_user] = lambda: user_a
    client = TestClient(api_app)

    created = client.post("/api/trips", json=_sample_trip_payload()).json()
    trip_id = created["id"]
    etag_v1 = created["updated_at"]

    # Reject unknown fields, empty body, blank title, oversized title, invalid status
    for bad_body in (
        {},
        {"destination": "London"},
        {"title": "   "},
        {"title": "x" * 121},
        {"status": "deleted"},
        {"status": None},
    ):
        bad_resp = client.patch(f"/api/trips/{trip_id}", json=bad_body)
        assert bad_resp.status_code == 422, f"Expected 422 for {bad_body}"
        assert bad_resp.json()["error"]["code"] == "validation_error"

    # Valid update with current If-Match succeeds and advances ETag
    patch_ok = client.patch(
        f"/api/trips/{trip_id}",
        json={"title": "Updated Paris Plan", "status": "archived"},
        headers={"If-Match": f'"{etag_v1}"'},
    )
    assert patch_ok.status_code == 200
    assert patch_ok.json()["title"] == "Updated Paris Plan"
    assert patch_ok.json()["status"] == "archived"
    etag_v2 = patch_ok.json()["updated_at"]
    assert etag_v2 != etag_v1

    # Reusing stale v1 ETag in If-Match must return 409 trip_conflict
    stale_header_resp = client.patch(
        f"/api/trips/{trip_id}",
        json={"title": "Stale Header Write"},
        headers={"If-Match": f'"{etag_v1}"'},
    )
    assert stale_header_resp.status_code == 409
    assert stale_header_resp.json()["error"]["code"] == "trip_conflict"

    # Reusing stale v1 timestamp in expected_updated_at body field also returns 409
    stale_body_resp = client.patch(
        f"/api/trips/{trip_id}",
        json={"title": "Stale Body Write", "expected_updated_at": etag_v1},
    )
    assert stale_body_resp.status_code == 409
    assert stale_body_resp.json()["error"]["code"] == "trip_conflict"

    # Using fresh v2 expected_updated_at succeeds and clearing title with None works
    clear_resp = client.patch(
        f"/api/trips/{trip_id}",
        json={"title": None, "expected_updated_at": etag_v2},
    )
    assert clear_resp.status_code == 200
    assert clear_resp.json()["title"] is None


# --- 6. Stored v1 Upgrader, Graceful Degradation & Unconfigured DB Tests ---


def test_get_trip_upgrades_stored_v1_itinerary_to_v2(
    api_app: FastAPI,
    db_factory: sessionmaker[Session],
    two_users: tuple[CurrentUser, CurrentUser],
) -> None:
    """Stored legacy v1 itinerary payloads must be upgraded to Schema v2 on read."""
    user_a, _ = two_users
    api_app.dependency_overrides[get_current_user] = lambda: user_a
    client = TestClient(api_app)

    trip_id = uuid.uuid4()
    req = TripRequest(**_sample_trip_payload())  # type: ignore[arg-type]
    with db_factory() as session:
        with transaction_scope(session):
            trip = Trip(
                id=trip_id,
                user_id=user_a.id,
                title="Legacy V1 Trip",
                origin=req.origin,
                destination=req.destination,
                start_date=req.start_date,
                end_date=req.end_date,
                party_size=req.party_size,
                budget_amount=req.budget_amount,
                currency=req.currency,
                pace=req.pace.value,
                interests=list(req.interests),
                request_payload=req.model_dump(mode="json"),
                status="active",
            )
            session.add(trip)
            session.flush()
            session.add(
                ItineraryVersion(
                    id=uuid.uuid4(),
                    trip_id=trip_id,
                    version=1,
                    created_by="generator",
                    schema_version=1,
                    payload={
                        "days": [
                            {
                                "day_number": 1,
                                "date": "2026-11-10",
                                "items": [
                                    {
                                        "title": "Walk the Seine",
                                        "time_of_day": "morning",
                                        "description": "Morning riverside walk.",
                                        "provenance": "generated_suggestion",
                                    }
                                ],
                            }
                        ],
                        "summary": "Legacy summary",
                    },
                    sources=[],
                    warnings=[],
                )
            )

    resp = client.get(f"/api/trips/{trip_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["itinerary"]["schema_version"] == 2
    assert len(body["itinerary"]["days"][0]["activities"]) == 1
    assert body["itinerary"]["days"][0]["activities"][0]["title"] == "Walk the Seine"


def test_create_trip_weather_failure_degrades_gracefully_and_missing_db_returns_503(
    db_factory: sessionmaker[Session],
    two_users: tuple[CurrentUser, CurrentUser],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Weather failure degrades to warning; unconfigured DB returns 503 safely."""
    user_a, _ = two_users

    # 1. Missing DB -> 503 database_unavailable
    no_db_settings = Settings(
        APP_ENV="test",
        AUTH_MODE="disabled-for-tests",
        PROVIDER_MODE="mock",
    )
    no_db_app = create_app(settings=no_db_settings)
    no_db_app.dependency_overrides[get_settings] = lambda: no_db_settings
    no_db_app.dependency_overrides[get_current_user] = lambda: user_a
    no_db_app.dependency_overrides[get_session] = lambda: None

    no_db_client = TestClient(no_db_app)
    resp_503 = no_db_client.post("/api/trips", json=_sample_trip_payload())
    assert resp_503.status_code == 503
    assert resp_503.json()["error"]["code"] == "database_unavailable"

    # 2. Geocode empty -> 422 destination_not_found
    no_db_app.dependency_overrides[get_session] = lambda: next(iter([db_factory()]))
    # Better: use normal yielding dependency for DB tests
    with_db_app = create_app(settings=no_db_settings)
    with_db_app.dependency_overrides[get_settings] = lambda: no_db_settings
    with_db_app.dependency_overrides[get_current_user] = lambda: user_a

    def _yield_db() -> Generator[Session, None, None]:
        with db_factory() as s:
            yield s

    with_db_app.dependency_overrides[get_session] = _yield_db
    client = TestClient(with_db_app)

    empty_resp = client.post(
        "/api/trips",
        json=_sample_trip_payload(destination="NonexistentCity"),
    )
    assert empty_resp.status_code == 422
    assert empty_resp.json()["error"]["code"] == "destination_not_found"

    # 3. Weather timeout -> 201 with weather=None and warning
    async def _failing_weather(*args: object, **kwargs: object) -> None:
        raise ProviderError(
            message="Open-Meteo timed out",
            code=ErrorCode.TIMEOUT,
            provider="Open-Meteo",
            retryable=True,
            safe_message="Weather service timed out.",
        )

    monkeypatch.setattr(
        OpenMeteoClient,
        "get_daily_forecast",
        AsyncMock(side_effect=_failing_weather),
    )

    degraded_resp = client.post("/api/trips", json=_sample_trip_payload())
    assert degraded_resp.status_code == 201
    degraded_body = degraded_resp.json()
    assert degraded_body["weather"] is None
    assert any("weather_unavailable" in w for w in degraded_body["warnings"])


# --- 7. Restart Independence Integration Test ---


@pytest.mark.integration
def test_restart_independence_with_fresh_engine_and_session_factory() -> None:
    """Data persisted under Engine 1 must be readable from a brand-new Engine 2."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        db_file = Path(tmpdir) / "restart_persistence.db"
        db_url = f"sqlite:///{db_file}"

        # Phase A: First engine / session factory (simulated process 1)
        engine1, factory1 = _make_sqlite_session_factory(db_url)
        user_id = uuid.uuid4()
        req = TripRequest(**_sample_trip_payload())  # type: ignore[arg-type]
        itin = _sample_itinerary(req)

        with factory1() as s1:
            s1.add(User(id=user_id, auth_subject="restart-user-1", display_name="R1"))
            s1.commit()
            with transaction_scope(s1):
                snap1 = trips_repo.create_trip(
                    s1,
                    user_id=user_id,
                    title="Restart Survivable Trip",
                    request=req,
                    itinerary=itin,
                    tool_runs=[
                        {
                            "request_id": "req-restart-1",
                            "tool_name": "geocode_destination",
                            "status": "ok",
                            "data_origin": "mock",
                        }
                    ],
                )
                persisted_id = snap1.trip.id
        engine1.dispose()

        # Phase B: Second engine / session factory (simulated process restart)
        engine2, factory2 = _make_sqlite_session_factory(db_url)
        with factory2() as s2:
            listed, next_cursor = trips_repo.list_trips(s2, user_id=user_id)
            assert len(listed) == 1
            assert listed[0].id == persisted_id
            assert next_cursor is None

            fetched = trips_repo.get_trip(s2, user_id=user_id, trip_id=persisted_id)
            assert fetched is not None
            assert fetched.trip.title == "Restart Survivable Trip"
            assert fetched.latest_itinerary.version == 1
            assert len(fetched.tool_runs) == 1
            assert fetched.tool_runs[0].tool_name == "geocode_destination"
        engine2.dispose()
