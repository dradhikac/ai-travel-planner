"""Reusable contract test harness and test factories for ProviderAdapters."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.providers.base import (
    AdapterResult,
    GeocodeRequest,
    PlacesRequest,
    ProviderAdapter,
    RouteRequest,
    WeatherRequest,
)
from app.providers.errors import ErrorCode, ProviderError
from app.providers.geoapify.client import GeoapifyPlacesAdapter
from app.providers.open_meteo.client import (
    OpenMeteoGeocodingAdapter,
    OpenMeteoWeatherAdapter,
)
from app.providers.openrouteservice.client import OpenRouteServiceRoutingAdapter
from app.schemas.provider import PlacesResult, RouteSummary, SourceInfo, WeatherSummary


class TrackingTransport(httpx.AsyncBaseTransport):
    """Async test transport recording call count and returning predetermined results."""

    def __init__(
        self,
        status_code: int = 200,
        json_data: Any = None,
        text_data: str | None = None,
        headers: dict[str, str] | None = None,
        exc: Exception | None = None,
    ) -> None:
        self.status_code = status_code
        self.json_data = json_data
        self.text_data = text_data
        self.headers = headers or {}
        self.exc = exc
        self.call_count = 0
        self.requests: list[httpx.Request] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.call_count += 1
        self.requests.append(request)

        if self.exc:
            raise self.exc

        resp_headers = dict(self.headers)
        if self.json_data is not None:
            import json

            content = json.dumps(self.json_data).encode("utf-8")
            resp_headers.setdefault("content-type", "application/json")
        elif self.text_data is not None:
            content = self.text_data.encode("utf-8")
            resp_headers.setdefault("content-type", "text/plain")
        else:
            content = b""

        return httpx.Response(
            status_code=self.status_code,
            headers=resp_headers,
            content=content,
            request=request,
        )


@dataclass
class AdapterTestFactory:
    """Factory bundling configuration and sample payloads for contract testing."""

    name: str
    capability: str
    requires_api_key: bool
    valid_request: Any
    invalid_request: Any
    sample_success_body: dict[str, Any]
    sample_empty_body: dict[str, Any]
    expected_data_type: type
    create_adapter: Callable[
        [httpx.AsyncBaseTransport | None, Settings | None],
        ProviderAdapter[Any, Any],
    ]


# --- 1. Open-Meteo Geocoding Factory ---

GEOCODE_SAMPLE_SUCCESS: dict[str, Any] = {
    "results": [
        {
            "id": 2988507,
            "name": "Paris",
            "latitude": 48.85341,
            "longitude": 2.3488,
            "country_code": "FR",
            "timezone": "Europe/Paris",
            "country": "France",
            "admin1": "Île-de-France",
        }
    ]
}

GEOCODE_SAMPLE_EMPTY: dict[str, Any] = {"results": []}


def create_geocoding_adapter(
    transport: httpx.AsyncBaseTransport | None = None,
    settings: Settings | None = None,
) -> OpenMeteoGeocodingAdapter:
    cfg = settings or Settings(
        PROVIDER_MODE="live",
        OPEN_METEO_MAX_RETRIES=0,
    )
    return OpenMeteoGeocodingAdapter(
        transport=transport,
        settings=cfg,
    )


GEOCODE_FACTORY = AdapterTestFactory(
    name="open_meteo_geocoding",
    capability="geocode",
    requires_api_key=False,
    valid_request=GeocodeRequest(query="Paris", count=1),
    invalid_request="",
    sample_success_body=GEOCODE_SAMPLE_SUCCESS,
    sample_empty_body=GEOCODE_SAMPLE_EMPTY,
    expected_data_type=list,
    create_adapter=create_geocoding_adapter,
)


# --- 2. Open-Meteo Weather Factory ---

WEATHER_SAMPLE_SUCCESS: dict[str, Any] = {
    "latitude": 48.85,
    "longitude": 2.35,
    "timezone": "Europe/Paris",
    "daily": {
        "time": ["2026-06-10", "2026-06-11"],
        "temperature_2m_max": [22.5, 24.0],
        "temperature_2m_min": [14.0, 15.5],
        "precipitation_probability_max": [65, 20],
        "precipitation_sum": [4.2, 0.0],
        "weather_code": [61, 1],
    },
}

WEATHER_SAMPLE_EMPTY: dict[str, Any] = {
    "latitude": 48.85,
    "longitude": 2.35,
    "timezone": "Europe/Paris",
    "daily": {
        "time": [],
        "temperature_2m_max": [],
        "temperature_2m_min": [],
        "precipitation_probability_max": [],
        "precipitation_sum": [],
        "weather_code": [],
    },
}


def create_weather_adapter(
    transport: httpx.AsyncBaseTransport | None = None,
    settings: Settings | None = None,
) -> OpenMeteoWeatherAdapter:
    cfg = settings or Settings(
        PROVIDER_MODE="live",
        OPEN_METEO_MAX_RETRIES=0,
    )
    return OpenMeteoWeatherAdapter(
        transport=transport,
        settings=cfg,
    )


WEATHER_FACTORY = AdapterTestFactory(
    name="open_meteo_weather",
    capability="weather",
    requires_api_key=False,
    valid_request=WeatherRequest(
        latitude=48.8566,
        longitude=2.3522,
        start_date=date(2026, 6, 10),
        end_date=date(2026, 6, 11),
    ),
    invalid_request={
        "latitude": 999.0,
        "longitude": 2.3522,
        "start_date": date(2026, 6, 10),
        "end_date": date(2026, 6, 11),
    },
    sample_success_body=WEATHER_SAMPLE_SUCCESS,
    sample_empty_body=WEATHER_SAMPLE_EMPTY,
    expected_data_type=WeatherSummary,
    create_adapter=create_weather_adapter,
)


# --- 3. OpenRouteService Routing Factory ---

ROUTING_SAMPLE_SUCCESS: dict[str, Any] = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "properties": {
                "summary": {
                    "distance": 3200.0,
                    "duration": 2400.0,
                }
            },
            "geometry": {
                "coordinates": [[2.3522, 48.8566], [2.2945, 48.8584]],
                "type": "LineString",
            },
        }
    ],
}

ROUTING_SAMPLE_EMPTY: dict[str, Any] = {
    "type": "FeatureCollection",
    "features": [],
}


def create_routing_adapter(
    transport: httpx.AsyncBaseTransport | None = None,
    settings: Settings | None = None,
) -> OpenRouteServiceRoutingAdapter:
    cfg = settings or Settings(
        PROVIDER_MODE="live",
        ROUTING_PROVIDER_MODE="live",
        OPENROUTESERVICE_API_KEY="test-contract-api-key",
        OPENROUTESERVICE_MAX_RETRIES=0,
    )
    return OpenRouteServiceRoutingAdapter(
        transport=transport,
        settings=cfg,
    )


ROUTING_FACTORY = AdapterTestFactory(
    name="openrouteservice_routing",
    capability="route",
    requires_api_key=True,
    valid_request=RouteRequest(
        origin=(48.8566, 2.3522),
        destination=(48.8584, 2.2945),
        mode="walking",
    ),
    invalid_request=RouteRequest(
        origin=(48.8566, 2.3522),
        destination=(48.8566, 2.3522),
        mode="walking",
    ),
    sample_success_body=ROUTING_SAMPLE_SUCCESS,
    sample_empty_body=ROUTING_SAMPLE_EMPTY,
    expected_data_type=RouteSummary,
    create_adapter=create_routing_adapter,
)

# --- 4. Geoapify Places Factory ---

PLACES_SAMPLE_SUCCESS: dict[str, Any] = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "properties": {
                "name": "Musée du Louvre",
                "categories": [
                    "tourism",
                    "tourism.attraction",
                    "entertainment.culture",
                ],
                "lat": 48.8606,
                "lon": 2.3376,
                "formatted": "Musée du Louvre, Rue de Rivoli, 75001 Paris, France",
                "place_id": "geoapify_place_louvre_001",
            },
            "geometry": {
                "type": "Point",
                "coordinates": [2.3376, 48.8606],
            },
        }
    ],
}

PLACES_SAMPLE_EMPTY: dict[str, Any] = {
    "type": "FeatureCollection",
    "features": [],
}


def create_places_adapter(
    transport: httpx.AsyncBaseTransport | None = None,
    settings: Settings | None = None,
) -> GeoapifyPlacesAdapter:
    cfg = settings or Settings(
        PROVIDER_MODE="live",
        PLACES_PROVIDER_MODE="live",
        GEOAPIFY_API_KEY="test-contract-api-key",
        GEOAPIFY_MAX_RETRIES=0,
    )
    return GeoapifyPlacesAdapter(
        transport=transport,
        settings=cfg,
    )


PLACES_FACTORY = AdapterTestFactory(
    name="geoapify_places",
    capability="places",
    requires_api_key=True,
    valid_request=PlacesRequest(
        latitude=48.8566,
        longitude=2.3522,
        radius_m=5000,
        categories=["attraction"],
        limit=10,
    ),
    invalid_request={"latitude": 999.0, "longitude": 2.3522},
    sample_success_body=PLACES_SAMPLE_SUCCESS,
    sample_empty_body=PLACES_SAMPLE_EMPTY,
    expected_data_type=PlacesResult,
    create_adapter=create_places_adapter,
)

ALL_ADAPTER_FACTORIES: list[AdapterTestFactory] = [
    GEOCODE_FACTORY,
    WEATHER_FACTORY,
    ROUTING_FACTORY,
    PLACES_FACTORY,
]


# --- Reusable Contract Assertions ---


async def assert_contract_success_envelope(
    factory: AdapterTestFactory,
) -> None:
    """Verify success normalization and envelope fields present."""
    transport = TrackingTransport(
        status_code=200,
        json_data=factory.sample_success_body,
    )
    adapter = factory.create_adapter(transport, None)

    result = await adapter.call(factory.valid_request)

    assert isinstance(result, AdapterResult)
    assert result.outcome == "ok"
    assert result.data is not None
    assert isinstance(result.data, factory.expected_data_type)
    assert isinstance(result.source, SourceInfo)
    assert bool(result.source.provider)
    assert bool(result.source.attribution)
    assert result.fetched_at is not None
    assert result.fetched_at.tzinfo is not None
    assert result.data_origin == "live"
    assert result.attempts >= 1
    assert result.latency_ms >= 0.0


async def assert_contract_empty_result(
    factory: AdapterTestFactory,
) -> None:
    """Verify empty result outcome with outcome='empty' and data=None."""
    transport = TrackingTransport(
        status_code=200,
        json_data=factory.sample_empty_body,
    )
    adapter = factory.create_adapter(transport, None)

    result = await adapter.call(factory.valid_request)

    assert isinstance(result, AdapterResult)
    assert result.outcome == "empty"
    assert result.data is None
    assert result.source is not None
    assert result.fetched_at is not None
    assert result.fetched_at.tzinfo is not None


async def assert_contract_timeout(
    factory: AdapterTestFactory,
) -> None:
    """Verify timeout translates to ProviderError with code=TIMEOUT."""
    transport = TrackingTransport(
        exc=httpx.TimeoutException("Mocked socket timeout"),
    )
    adapter = factory.create_adapter(transport, None)

    with pytest.raises(ProviderError) as exc_info:
        await adapter.call(factory.valid_request)

    assert exc_info.value.code == ErrorCode.TIMEOUT


async def assert_contract_rate_limited(
    factory: AdapterTestFactory,
) -> None:
    """Verify HTTP 429 translates to ProviderError with code=RATE_LIMITED."""
    transport = TrackingTransport(
        status_code=429,
        text_data="Rate limit exceeded",
        headers={"Retry-After": "10"},
    )
    adapter = factory.create_adapter(transport, None)

    with pytest.raises(ProviderError) as exc_info:
        await adapter.call(factory.valid_request)

    assert exc_info.value.code == ErrorCode.RATE_LIMITED


async def assert_contract_auth_failure_one_attempt(
    factory: AdapterTestFactory,
) -> None:
    """Verify HTTP 401/403 yields AUTHENTICATION_FAILED with exactly one attempt."""
    transport = TrackingTransport(
        status_code=401,
        text_data="Unauthorized client request",
    )
    adapter = factory.create_adapter(transport, None)

    with pytest.raises(ProviderError) as exc_info:
        await adapter.call(factory.valid_request)

    assert exc_info.value.code == ErrorCode.AUTHENTICATION_FAILED
    assert exc_info.value.retryable is False
    assert transport.call_count == 1


async def assert_contract_malformed_body(
    factory: AdapterTestFactory,
) -> None:
    """Verify unparseable response yields INVALID_RESPONSE."""
    transport = TrackingTransport(
        status_code=200,
        text_data="<html><head>Not JSON</head></html>",
        headers={"content-type": "text/html"},
    )
    adapter = factory.create_adapter(transport, None)

    with pytest.raises(ProviderError) as exc_info:
        await adapter.call(factory.valid_request)

    assert exc_info.value.code == ErrorCode.INVALID_RESPONSE


async def assert_contract_invalid_input_rejected_before_request(
    factory: AdapterTestFactory,
) -> None:
    """Verify invalid input is rejected before making any network call."""
    transport = TrackingTransport(
        status_code=200,
        json_data=factory.sample_success_body,
    )
    adapter = factory.create_adapter(transport, None)

    with pytest.raises((ProviderError, ValueError, ValidationError)) as exc_info:
        await adapter.call(factory.invalid_request)

    if isinstance(exc_info.value, ProviderError):
        assert exc_info.value.code in (
            ErrorCode.INVALID_REQUEST,
            ErrorCode.INVALID_RESPONSE,
        )

    # ZERO network requests must have been made
    assert transport.call_count == 0


async def assert_contract_planted_secret_not_leaked(
    factory: AdapterTestFactory,
) -> None:
    """Verify planted credentials and query strings are stripped from safe messages."""
    secret_key = "sk-testsecretkey1234567890abcdef"
    secret_query = "?api_key=SECRET_TOKEN_99999"
    planted_body = {
        "error": f"Failed with {secret_key} accessing https://api.example.com/v1{secret_query}"
    }

    transport = TrackingTransport(
        status_code=500,
        json_data=planted_body,
    )
    adapter = factory.create_adapter(transport, None)

    with pytest.raises(ProviderError) as exc_info:
        await adapter.call(factory.valid_request)

    err = exc_info.value
    safe_msg = err.safe_message or ""
    assert secret_key not in safe_msg
    assert "SECRET_TOKEN_99999" not in safe_msg
    assert "?api_key=" not in safe_msg


async def assert_contract_mock_mode_labelled_mock(
    factory: AdapterTestFactory,
) -> None:
    """Verify adapter operating in mock mode labels results with data_origin='mock'."""
    mock_settings = Settings(
        PROVIDER_MODE="mock",
        ROUTING_PROVIDER_MODE="mock",
    )
    adapter = factory.create_adapter(None, mock_settings)

    result = await adapter.call(factory.valid_request)

    assert result.data_origin == "mock"
    assert result.source.data_origin == "mock"


def assert_contract_is_available(
    factory: AdapterTestFactory,
) -> None:
    """Verify is_available() returns False when required credentials are missing."""
    if factory.requires_api_key:
        settings_no_key = Settings(
            PROVIDER_MODE="live",
            ROUTING_PROVIDER_MODE="live",
            OPENROUTESERVICE_API_KEY=None,
            PLACES_PROVIDER_MODE="live",
            GEOAPIFY_API_KEY=None,
        )
        adapter_no_key = factory.create_adapter(None, settings_no_key)
        assert adapter_no_key.is_available() is False

        settings_with_key = Settings(
            PROVIDER_MODE="live",
            ROUTING_PROVIDER_MODE="live",
            OPENROUTESERVICE_API_KEY="valid-key-value",
            PLACES_PROVIDER_MODE="live",
            GEOAPIFY_API_KEY="valid-key-value",
        )
        adapter_with_key = factory.create_adapter(None, settings_with_key)
        assert adapter_with_key.is_available() is True
    else:
        adapter = factory.create_adapter(None, None)
        assert adapter.is_available() is True
