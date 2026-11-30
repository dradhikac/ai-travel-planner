"""Unit and functional tests for user identity seam, dev mode, and query scoping."""

import uuid
from typing import Annotated

import pytest
import sqlalchemy as sa
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from app.api.deps import get_current_user
from app.core.config import Settings
from app.db.base import Base
from app.main import create_app
from app.models.user import User
from app.repositories.scoping import (
    find_unscoped_repository_functions,
    scoped,
    user_scoped,
)
from app.repositories.users import (
    DEV_AUTH_SUBJECT,
    DEV_DISPLAY_NAME,
    DEV_USER_ID,
    get_or_create_dev_user,
    get_user_by_auth_subject,
    get_user_by_id,
    touch_user_last_seen,
)
from app.schemas.auth import CurrentUser


@pytest.fixture
def memory_db_session() -> Session:
    """Provide isolated in-memory SQLite session with users table schema."""
    engine = sa.create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


# --- Settings & Startup Guard Tests ---


def test_settings_auth_mode_defaults_and_validation() -> None:
    """Default AUTH_MODE must be 'dev', and 'disabled-for-tests' must be valid."""
    default_settings = Settings()
    assert default_settings.AUTH_MODE == "dev"

    test_settings = Settings(AUTH_MODE="disabled-for-tests")
    assert test_settings.AUTH_MODE == "disabled-for-tests"

    with pytest.raises(ValidationError):
        Settings(AUTH_MODE="invalid-mode")  # type: ignore[arg-type]


def test_production_and_dev_auth_mode_refuses_to_start() -> None:
    """Settings and create_app must refuse to boot in production with dev auth."""
    with pytest.raises(ValidationError, match="AUTH_MODE 'dev' is strictly prohibited"):
        Settings(APP_ENV="production", AUTH_MODE="dev")

    # Production with valid auth mode should pass Settings validation
    prod_settings = Settings(APP_ENV="production", AUTH_MODE="disabled-for-tests")
    assert prod_settings.APP_ENV == "production"
    assert prod_settings.AUTH_MODE == "disabled-for-tests"

    # Verify create_app also enforces the guardrail
    prod_dev_settings = Settings.model_construct(
        APP_ENV="production",
        AUTH_MODE="dev",
        CORS_ORIGINS=["http://localhost:3000"],
    )
    with pytest.raises(RuntimeError, match="Application startup aborted"):
        create_app(settings=prod_dev_settings)


# --- Dev User Lifecycle & DB Repository Tests ---


def test_dev_user_created_once_and_reused(memory_db_session: Session) -> None:
    """get_or_create_dev_user must insert user on first call and reuse subsequently."""
    # First call: user row is created
    user1 = get_or_create_dev_user(memory_db_session)
    assert user1.id == DEV_USER_ID
    assert user1.auth_subject == DEV_AUTH_SUBJECT
    assert user1.display_name == DEV_DISPLAY_NAME
    first_created_at = user1.created_at
    first_last_seen = user1.last_seen_at

    # Check database count: exactly 1 user
    users_count = memory_db_session.scalar(sa.select(sa.func.count()).select_from(User))
    assert users_count == 1

    # Second call: existing user row is reused without duplicate key error
    user2 = get_or_create_dev_user(memory_db_session)
    assert user2.id == DEV_USER_ID
    assert user2.auth_subject == DEV_AUTH_SUBJECT
    assert user2.created_at == first_created_at
    assert user2.last_seen_at >= first_last_seen

    # Database count must still be exactly 1
    users_count_after = memory_db_session.scalar(
        sa.select(sa.func.count()).select_from(User)
    )
    assert users_count_after == 1


def test_user_repository_lookup_and_touch(memory_db_session: Session) -> None:
    """User repository helper lookups and touch_user_last_seen update timestamps."""
    created = get_or_create_dev_user(memory_db_session)

    # Lookup by ID
    found_by_id = get_user_by_id(memory_db_session, user_id=created.id)
    assert found_by_id is not None
    assert found_by_id.auth_subject == created.auth_subject

    # Lookup by non-existent ID
    random_id = uuid.uuid4()
    assert get_user_by_id(memory_db_session, user_id=random_id) is None

    # Lookup by subject
    found_by_sub = get_user_by_auth_subject(
        memory_db_session, auth_subject=DEV_AUTH_SUBJECT
    )
    assert found_by_sub is not None
    assert found_by_sub.id == created.id

    # Touch last seen
    prior_seen = created.last_seen_at
    touched = touch_user_last_seen(memory_db_session, user_id=created.id)
    assert touched is not None
    assert touched.last_seen_at >= prior_seen


# --- Dependency Behavior & Two Distinct Users Override Tests ---


def test_get_current_user_dev_mode_with_and_without_session(
    memory_db_session: Session,
) -> None:
    """get_current_user yields deterministic CurrentUser with or without DB session."""
    dev_settings = Settings(AUTH_MODE="dev")

    # With DB session: creates/updates in DB
    current_with_db = get_current_user(session=memory_db_session, settings=dev_settings)
    assert current_with_db.id == DEV_USER_ID
    assert current_with_db.auth_subject == DEV_AUTH_SUBJECT

    # Without DB session: returns deterministic static identity
    current_without_db = get_current_user(session=None, settings=dev_settings)
    assert current_without_db.id == DEV_USER_ID
    assert current_without_db.auth_subject == DEV_AUTH_SUBJECT


