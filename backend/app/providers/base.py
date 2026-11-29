"""Base ProviderAdapter interface and standard AdapterResult envelope."""

from abc import ABC, abstractmethod
from datetime import UTC, date, datetime
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.provider import SourceInfo

RequestT = TypeVar("RequestT")
DataT = TypeVar("DataT")


class AdapterResult(BaseModel, Generic[DataT]):
    """Standardized envelope for provider adapter execution results."""

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid")

    data: DataT | None = Field(
        default=None,
        description="Normalized domain payload or None on empty outcome.",
    )
    outcome: Literal["ok", "empty"] = Field(
        ...,
        description=(
            "Outcome classification: 'ok' for payload, 'empty' for zero results."
        ),
    )
    source: SourceInfo = Field(
        ...,
        description="Provider source, attribution, and provenance metadata.",
    )
    fetched_at: datetime = Field(
        ...,
        description="Timezone-aware UTC timestamp of actual response receipt.",
    )
    data_origin: Literal["live", "mock"] = Field(
        ...,
        description=(
            "Origin indicator: 'live' from network API or 'mock' from local fixture."
        ),
    )
    attempts: int = Field(
        default=1,
        ge=1,
        description="Number of attempts performed (initial call plus retries).",
    )
    latency_ms: float = Field(
        default=0.0,
        ge=0.0,
        description="Total round-trip latency in milliseconds.",
    )

    @field_validator("fetched_at", mode="after")
    @classmethod
    def ensure_utc_timezone(cls, v: datetime) -> datetime:
        """Ensure fetched_at timestamp is timezone-aware UTC."""
        if v.tzinfo is None:
            return v.replace(tzinfo=UTC)
        return v.astimezone(UTC)


class GeocodeRequest(BaseModel):
    """Typed request parameters for geocoding capabilities."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(..., min_length=1, description="Location query string")
    count: int = Field(default=5, ge=1, le=20, description="Max results")
    language: str = Field(default="en", description="Preferred language code")


class WeatherRequest(BaseModel):
    """Typed request parameters for weather forecast capabilities."""

    model_config = ConfigDict(extra="forbid")

    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    start_date: date
    end_date: date
    location_name: str = Field(default="Destination")


class RouteRequest(BaseModel):
    """Typed request parameters for routing context capabilities."""

    model_config = ConfigDict(extra="forbid")

    origin: tuple[float, float]
    destination: tuple[float, float]
    mode: str = Field(default="walking")


class PlacesRequest(BaseModel):
    """Typed request parameters for places search capabilities."""

    model_config = ConfigDict(extra="forbid")

    latitude: float = Field(
        ..., ge=-90.0, le=90.0, description="Center latitude coordinate"
    )
    longitude: float = Field(
        ..., ge=-180.0, le=180.0, description="Center longitude coordinate"
    )
    radius_m: int = Field(
        default=5000, ge=100, le=25000, description="Search radius in meters"
    )
    categories: list[str] | None = Field(
        default=None, description="Optional category filters"
    )
    limit: int = Field(default=10, ge=1, le=20, description="Max results cap")


class ProviderAdapter(ABC, Generic[RequestT, DataT]):
    """Abstract base class for external provider client adapters."""

    name: str
    capability: str
    source: SourceInfo
    timeout: float

    @abstractmethod
    def is_available(self) -> bool:
        """Check whether the adapter is operational and all credentials are present.

        Returns:
            False when a required secret or configuration key is missing.
        """
        ...

    @abstractmethod
    async def call(self, request: RequestT) -> AdapterResult[DataT]:
        """Execute request, normalize payload, and return AdapterResult envelope.

        Raises:
            ProviderError: On any network, timeout, auth, or response error.
        """
        ...
