"""Data access repositories and query scoping helpers."""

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

__all__ = [
    "DEV_AUTH_SUBJECT",
    "DEV_DISPLAY_NAME",
    "DEV_USER_ID",
    "find_unscoped_repository_functions",
    "get_or_create_dev_user",
    "get_user_by_auth_subject",
    "get_user_by_id",
    "scoped",
    "touch_user_last_seen",
    "user_scoped",
]
