"""Data access repositories and query scoping helpers."""

from app.repositories.scoping import (
    find_unscoped_repository_functions,
    scoped,
    user_scoped,
)
from app.repositories.trips import (
    TripConflictError,
    TripSnapshot,
    create_trip,
    get_trip,
    list_trips,
    soft_delete_trip,
    update_trip_metadata,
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
    "TripConflictError",
    "TripSnapshot",
    "create_trip",
    "find_unscoped_repository_functions",
    "get_or_create_dev_user",
    "get_trip",
    "get_user_by_auth_subject",
    "get_user_by_id",
    "list_trips",
    "scoped",
    "soft_delete_trip",
    "touch_user_last_seen",
    "update_trip_metadata",
    "user_scoped",
]
