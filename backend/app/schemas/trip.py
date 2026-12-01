"""Trip intake and response schemas."""

from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, ClassVar, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)

from app.schemas.itinerary_v2 import (
    ItineraryDayV2,
    ItineraryV2,
    parse_itinerary_payload,
)
from app.schemas.provider import Provenance, SourceInfo, WeatherSummary

ALLOWED_CURRENCIES: frozenset[str] = frozenset(
    {"USD", "EUR", "GBP", "CAD", "AUD", "JPY", "INR", "CHF", "NZD", "SGD"}
)


class PacePreference(StrEnum):
    """Travel pace preference."""

    RELAXED = "relaxed"
    BALANCED = "balanced"
    PACKED = "packed"


class TimeOfDay(StrEnum):
    """Time of day for itinerary scheduling."""

    MORNING = "morning"
    AFTERNOON = "afternoon"
    EVENING = "evening"


class TripRequest(BaseModel):
    """Intake request contract for travel research and planning."""

    model_config = ConfigDict(extra="forbid")

    origin: str = Field(
        ...,
        min_length=1,
        max_length=100,
        description="Departure city or location",
    )
    destination: str = Field(
        ...,
        min_length=1,
        max_length=100,
        description="Destination city or region",
    )
    start_date: date = Field(..., description="Trip start date (ISO 8601)")
    end_date: date = Field(..., description="Trip end date (ISO 8601)")
    party_size: int = Field(
        default=1,
        ge=1,
        le=20,
        description="Number of travelers",
    )
    budget_amount: Decimal | None = Field(
        default=None,
        gt=Decimal("0"),
        le=Decimal("10000000"),
        description="Total budget amount",
    )
    currency: str | None = Field(
        default=None,
        description="ISO 4217 currency code",
    )
    interests: list[str] = Field(
        default_factory=list,
        max_length=10,
        description="Up to 10 travel interests",
    )
    pace: PacePreference = Field(
        default=PacePreference.BALANCED,
        description="Itinerary pace preference",
    )

    # Injectable today reference for deterministic testing
    _test_today: ClassVar[date | None] = None

    @classmethod
    def get_today(cls, info: ValidationInfo | None = None) -> date:
        """Return reference today date, supporting test injection and context."""
        if info is not None and info.context and "today" in info.context:
            return info.context["today"]
        if cls._test_today is not None:
            return cls._test_today
        return date.today()

    @classmethod
    def set_test_today(cls, today_date: date | None) -> None:
        """Set or reset reference today date for deterministic testing."""
        cls._test_today = today_date

    @field_validator("origin", "destination", mode="before")
    @classmethod
    def normalize_location_string(cls, v: object) -> object:
        """Trim, collapse consecutive whitespace, and reject blank location strings."""
        if isinstance(v, str):
            collapsed = " ".join(v.strip().split())
            if not collapsed:
                raise ValueError("Location string cannot be empty or whitespace only")
            return collapsed
        return v

    @field_validator("start_date", mode="after")
    @classmethod
    def validate_start_date_not_in_past(cls, v: date, info: ValidationInfo) -> date:
        """Validate that trip start date is not in the past."""
        today = cls.get_today(info)
        if v < today:
            raise ValueError("Start date cannot be in the past")
        return v

    @field_validator("currency", mode="before")
    @classmethod
    def validate_currency(cls, v: object) -> object:
        """Validate and normalize ISO currency code against allow-list."""
        if v is None:
            return None
        if not isinstance(v, str):
            raise ValueError("Currency must be a string")
        norm = v.strip().upper()
        if norm not in ALLOWED_CURRENCIES:
            sorted_allowed = sorted(ALLOWED_CURRENCIES)
            raise ValueError(
                f"Currency '{v}' is not supported. Allowed: {sorted_allowed}"
            )
        return norm

    @field_validator("interests", mode="before")
    @classmethod
    def normalize_interests(cls, v: object) -> list[str]:
        """Normalize interests: lowercase, collapse whitespace, and limit."""
        if not isinstance(v, list):
            return []
        cleaned: list[str] = []
        seen = set()
        for item in v:
            if isinstance(item, str):
                norm = " ".join(item.strip().split()).lower()
                if norm and len(norm) <= 40 and norm not in seen:
                    seen.add(norm)
                    cleaned.append(norm)
        return cleaned[:10]

    @model_validator(mode="after")
    def validate_trip_boundaries(self) -> "TripRequest":
        """Validate cross-field boundaries, contradictions, and range limits."""
        # 1. Origin and destination contradiction (case-insensitive)
        if self.origin.casefold() == self.destination.casefold():
            raise ValueError("Origin and destination cannot be identical")

        # 2. Date order validation
        if self.end_date < self.start_date:
            raise ValueError("End date must be on or after start date")

        # 3. Maximum trip length (30 days maximum for Phase 2)
        trip_duration_days = (self.end_date - self.start_date).days + 1
        if trip_duration_days > 30:
            msg = (
                f"Trip duration ({trip_duration_days} days) exceeds "
                "maximum limit of 30 days"
            )
            raise ValueError(msg)

        # 4. Currency / Budget coupling
        if self.budget_amount is not None and self.currency is None:
            raise ValueError(
                "Currency must be specified when budget_amount is provided"
            )
        if self.budget_amount is None and self.currency is not None:
            raise ValueError("Currency cannot be specified without budget_amount")

        return self


