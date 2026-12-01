"""FastAPI route handlers for user-scoped trip planning and persistence."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.db.session import get_session
from app.schemas.auth import CurrentUser
from app.schemas.trip import (
    TripMetadataUpdate,
    TripRequest,
    TripResponse,
    TripSummaryItem,
)
from app.services.trips import (
    create_and_persist_trip,
    delete_owned_trip,
    format_etag,
    get_owned_trip,
    list_owned_trips,
    patch_owned_trip,
)

router = APIRouter(prefix="/api/trips", tags=["trips"])


@router.post(
    "",
    response_model=TripResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_trip_endpoint(
    payload: TripRequest,
    response: Response,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    session: Annotated[Session | None, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> TripResponse:
    """Generate a trip itinerary and persist Trip + Itinerary v1 atomically."""
    trip_response = await create_and_persist_trip(
        session,
        user_id=current_user.id,
        request=payload,
        settings=settings,
    )
    if trip_response.updated_at is not None:
        response.headers["ETag"] = format_etag(trip_response.updated_at)
    return trip_response


@router.get(
    "",
    response_model=list[TripSummaryItem],
    status_code=status.HTTP_200_OK,
)
def list_trips_endpoint(
    response: Response,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    session: Annotated[Session | None, Depends(get_session)],
    limit: int = Query(default=10, ge=1, le=50),
    cursor: str | None = Query(default=None),
    offset: int = Query(default=0, ge=0),
    include_archived: bool = Query(default=False),
) -> list[TripSummaryItem]:
    """List owned non-deleted trips newest first with cursor pagination headers."""
    items, next_cursor = list_owned_trips(
        session,
        user_id=current_user.id,
        limit=limit,
        cursor=cursor,
        offset=offset,
        include_archived=include_archived,
    )
    if next_cursor is not None:
        response.headers["X-Next-Cursor"] = next_cursor
        response.headers["X-Has-More"] = "true"
    else:
        response.headers["X-Has-More"] = "false"
    return items


@router.get(
    "/{trip_id}",
    response_model=TripResponse,
    status_code=status.HTTP_200_OK,
)
def get_trip_endpoint(
    trip_id: UUID,
    response: Response,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    session: Annotated[Session | None, Depends(get_session)],
) -> TripResponse:
    """Retrieve a single user-owned trip by UUID (404 if missing or unowned)."""
    trip_response = get_owned_trip(
        session,
        user_id=current_user.id,
        trip_id=trip_id,
    )
    if trip_response.updated_at is not None:
        response.headers["ETag"] = format_etag(trip_response.updated_at)
    return trip_response


@router.patch(
    "/{trip_id}",
    response_model=TripResponse,
    status_code=status.HTTP_200_OK,
)
def patch_trip_endpoint(
    trip_id: UUID,
    payload: TripMetadataUpdate,
    response: Response,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    session: Annotated[Session | None, Depends(get_session)],
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> TripResponse:
    """Update trip title or status with optional If-Match / updated_at check."""
    trip_response = patch_owned_trip(
        session,
        user_id=current_user.id,
        trip_id=trip_id,
        patch=payload,
        if_match=if_match,
    )
    if trip_response.updated_at is not None:
        response.headers["ETag"] = format_etag(trip_response.updated_at)
    return trip_response


@router.delete(
    "/{trip_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_trip_endpoint(
    trip_id: UUID,
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    session: Annotated[Session | None, Depends(get_session)],
) -> Response:
    """Soft-delete a user-owned trip (returns 204 or 404 if missing/unowned)."""
    delete_owned_trip(
        session,
        user_id=current_user.id,
        trip_id=trip_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
