"""User repository operations for identity subjects and audit timestamps."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.user import User
from app.repositories.scoping import user_scoped

DEV_AUTH_SUBJECT: str = "dev-local-user"
DEV_DISPLAY_NAME: str = "Local Dev User"
DEV_USER_ID: uuid.UUID = uuid.UUID("00000000-0000-0000-0000-000000000001")


@user_scoped
def get_user_by_id(session: Session, user_id: uuid.UUID) -> User | None:
    """Retrieve user entity by primary key ID."""
    return session.scalar(select(User).where(User.id == user_id))


def get_user_by_auth_subject(session: Session, auth_subject: str) -> User | None:
    """Retrieve user entity by external identity provider subject claim."""
    return session.scalar(select(User).where(User.auth_subject == auth_subject))


def get_or_create_dev_user(
    session: Session,
    auth_subject: str = DEV_AUTH_SUBJECT,
    display_name: str = DEV_DISPLAY_NAME,
    deterministic_id: uuid.UUID = DEV_USER_ID,
) -> User:
    """Retrieve deterministic development user, creating it on first use.

    Updates last_seen_at timestamp on each retrieval.
    WARNING: For local development and testing only. Never use in production.
    """
    user = get_user_by_auth_subject(session, auth_subject=auth_subject)
    now = datetime.now(UTC)
    if user is not None:
        user.last_seen_at = now
        session.add(user)
        session.commit()
        session.refresh(user)
        return user

    user = User(
        id=deterministic_id,
        auth_subject=auth_subject,
        display_name=display_name,
        created_at=now,
        last_seen_at=now,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


@user_scoped
def touch_user_last_seen(session: Session, user_id: uuid.UUID) -> User | None:
    """Update last_seen_at timestamp for the specified user."""
    user = get_user_by_id(session, user_id=user_id)
    if user is not None:
        user.last_seen_at = datetime.now(UTC)
        session.add(user)
        session.commit()
        session.refresh(user)
    return user
