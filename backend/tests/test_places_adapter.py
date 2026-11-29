"""Unit and integration tests for Geoapify Places adapter and search_places tool."""

import asyncio
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from app.agent.errors import ToolErrorCode
from app.agent.tools.contracts import ToolStatus
from app.agent.tools.places import search_places
from app.agent.tools.registry import (
    create_tool_registry,
    get_tool,
)
from app.core.config import Settings
from app.providers.base import PlacesRequest
from app.providers.errors import ErrorCode, ProviderError
from app.providers.geoapify.client import (
    CATEGORY_MAPPING,
    GEOAPIFY_ATTRIBUTION,
    GEOAPIFY_BASE_URL,
    GeoapifyPlacesAdapter,
    GeoapifyPlacesClient,
    normalize_place_name,
    resolve_geoapify_category,
)
from app.schemas.provider import Place, PlaceCategory, SourceInfo
from tests.contracts.adapter_contract import TrackingTransport

# --- 1. Place Model and Invariants ---


def test_place_model_fields_and_no_booking_fields() -> None:
    """Place model holds discovery metadata and forbids booking fields."""
    src = SourceInfo(
        provider="Geoapify",
        url=GEOAPIFY_BASE_URL,
        attribution=GEOAPIFY_ATTRIBUTION,
        fetched_at=datetime.now(UTC),
        data_origin="live",
    )
    place = Place(
        name="Musée du Louvre",
        category=PlaceCategory.CULTURE,
        latitude=48.8606,
        longitude=2.3376,
        address="Rue de Rivoli, 75001 Paris, France",
        source_id="place_louvre_123",
        source=src,
        attribution=GEOAPIFY_ATTRIBUTION,
        fetched_at=datetime.now(UTC),
        data_origin="live",
    )
    assert place.name == "Musée du Louvre"
    assert place.category == PlaceCategory.CULTURE
    assert place.source_id == "place_louvre_123"

    # Invariant: extra fields such as booking or price are forbidden
    with pytest.raises(ValidationError):
        Place(
            name="Test",
            category=PlaceCategory.ATTRACTION,
            latitude=0.0,
            longitude=0.0,
            source_id="id1",
            source=src,
            attribution="attr",
            fetched_at=datetime.now(UTC),
            data_origin="live",
            price_usd=50.0,  # forbidden
        )


# --- 2. Normalization & Category Mapping ---


def test_normalize_place_name() -> None:
    """Place name normalization strips punctuation, lowercases, and trims whitespace."""
    assert normalize_place_name("  Musée du Louvre!  ") == "musée du louvre"
    assert (
        normalize_place_name("Tour Eiffel (Eiffel Tower)") == "tour eiffel eiffel tower"
    )
    assert normalize_place_name("Café de Flore - Paris") == "café de flore  paris"


def test_category_mapping_known_categories() -> None:
    """Internal PlaceCategories map accurately to Geoapify category filters."""
    assert "tourism.attraction" in CATEGORY_MAPPING[PlaceCategory.ATTRACTION]
    assert "entertainment.culture" in CATEGORY_MAPPING[PlaceCategory.CULTURE]
    assert "leisure.park" in CATEGORY_MAPPING[PlaceCategory.NATURE]
    assert "catering.restaurant" in CATEGORY_MAPPING[PlaceCategory.FOOD]
    assert "building.historic" in CATEGORY_MAPPING[PlaceCategory.HISTORIC]
    assert "entertainment" in CATEGORY_MAPPING[PlaceCategory.ENTERTAINMENT]


def test_resolve_geoapify_category() -> None:
    """Geoapify category lists map to internal PlaceCategory enum."""
    assert (
        resolve_geoapify_category(["catering.restaurant", "catering.cafe"])
        == PlaceCategory.FOOD
    )
    assert (
        resolve_geoapify_category(["leisure.park", "natural"]) == PlaceCategory.NATURE
    )
    assert (
        resolve_geoapify_category(["building.historic", "heritage"])
        == PlaceCategory.HISTORIC
    )
    assert (
        resolve_geoapify_category(["entertainment.culture", "museum"])
        == PlaceCategory.CULTURE
    )
    assert (
        resolve_geoapify_category(["entertainment", "leisure"])
        == PlaceCategory.ENTERTAINMENT
    )
    assert resolve_geoapify_category(["tourism.attraction"]) == PlaceCategory.ATTRACTION


def test_interest_tags_and_uncertainty_notes() -> None:
    """User interest tags resolve to categories; unknown tags yield notes."""
    client = GeoapifyPlacesClient()

    # Known tags
    cats, filters, note = client._resolve_categories(["museum", "food", "parks"])
    assert PlaceCategory.CULTURE in cats
    assert PlaceCategory.FOOD in cats
    assert PlaceCategory.NATURE in cats
    assert len(filters) > 0
    assert note is None

    # Unknown tags
    cats, filters, note = client._resolve_categories(
        ["quantum_computing", "crypto_trading"]
    )
    assert len(cats) == 0
    assert len(filters) == 0
    assert note is not None
    assert "Unrecognized category tag(s)" in note

    # Mixed known and unknown
    cats, filters, note = client._resolve_categories(["art", "alien_sighting"])
    assert PlaceCategory.CULTURE in cats
    assert note is not None
    assert "alien_sighting" in note