class ItineraryItem(BaseModel):
    """Scheduled activity item within an itinerary day (Legacy Schema v1)."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., min_length=1, max_length=150)
    time_of_day: TimeOfDay
    description: str = Field(..., max_length=500)
    provenance: Provenance = Field(default=Provenance.GENERATED_SUGGESTION)
    source_ref: str | None = Field(
        default=None, description="Optional citation or provider reference"
    )
    note: str | None = Field(default=None, description="Helpful tip or scheduling note")
    cost_estimate: str | None = Field(
        default=None,
        description=(
            "Categorized purely as an estimate or unknown. Never claims real-time "
            "booking prices."
        ),
    )

    @field_validator("provenance", mode="after")
    @classmethod
    def validate_item_provenance(cls, v: Provenance | None) -> Provenance:
        """Reject items with missing or invalid provenance."""
        if v is None or not isinstance(v, Provenance):
            raise ValueError("ItineraryItem must specify a valid Provenance")
        return v


# Legacy v1 model aliases
ItineraryItemV1 = ItineraryItem


class ItineraryDayV1(BaseModel):
    """Daily itinerary collection of activities (Legacy Schema v1)."""

    model_config = ConfigDict(extra="forbid")

    day_number: int = Field(..., ge=1)
    date: date
    items: list[ItineraryItem] = Field(default_factory=list)

    @field_validator("items", mode="after")
    @classmethod
    def validate_day_items_provenance(
        cls, v: list[ItineraryItem]
    ) -> list[ItineraryItem]:
        """Validate that each item in day has valid provenance."""
        for item in v:
            if getattr(item, "provenance", None) is None or not isinstance(
                item.provenance, Provenance
            ):
                raise ValueError("ItineraryDay items must specify a valid Provenance")
        return v


class ItineraryV1(BaseModel):
    """Complete generated itinerary (Legacy Schema v1)."""

    model_config = ConfigDict(extra="forbid")

    days: list[ItineraryDayV1] = Field(default_factory=list)
    summary: str = Field(..., max_length=500)
    warnings: list[str] = Field(
        default_factory=list,
        description="Planning warnings, data origin notices, and constraints",
    )

    @model_validator(mode="after")
    def validate_all_items_provenance(self) -> "ItineraryV1":
        """Ensure every activity item across all days has valid provenance."""
        for day in self.days:
            for item in day.items:
                if getattr(item, "provenance", None) is None or not isinstance(
                    item.provenance, Provenance
                ):
                    raise ValueError("Itinerary items must specify a valid Provenance")
        return self


# Primary itinerary exports point to Schema v2
ItineraryDay = ItineraryDayV2
Itinerary = ItineraryV2


class ToolActivity(BaseModel):
    """Sanitized human-readable audit entry of a tool execution for client response."""

    model_config = ConfigDict(extra="forbid")

    tool_label: str = Field(..., description="Human-readable tool label")
    status: str = Field(..., description="Sanitized execution status outcome")
    source: str = Field(..., description="Sanitized source provider name or base URL")
    fetched_at: datetime | None = Field(
        default=None, description="UTC timestamp when data was retrieved"
    )
    data_origin: str = Field(
        default="none",
        description="Origin classification of data payload (live, mock, or none)",
    )
    explanation: str = Field(
        ..., description="One-line safe explanation of why the tool ran"
    )

    @field_validator("fetched_at", mode="after")
    @classmethod
    def ensure_utc_timezone(cls, v: datetime | None) -> datetime | None:
        """Ensure fetched_at timestamp is timezone-aware UTC."""
        if v is None:
            return None
        if v.tzinfo is None:
            return v.replace(tzinfo=UTC)
        return v.astimezone(UTC)


class TripResponse(BaseModel):
    """Complete trip response contract including itinerary and weather."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    request: TripRequest
    itinerary: Itinerary
    weather: WeatherSummary | None = None
    sources: list[SourceInfo] = Field(default_factory=list)
    tool_activity: list[ToolActivity] = Field(
        default_factory=list, description="Sanitized tool execution audit entries"
    )
    warnings: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Workflow execution metadata including repair_attempts and run_status"
        ),
    )
    title: str | None = Field(
        default=None,
        max_length=120,
        description="Optional user-assigned title for saved trip",
    )
    status: Literal["active", "archived"] = Field(
        default="active",
        description="Lifecycle status of persisted trip",
    )
    created_at: datetime
    updated_at: datetime | None = Field(
        default=None,
        description="UTC timestamp of most recent trip metadata update",
    )

    @field_validator("itinerary", mode="before")
    @classmethod
    def ensure_itinerary_v2(cls, v: object) -> object:
        """Upgrade legacy v1 itinerary payloads to v2 in memory."""
        if isinstance(v, (dict, str)):
            return parse_itinerary_payload(v)
        return v

    @field_validator("created_at", mode="after")
    @classmethod
    def ensure_utc_timezone(cls, v: datetime) -> datetime:
        """Ensure created_at timestamp is timezone-aware UTC."""
        if v.tzinfo is None:
            return v.replace(tzinfo=UTC)
        return v.astimezone(UTC)

    @field_validator("updated_at", mode="after")
    @classmethod
    def ensure_updated_at_utc(cls, v: datetime | None) -> datetime | None:
        """Ensure optional updated_at timestamp is timezone-aware UTC."""
        if v is None:
            return None
        if v.tzinfo is None:
            return v.replace(tzinfo=UTC)
        return v.astimezone(UTC)