def test_get_current_user_disabled_for_tests_mode_raises_401() -> None:
    """In 'disabled-for-tests' mode, get_current_user raises 401 if not overridden."""
    test_settings = Settings(AUTH_MODE="disabled-for-tests")
    with pytest.raises(HTTPException) as exc_info:
        get_current_user(session=None, settings=test_settings)
    assert exc_info.value.status_code == 401
    assert "Authentication is disabled for tests" in exc_info.value.detail


def test_dependency_override_for_two_distinct_users() -> None:
    """Demonstrate test isolation by overriding get_current_user for two users."""
    test_app = FastAPI()

    @test_app.get("/api/test/identity")
    def identity_endpoint(
        user: Annotated[CurrentUser, Depends(get_current_user)],
    ) -> dict[str, str]:
        return {"user_id": str(user.id), "auth_subject": user.auth_subject}

    client = TestClient(test_app)

    user_a = CurrentUser(
        id=uuid.UUID("11111111-1111-1111-1111-111111111111"),
        auth_subject="auth0|user_alpha",
    )
    user_b = CurrentUser(
        id=uuid.UUID("22222222-2222-2222-2222-222222222222"),
        auth_subject="auth0|user_bravo",
    )

    # 1. Override for User A
    test_app.dependency_overrides[get_current_user] = lambda: user_a
    response_a = client.get("/api/test/identity")
    assert response_a.status_code == 200
    assert response_a.json() == {
        "user_id": "11111111-1111-1111-1111-111111111111",
        "auth_subject": "auth0|user_alpha",
    }

    # 2. Override for User B
    test_app.dependency_overrides[get_current_user] = lambda: user_b
    response_b = client.get("/api/test/identity")
    assert response_b.status_code == 200
    assert response_b.json() == {
        "user_id": "22222222-2222-2222-2222-222222222222",
        "auth_subject": "auth0|user_bravo",
    }


# --- Query Scoping Helper Tests ---


class MockBase(DeclarativeBase):
    pass


class MockTrip(MockBase):
    __tablename__ = "mock_trips"
    id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, nullable=False)
    title: Mapped[str] = mapped_column(sa.String, nullable=False)


class MockUnscoped(MockBase):
    __tablename__ = "mock_unscoped"
    id: Mapped[uuid.UUID] = mapped_column(sa.Uuid, primary_key=True)
    name: Mapped[str] = mapped_column(sa.String, nullable=False)


def test_scoped_helper_applies_where_clause() -> None:
    """scoped() must constrain query to target user_id."""
    target_user_id = uuid.UUID("33333333-3333-3333-3333-333333333333")

    # Automatic discovery from entity
    query = sa.select(MockTrip).where(MockTrip.title == "Kyoto Vacation")
    scoped_query = scoped(query, user_id=target_user_id)
    sql_str = str(scoped_query)
    assert "mock_trips.user_id = :user_id" in sql_str
    assert "mock_trips.title = :title" in sql_str

    # Explicit column provided
    query2 = sa.select(MockTrip)
    scoped_query2 = scoped(
        query2, user_id=target_user_id, user_id_column=MockTrip.user_id
    )
    assert "mock_trips.user_id = :user_id" in str(scoped_query2)


def test_scoped_helper_rejects_missing_user_id() -> None:
    """scoped() must reject None user_id with ValueError."""
    query = sa.select(MockTrip)
    with pytest.raises(ValueError, match="user_id must not be None"):
        scoped(query, user_id=None)  # type: ignore[arg-type]


def test_scoped_helper_rejects_table_without_user_id() -> None:
    """scoped() must raise ValueError if target entity lacks user_id column."""
    target_user_id = uuid.uuid4()
    query = sa.select(MockUnscoped)
    with pytest.raises(ValueError, match="lacks an entity or table with a 'user_id'"):
        scoped(query, user_id=target_user_id)


# --- Introspection Lint Test for Repositories Package ---


def test_repositories_package_user_scoping_introspection() -> None:
    """Verify that all user-scoped repository functions take user_id explicitly."""
    import app.repositories.users as users_module

    violations = find_unscoped_repository_functions(users_module)
    assert violations == [], f"Unscoped repository functions found: {violations}"


def test_introspection_lint_catches_non_compliant_function() -> None:
    """Verify that the lint validator detects and fails when user_id is omitted."""

    # 1. Test decorator rejects missing user_id at decoration time
    with pytest.raises(TypeError, match="lacks a required 'user_id' parameter"):

        @user_scoped
        def invalid_repository_function(session: Session, trip_id: uuid.UUID) -> None:
            pass

    # 2. Test introspection scanner flags tagged function if user_id is missing
    def unscoped_func(session: Session, trip_id: uuid.UUID) -> None:
        pass

    unscoped_func.__module__ = "app.repositories.trips"
    unscoped_func.__user_scoped__ = True

    class FakeRepoModule:
        bad_function = staticmethod(unscoped_func)

    violations = find_unscoped_repository_functions(FakeRepoModule)
    assert len(violations) == 1
    assert "lacks 'user_id' parameter" in violations[0][1]