# --- 3. De-duplication and Stable Ordering ---


def test_deduplication_and_stable_ordering() -> None:
    """De-duplicates by ID and name; preserves rank with name tie-break."""
    client = GeoapifyPlacesClient()
    src = SourceInfo(
        provider="Geoapify",
        url=GEOAPIFY_BASE_URL,
        attribution=GEOAPIFY_ATTRIBUTION,
        fetched_at=datetime.now(UTC),
        data_origin="live",
    )

    raw_features: list[dict[str, Any]] = [
        {
            "properties": {
                "name": "Musée du Louvre",
                "place_id": "id_001",
                "categories": ["tourism.attraction"],
                "lat": 48.8606,
                "lon": 2.3376,
            }
        },
        # Duplicate source_id
        {
            "properties": {
                "name": "Louvre Duplicate ID",
                "place_id": "id_001",
                "categories": ["tourism.attraction"],
                "lat": 48.8606,
                "lon": 2.3376,
            }
        },
        # Duplicate normalized name
        {
            "properties": {
                "name": "  musée du louvre!  ",
                "place_id": "id_002",
                "categories": ["tourism.attraction"],
                "lat": 48.8606,
                "lon": 2.3376,
            }
        },
        # Distinct place
        {
            "properties": {
                "name": "Tour Eiffel",
                "place_id": "id_003",
                "categories": ["tourism.attraction"],
                "lat": 48.8584,
                "lon": 2.2945,
            }
        },
    ]

    deduped = client._deduplicate_and_sort(raw_features, src, limit=10)
    assert len(deduped) == 2
    assert deduped[0].name == "Musée du Louvre"
    assert deduped[1].name == "Tour Eiffel"


# --- 4. Parameter Bounds Validation ---


def test_parameter_bounds_validation() -> None:
    """Validates latitude, longitude, radius_m, and limit before making requests."""
    adapter = GeoapifyPlacesAdapter(settings=Settings(PLACES_PROVIDER_MODE="mock"))

    # Invalid latitude
    with pytest.raises(ProviderError) as exc:
        asyncio.run(adapter.search_places(latitude=95.0, longitude=2.35))
    assert exc.value.code == ErrorCode.INVALID_REQUEST

    # Invalid longitude
    with pytest.raises(ProviderError) as exc:
        asyncio.run(adapter.search_places(latitude=48.85, longitude=190.0))
    assert exc.value.code == ErrorCode.INVALID_REQUEST

    # Invalid radius (< 100m or > 25000m)
    with pytest.raises(ProviderError) as exc:
        asyncio.run(adapter.search_places(latitude=48.85, longitude=2.35, radius_m=50))
    assert exc.value.code == ErrorCode.INVALID_REQUEST

    with pytest.raises(ProviderError) as exc:
        asyncio.run(
            adapter.search_places(latitude=48.85, longitude=2.35, radius_m=30000)
        )
    assert exc.value.code == ErrorCode.INVALID_REQUEST

    # Invalid limit (< 1 or > 20)
    with pytest.raises(ProviderError) as exc:
        asyncio.run(adapter.search_places(latitude=48.85, longitude=2.35, limit=0))
    assert exc.value.code == ErrorCode.INVALID_REQUEST

    with pytest.raises(ProviderError) as exc:
        asyncio.run(adapter.search_places(latitude=48.85, longitude=2.35, limit=25))
    assert exc.value.code == ErrorCode.INVALID_REQUEST


# --- 5. Mock Mode & Offline Fixtures ---


def test_mock_mode_deterministic_labelling() -> None:
    """Mock mode returns fixtures labelled data_origin='mock'."""
    adapter = GeoapifyPlacesAdapter(
        settings=Settings(PROVIDER_MODE="mock", PLACES_PROVIDER_MODE="mock")
    )
    res = asyncio.run(
        adapter.call(PlacesRequest(latitude=48.8566, longitude=2.3522, limit=5))
    )
    assert res.outcome == "ok"
    assert res.data is not None
    assert res.data_origin == "mock"
    assert res.source.data_origin == "mock"
    assert res.data.count > 0
    assert "Geoapify" in res.source.provider
    assert "OpenStreetMap" in res.source.attribution


# --- 6. Provider Errors & Key Absence ---


def test_no_key_in_live_mode_reports_unavailable() -> None:
    """Without GEOAPIFY_API_KEY, adapter is marked unavailable and raises error."""
    settings = Settings(
        PROVIDER_MODE="live",
        PLACES_PROVIDER_MODE="live",
        GEOAPIFY_API_KEY=None,
    )
    adapter = GeoapifyPlacesAdapter(settings=settings)
    assert adapter.is_available() is False

    with pytest.raises(ProviderError) as exc:
        asyncio.run(adapter.search_places(latitude=48.85, longitude=2.35))
    assert exc.value.code == ErrorCode.AUTHENTICATION_FAILED
    assert "missing" in exc.value.message.lower()


