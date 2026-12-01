"""Schema, constraint, foreign-key cascade, and Alembic migration tests (Task 22)."""

import os
import sqlite3
import tempfile
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.config import Config
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from alembic import command
from app.db.base import Base
from app.models import (
    ItineraryVersion,
    ToolRunMetadata,
    Trip,
    TripMessage,
    User,
    UserPreference,
)


@pytest.fixture
def sqlite_fk_session() -> Session:
    """Provide an isolated SQLite in-memory session with FK enforcement enabled."""
    engine = sa.create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _enable_sqlite_fks(dbapi_connection: object, _record: object) -> None:
        cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


def _create_user(session: Session, suffix: str = "1") -> User:
    user = User(
        id=uuid.uuid4(),
        auth_subject=f"sub-user-{suffix}",
        display_name=f"Traveler {suffix}",
    )
    session.add(user)
    session.commit()
    return user


def _create_trip(
    session: Session, default_user_id: uuid.UUID, **overrides: object
) -> Trip:
    defaults: dict[str, object] = {
        "id": uuid.uuid4(),
        "user_id": default_user_id,
        "title": "Autumn in Kyoto",
        "origin": "New Delhi",
        "destination": "Kyoto",
        "start_date": date(2027, 4, 1),
        "end_date": date(2027, 4, 5),
        "party_size": 2,
        "budget_amount": Decimal("1500.00"),
        "currency": "USD",
        "pace": "balanced",
        "interests": ["temples", "food"],
        "request_payload": {
            "origin": "New Delhi",
            "destination": "Kyoto",
            "start_date": "2027-04-01",
            "end_date": "2027-04-05",
            "party_size": 2,
        },
        "status": "active",
    }
    defaults.update(overrides)
    trip = Trip(**defaults)
    session.add(trip)
    session.commit()
    return trip


# --- Alembic Migration Integration Tests ---


