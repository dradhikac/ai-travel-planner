"""FastAPI dependencies for user authentication, identity, and query scoping."""

from typing import Annotated

from fastapi import Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.session import get_session
from app.repositories.users import (
    DEV_AUTH_SUBJECT,
    DEV_USER_ID,
    get_or_create_dev_user,
)
from app.schemas.auth import CurrentUser


def get_current_user(
    session: Annotated[Session | None, Depends(get_session)] = None,
    settings: Annotated[Settings, Depends(get_settings)] = None,
) -> CurrentUser:
    """Retrieve the currently authenticated user principal.

    In 'dev' mode:
        Returns a single deterministic local development user. If an active
        database session is present, the user row is created on first use and
        reused thereafter. If no database session is present (e.g. unconfigured DB),
        a deterministic static CurrentUser is returned.

    In 'disabled-for-tests' mode:
        Raises 401 Unauthorized unless overridden by test fixtures via
        app.dependency_overrides[get_current_user].

    CRITICAL SECURITY NOTICE:
        'dev' mode provides NO authentication, password checking, or token
        verification. It is strictly a local developer convenience seam.
        The application unconditionally refuses to run if APP_ENV='production'
        and AUTH_MODE='dev'.
    """
    if settings is None:
        settings = get_settings()

    auth_mode = settings.AUTH_MODE

    if auth_mode == "dev":
        if session is not None:
            user = get_or_create_dev_user(session)
            return CurrentUser(id=user.id, auth_subject=user.auth_subject)
        # If no database is configured, yield deterministic dev user
        return CurrentUser(id=DEV_USER_ID, auth_subject=DEV_AUTH_SUBJECT)

    if auth_mode == "disabled-for-tests":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=(
                "Authentication is disabled for tests. "
                "The get_current_user dependency must be explicitly overridden."
            ),
        )

    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail=f"Unsupported AUTH_MODE: {auth_mode}",
    )