def test_live_api_http_errors_classified() -> None:
    """HTTP errors are classified into standardized ErrorCode values."""
    cfg = Settings(
        PROVIDER_MODE="live",
        PLACES_PROVIDER_MODE="live",
        GEOAPIFY_API_KEY="test-key",
        GEOAPIFY_MAX_RETRIES=0,
    )

    # 429 Rate Limited
    transport_429 = TrackingTransport(
        status_code=429, json_data={"message": "Too Many Requests"}
    )
    adapter_429 = GeoapifyPlacesAdapter(settings=cfg, transport=transport_429)
    with pytest.raises(ProviderError) as exc:
        asyncio.run(adapter_429.search_places(latitude=48.85, longitude=2.35))
    assert exc.value.code == ErrorCode.RATE_LIMITED
    assert exc.value.retryable is True

    # 401 Unauthorized
    transport_401 = TrackingTransport(
        status_code=401, json_data={"message": "Unauthorized"}
    )
    adapter_401 = GeoapifyPlacesAdapter(settings=cfg, transport=transport_401)
    with pytest.raises(ProviderError) as exc:
        asyncio.run(adapter_401.search_places(latitude=48.85, longitude=2.35))
    assert exc.value.code == ErrorCode.AUTHENTICATION_FAILED
    assert exc.value.retryable is False

    # 500 Server Error
    transport_500 = TrackingTransport(
        status_code=500, text_data="Internal Server Error"
    )
    adapter_500 = GeoapifyPlacesAdapter(settings=cfg, transport=transport_500)
    with pytest.raises(ProviderError) as exc:
        asyncio.run(adapter_500.search_places(latitude=48.85, longitude=2.35))
    assert exc.value.code == ErrorCode.UNKNOWN_FAILURE
    assert exc.value.retryable is True


# --- 7. Tool Execution & Registry ---


def test_tool_search_places_success() -> None:
    """Tool returns ToolResult with status OK and serialized places payload."""
    adapter = GeoapifyPlacesAdapter(settings=Settings(PLACES_PROVIDER_MODE="mock"))
    res = search_places(
        latitude=48.8566,
        longitude=2.3522,
        radius_m=5000,
        categories=["attraction"],
        limit=5,
        client=adapter,
    )
    assert res.tool_name == "search_places"
    assert res.status == ToolStatus.OK
    assert res.data is not None
    assert "places" in res.data
    assert len(res.data["places"]) > 0


def test_tool_search_places_empty() -> None:
    """Tool returns ToolResult with status EMPTY when zero places match."""
    transport = TrackingTransport(
        status_code=200, json_data={"type": "FeatureCollection", "features": []}
    )
    cfg = Settings(
        PROVIDER_MODE="live",
        PLACES_PROVIDER_MODE="live",
        GEOAPIFY_API_KEY="test-key",
        GEOAPIFY_MAX_RETRIES=0,
    )
    adapter = GeoapifyPlacesAdapter(settings=cfg, transport=transport)
    res = search_places(
        latitude=48.8566,
        longitude=2.3522,
        client=adapter,
    )
    assert res.status == ToolStatus.EMPTY
    assert res.data is not None
    assert res.data["places"] == []


def test_tool_search_places_unavailable_safe_message() -> None:
    """When adapter is unavailable, tool degrades to status ERROR (never raises)."""
    cfg = Settings(
        PROVIDER_MODE="live",
        PLACES_PROVIDER_MODE="live",
        GEOAPIFY_API_KEY=None,
    )
    adapter = GeoapifyPlacesAdapter(settings=cfg)
    res = search_places(
        latitude=48.8566,
        longitude=2.3522,
        client=adapter,
    )
    assert res.status == ToolStatus.ERROR
    assert res.error_code == ToolErrorCode.PROVIDER_UNAVAILABLE
    assert (
        "credentials" in res.safe_message.lower()
        or "unavailable" in res.safe_message.lower()
    )


def test_tool_search_places_invalid_arguments() -> None:
    """Invalid arguments return ToolResult with status ERROR."""
    res = search_places(latitude=95.0, longitude=2.35)  # lat out of bounds
    assert res.status == ToolStatus.ERROR
    assert res.error_code == ToolErrorCode.INVALID_ARGUMENTS


def test_tool_registry_contains_four_tools() -> None:
    """TOOL_REGISTRY contains exactly four registered tools."""
    registry = create_tool_registry()
    expected_tools = {
        "geocode_destination",
        "get_weather",
        "get_route_context",
        "search_places",
    }
    assert set(registry.keys()) == expected_tools
    assert len(registry) == 4

    # Verify tool description matches requirement
    places_tool = registry["search_places"]
    assert "nearby attractions by category" in places_tool.description
    assert "does not return opening hours" in places_tool.description


def test_tool_aliases_include_places() -> None:
    """Tool aliases resolve places variants to search_places."""
    assert get_tool("places").name == "search_places"
    assert get_tool("search_places").name == "search_places"
    assert get_tool("places_tool").name == "search_places"
    assert get_tool("attractions").name == "search_places"