class TripSummaryItem(BaseModel):
    """Compact saved trip listing item compatible with Phase 2 frontend contract."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    title: str | None = Field(default=None, max_length=120)
    destination: str
    start_date: date
    end_date: date
    status: Literal["active", "archived"] = "active"
    created_at: datetime
    updated_at: datetime

    @field_validator("created_at", "updated_at", mode="after")
    @classmethod
    def ensure_timestamps_utc(cls, v: datetime) -> datetime:
        """Normalize summary timestamps to timezone-aware UTC."""
        if v.tzinfo is None:
            return v.replace(tzinfo=UTC)
        return v.astimezone(UTC)


class TripMetadataUpdate(BaseModel):
    """Restricted update payload for PATCH /api/trips/{id} (title and status only)."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(
        default=None,
        max_length=120,
        description="Optional trip title (send null to clear)",
    )
    status: Literal["active", "archived"] | None = Field(
        default=None,
        description="Trip lifecycle status ('active' or 'archived')",
    )
    expected_updated_at: datetime | None = Field(
        default=None,
        description=(
            "Optional optimistic concurrency timestamp token matching updated_at"
        ),
    )

    @field_validator("title", mode="before")
    @classmethod
    def validate_title_string(cls, v: object) -> object:
        """Trim non-null title strings and reject blank whitespace strings."""
        if isinstance(v, str):
            trimmed = " ".join(v.strip().split())
            if not trimmed:
                raise ValueError(
                    "Title cannot be blank; omit field or send null to clear"
                )
            if len(trimmed) > 120:
                raise ValueError("Title cannot exceed 120 characters")
            return trimmed
        return v

    @field_validator("expected_updated_at", mode="after")
    @classmethod
    def ensure_expected_updated_at_utc(cls, v: datetime | None) -> datetime | None:
        """Normalize optimistic concurrency token to timezone-aware UTC."""
        if v is None:
            return None
        if v.tzinfo is None:
            return v.replace(tzinfo=UTC)
        return v.astimezone(UTC)

    @model_validator(mode="after")
    def validate_updatable_fields_present(self) -> "TripMetadataUpdate":
        """Require at least one mutable metadata field ('title' or 'status')."""
        mutable_fields = {"title", "status"}
        if not (self.model_fields_set & mutable_fields):
            raise ValueError(
                "At least one mutable field ('title' or 'status') must be provided"
            )
        if "status" in self.model_fields_set and self.status is None:
            raise ValueError("Field 'status' cannot be null")
        return self