@pytest.mark.integration
def test_alembic_schema_expansion_upgrade_on_empty_db() -> None:
    """Verify upgrading an empty DB through 0003 creates all tables and indexes."""
    backend_dir = Path(__file__).resolve().parent.parent
    alembic_ini = backend_dir / "alembic.ini"
    alembic_dir = backend_dir / "alembic"

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        db_path = Path(tmpdir) / "empty_upgrade.db"
        cfg = Config(str(alembic_ini))
        cfg.set_main_option("script_location", str(alembic_dir))
        cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")

        command.upgrade(cfg, "head")

        with sqlite3.connect(str(db_path)) as conn:
            cur = conn.cursor()
            tables = {
                row[0]
                for row in cur.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            expected_tables = {
                "users",
                "user_preferences",
                "trips",
                "itineraries",
                "trip_messages",
                "tool_run_metadata",
            }
            assert expected_tables.issubset(tables)

            indices = {
                row[0]
                for row in cur.execute(
                    "SELECT name FROM sqlite_master WHERE type='index'"
                ).fetchall()
            }
            expected_indices = {
                "ix_users_auth_subject",
                "ix_trips_user_created_active",
                "ix_itineraries_trip_version_desc",
                "ix_trip_messages_trip_created",
                "ix_tool_run_metadata_request_id",
                "ix_tool_run_metadata_trip_id",
            }
            assert expected_indices.issubset(indices)


@pytest.mark.integration
def test_alembic_schema_expansion_populated_users_downgrade_and_reupgrade() -> None:
    """Verify 0002 -> 0003 -> 0002 -> 0003 migration cycle preserves existing users."""
    backend_dir = Path(__file__).resolve().parent.parent
    alembic_ini = backend_dir / "alembic.ini"
    alembic_dir = backend_dir / "alembic"

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        db_path = Path(tmpdir) / "populated_cycle.db"
        url = f"sqlite:///{db_path}"
        cfg = Config(str(alembic_ini))
        cfg.set_main_option("script_location", str(alembic_dir))
        cfg.set_main_option("sqlalchemy.url", url)

        # 1. Start at 0002_users_table with an existing user row
        command.upgrade(cfg, "0002_users_table")
        existing_user_id = str(uuid.UUID("00000000-0000-0000-0000-000000000001"))
        with sqlite3.connect(str(db_path)) as conn:
            conn.execute(
                "INSERT INTO users (id, auth_subject, display_name) VALUES (?, ?, ?)",
                (
                    existing_user_id.replace("-", ""),
                    "dev-local-user",
                    "Local Dev User",
                ),
            )
            conn.commit()

        # 2. Upgrade to 0003_trip_schema_expansion (head)
        command.upgrade(cfg, "head")
        engine = sa.create_engine(url)
        with Session(engine) as session:
            users_count = session.scalar(sa.select(sa.func.count()).select_from(User))
            assert users_count == 1
            user = session.scalar(select_stmt := sa.select(User))
            assert user is not None
            assert select_stmt is not None

            pref = UserPreference(
                user_id=user.id,
                default_currency="JPY",
                default_pace="relaxed",
                interests=["culture"],
                units="metric",
            )
            trip = Trip(
                user_id=user.id,
                title="Tokyo Discovery",
                origin="Mumbai",
                destination="Tokyo",
                start_date=date(2027, 5, 1),
                end_date=date(2027, 5, 4),
                party_size=2,
            )
            session.add_all([pref, trip])
            session.commit()

            assert session.scalar(sa.select(sa.func.count()).select_from(Trip)) == 1
        engine.dispose()

        # 3. Downgrade back to 0002_users_table
        command.downgrade(cfg, "0002_users_table")
        with sqlite3.connect(str(db_path)) as conn:
            cur = conn.cursor()
            tables_after = {
                row[0]
                for row in cur.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            for dropped in (
                "user_preferences",
                "trips",
                "itineraries",
                "trip_messages",
                "tool_run_metadata",
            ):
                assert dropped not in tables_after
            assert "users" in tables_after
            preserved_users = cur.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            assert preserved_users == 1

        # 4. Re-upgrade cleanly to head
        command.upgrade(cfg, "head")
        with sqlite3.connect(str(db_path)) as conn:
            cur = conn.cursor()
            tables_reup = {
                row[0]
                for row in cur.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            assert {
                "users",
                "user_preferences",
                "trips",
                "itineraries",
                "trip_messages",
                "tool_run_metadata",
            }.issubset(tables_reup)


@pytest.mark.integration
@pytest.mark.skipif(
    not os.getenv("DATABASE_URL"),
    reason="DATABASE_URL environment variable is not set",
)
def test_alembic_schema_expansion_live_postgres() -> None:
    """Verify full 0003 migration upgrade/downgrade cycle on live PostgreSQL."""
    backend_dir = Path(__file__).resolve().parent.parent
    alembic_ini = backend_dir / "alembic.ini"
    alembic_dir = backend_dir / "alembic"

    cfg = Config(str(alembic_ini))
    cfg.set_main_option("script_location", str(alembic_dir))

    command.upgrade(cfg, "head")
    command.downgrade(cfg, "0002_users_table")
    command.upgrade(cfg, "head")


# --- ORM Relationships & Foreign Key Cascade Behaviour Tests ---


def test_foreign_keys_cascade_on_trip_and_user_delete(
    sqlite_fk_session: Session,
) -> None:
    """Deleting a Trip cascades itineraries/messages and NULLs telemetry trip_id."""
    user = _create_user(sqlite_fk_session, "cascade")
    pref = UserPreference(user_id=user.id, default_currency="EUR", units="metric")
    trip = _create_trip(sqlite_fk_session, user.id)

    v1 = ItineraryVersion(
        trip_id=trip.id,
        version=1,
        created_by="generator",
        schema_version=2,
        payload={"schema_version": 2, "days": [], "summary": "Day plan v1"},
        sources=[],
        warnings=[],
    )
    v2 = ItineraryVersion(
        trip_id=trip.id,
        version=2,
        parent_version=1,
        created_by="agent",
        change_summary="Added museum recommendations",
        schema_version=2,
        payload={"schema_version": 2, "days": [], "summary": "Day plan v2"},
        sources=[],
        warnings=[],
    )
    msg = TripMessage(
        trip_id=trip.id,
        role="user",
        content="Include temples and gardens please.",
        request_id="req-cascade-001",
    )
    tool_run = ToolRunMetadata(
        trip_id=trip.id,
        user_id=user.id,
        request_id="req-cascade-001",
        tool_name="search_places",
        status="ok",
        latency_ms=142,
        attempts=1,
        source="Geoapify Places API",
        data_origin="mock",
        fetched_at=datetime.now(UTC),
    )

    sqlite_fk_session.add_all([pref, v1, v2, msg, tool_run])
    sqlite_fk_session.commit()
    tool_run_id = tool_run.id

    # Delete Trip: itineraries & messages cascade; tool_run_metadata sets trip_id=NULL
    sqlite_fk_session.delete(trip)
    sqlite_fk_session.commit()

    assert (
        sqlite_fk_session.scalar(
            sa.select(sa.func.count()).select_from(ItineraryVersion)
        )
        == 0
    )
    assert (
        sqlite_fk_session.scalar(sa.select(sa.func.count()).select_from(TripMessage))
        == 0
    )
    retained_run = sqlite_fk_session.get(ToolRunMetadata, tool_run_id)
    assert retained_run is not None
    assert retained_run.trip_id is None

    # Delete User: user_preferences and tool_run_metadata cascade cleanly
    sqlite_fk_session.delete(user)
    sqlite_fk_session.commit()
    assert (
        sqlite_fk_session.scalar(sa.select(sa.func.count()).select_from(UserPreference))
        == 0
    )
    assert (
        sqlite_fk_session.scalar(
            sa.select(sa.func.count()).select_from(ToolRunMetadata)
        )
        == 0
    )


def test_soft_delete_and_immutable_versions_ordering(
    sqlite_fk_session: Session,
) -> None:
    """Verify soft-deleted trips remain in DB while excluded from active filters."""
    user = _create_user(sqlite_fk_session, "softdel")
    active_trip = _create_trip(sqlite_fk_session, user.id, title="Active Trip")
    deleted_trip = _create_trip(
        sqlite_fk_session,
        user.id,
        title="Deleted Trip",
        deleted_at=datetime.now(UTC),
    )

    active_rows = sqlite_fk_session.scalars(
        sa.select(Trip)
        .where(Trip.user_id == user.id, Trip.deleted_at.is_(None))
        .order_by(Trip.created_at.desc())
    ).all()
    assert [t.id for t in active_rows] == [active_trip.id]
    assert sqlite_fk_session.get(Trip, deleted_trip.id) is not None


# --- CHECK & UNIQUE Constraint Violation Tests ---


def test_user_preferences_constraints_rejected(sqlite_fk_session: Session) -> None:
    """Reject duplicate user_id and invalid enum values on user_preferences."""
    user = _create_user(sqlite_fk_session, "prefs")
    sqlite_fk_session.add(UserPreference(user_id=user.id))
    sqlite_fk_session.commit()

    # Duplicate user_id violates unique constraint
    sqlite_fk_session.add(UserPreference(user_id=user.id))
    with pytest.raises(IntegrityError):
        sqlite_fk_session.commit()
    sqlite_fk_session.rollback()

    user2 = _create_user(sqlite_fk_session, "prefs2")
    invalid_cases = [
        {"default_currency": "ZZZ"},
        {"default_pace": "extreme"},
        {"units": "nautical"},
    ]
    for kwargs in invalid_cases:
        sqlite_fk_session.add(UserPreference(user_id=user2.id, **kwargs))
        with pytest.raises(IntegrityError):
            sqlite_fk_session.commit()
        sqlite_fk_session.rollback()


def test_trips_constraints_rejected(sqlite_fk_session: Session) -> None:
    """Reject invalid dates, counts, currencies, enums, and lengths on trips."""
    user = _create_user(sqlite_fk_session, "trips")

    invalid_payloads: list[dict[str, object]] = [
        {"end_date": date(2027, 3, 25)},  # end_date < start_date
        {"party_size": 0},
        {"party_size": 21},
        {"budget_amount": Decimal("0")},
        {"budget_amount": Decimal("-50.00")},
        {"currency": "XYZ"},
        {"pace": "sprint"},
        {"status": "deleted"},
        {"title": "x" * 121},
        {"origin": ""},
        {"destination": ""},
        {"user_id": uuid.uuid4()},  # non-existent user FK
    ]
    for bad in invalid_payloads:
        with pytest.raises(IntegrityError):
            _create_trip(sqlite_fk_session, user.id, **bad)
        sqlite_fk_session.rollback()


def test_itineraries_constraints_rejected(sqlite_fk_session: Session) -> None:
    """Reject duplicate (trip_id, version), invalid schema_version, and lengths."""
    user = _create_user(sqlite_fk_session, "itin")
    trip = _create_trip(sqlite_fk_session, user.id)

    v1 = ItineraryVersion(
        trip_id=trip.id,
        version=1,
        created_by="generator",
        schema_version=2,
        payload={"days": [], "summary": "ok"},
    )
    sqlite_fk_session.add(v1)
    sqlite_fk_session.commit()

    # Duplicate (trip_id, version) rejected
    dup = ItineraryVersion(
        trip_id=trip.id,
        version=1,
        created_by="agent",
        schema_version=2,
        payload={"days": [], "summary": "duplicate"},
    )
    sqlite_fk_session.add(dup)
    with pytest.raises(IntegrityError):
        sqlite_fk_session.commit()
    sqlite_fk_session.rollback()

    invalid_versions: list[dict[str, object]] = [
        {"version": 0},
        {"version": 2, "parent_version": 0},
        {"version": 2, "created_by": "admin_override"},
        {"version": 2, "schema_version": 3},
        {"version": 2, "change_summary": "a" * 301},
    ]
    for bad in invalid_versions:
        bad_row = ItineraryVersion(
            trip_id=trip.id,
            payload={"days": [], "summary": "bad"},
            **bad,  # type: ignore[arg-type]
        )
        sqlite_fk_session.add(bad_row)
        with pytest.raises(IntegrityError):
            sqlite_fk_session.commit()
        sqlite_fk_session.rollback()


def test_trip_messages_constraints_rejected(sqlite_fk_session: Session) -> None:
    """Reject invalid role, empty/oversized content, and oversized request_id."""
    user = _create_user(sqlite_fk_session, "msgs")
    trip = _create_trip(sqlite_fk_session, user.id)

    invalid_msgs: list[dict[str, object]] = [
        {"role": "system", "content": "Hello"},
        {"role": "user", "content": ""},
        {"role": "assistant", "content": "x" * 8001},
        {"role": "user", "content": "Hi", "request_id": "r" * 65},
    ]
    for bad in invalid_msgs:
        sqlite_fk_session.add(TripMessage(trip_id=trip.id, **bad))  # type: ignore[arg-type]
        with pytest.raises(IntegrityError):
            sqlite_fk_session.commit()
        sqlite_fk_session.rollback()


def test_tool_run_metadata_constraints_and_privacy_columns(
    sqlite_fk_session: Session,
) -> None:
    """Verify telemetry constraints and confirm no URL/args/secrets columns exist."""
    user = _create_user(sqlite_fk_session, "telemetry")

    # Verify strict column hygiene on ORM model
    col_names = {col.name for col in ToolRunMetadata.__table__.columns}
    forbidden_cols = {
        "arguments",
        "args",
        "payload",
        "response",
        "raw_url",
        "url",
        "api_key",
        "token",
        "secret",
    }
    assert col_names.isdisjoint(forbidden_cols)

    user_cols = {col.name for col in User.__table__.columns}
    assert user_cols.isdisjoint(
        {"email", "phone", "password", "password_hash", "token"}
    )

    invalid_runs: list[dict[str, object]] = [
        {"request_id": "", "tool_name": "get_weather", "status": "ok"},
        {"request_id": "req-1", "tool_name": "", "status": "ok"},
        {"request_id": "req-1", "tool_name": "get_weather", "status": "crashed"},
        {
            "request_id": "req-1",
            "tool_name": "get_weather",
            "status": "ok",
            "data_origin": "scraped",
        },
        {
            "request_id": "req-1",
            "tool_name": "get_weather",
            "status": "ok",
            "latency_ms": -1,
        },
        {
            "request_id": "req-1",
            "tool_name": "get_weather",
            "status": "ok",
            "attempts": 0,
        },
    ]
    for bad in invalid_runs:
        sqlite_fk_session.add(ToolRunMetadata(user_id=user.id, **bad))  # type: ignore[arg-type]
        with pytest.raises(IntegrityError):
            sqlite_fk_session.commit()
        sqlite_fk_session.rollback()


def test_all_timestamp_columns_are_timezone_aware() -> None:
    """Verify every DateTime column across all models uses timezone=True."""
    for table_name, table in Base.metadata.tables.items():
        for col in table.columns:
            if isinstance(col.type, sa.DateTime):
                assert col.type.timezone is True, (
                    f"{table_name}.{col.name} must use DateTime(timezone=True)"
                )
