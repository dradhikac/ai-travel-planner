"""Async HTTP client adapter for Open-Meteo geocoding and weather forecast APIs."""

import json
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx

from app.core.config import Settings, get_settings
from app.core.retry import RetryPolicy, call_with_retry
from app.providers.base import (
    AdapterResult,
    GeocodeRequest,
    ProviderAdapter,
    WeatherRequest,
)
from app.providers.errors import ErrorCode, ProviderError
from app.providers.open_meteo.errors import (
    HttpError,
    MalformedResponseError,
    NetworkUnavailableError,
    RateLimitExceededError,
    TimeoutError,
)
from app.providers.open_meteo.normalizers import (
    normalize_forecast_response,
    normalize_geocoding_response,
)
from app.schemas.provider import GeocodeResult, SourceInfo, WeatherSummary

logger = logging.getLogger(__name__)

# Base path for local mock fixtures
FIXTURES_DIR = (
    Path(__file__).resolve().parent.parent.parent.parent
    / "tests"
    / "fixtures"
    / "open_meteo"
)


class OpenMeteoClient:
    """Async client adapter for Open-Meteo communication and normalization."""

    def __init__(
        self,
        settings: Settings | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        retry_policy: RetryPolicy | None = None,
        retry_sleep: Callable[[float], Awaitable[None]] | None = None,
        retry_clock: Callable[[], float] | None = None,
        retry_random: Callable[[float, float], float] | None = None,
        retry_on_event: Callable[[int, str, float], None] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.transport = transport
        self.retry_policy = retry_policy
        self._retry_sleep = retry_sleep
        self._retry_clock = retry_clock
        self._retry_random = retry_random
        self._retry_on_event = retry_on_event

    def _get_http_client(self) -> httpx.AsyncClient:
        """Create configured httpx.AsyncClient instance."""
        connect_timeout = self.settings.OPEN_METEO_CONNECT_TIMEOUT_SECONDS
        read_timeout = self.settings.OPEN_METEO_READ_TIMEOUT_SECONDS
        total_timeout = connect_timeout + read_timeout

        timeout = httpx.Timeout(
            timeout=total_timeout,
            connect=connect_timeout,
            read=read_timeout,
        )
        return httpx.AsyncClient(
            transport=self.transport,
            timeout=timeout,
        )

    async def _send_request_with_retries(
        self,
        url: str,
        params: dict[str, Any],
    ) -> tuple[dict[str, Any], datetime]:
        """Execute HTTP GET request with bounded retries on transient errors."""
        policy = self.retry_policy or RetryPolicy(
            max_retries=self.settings.OPEN_METEO_MAX_RETRIES,
            base_delay_seconds=self.settings.PROVIDER_BACKOFF_BASE_SECONDS,
            backoff_factor=2.0,
            max_delay_seconds=self.settings.PROVIDER_BACKOFF_MAX_SECONDS,
            total_budget_seconds=self.settings.PROVIDER_RETRY_BUDGET_SECONDS,
            jitter=True,
        )

        async with self._get_http_client() as client:

            async def _single_request() -> tuple[dict[str, Any], datetime]:
                request_time = datetime.now(UTC)
                try:
                    response = await client.get(url, params=params)
                except httpx.TimeoutException as err:
                    raise TimeoutError(
                        "Open-Meteo request timed out while communicating with provider"
                    ) from err
                except httpx.NetworkError as err:
                    raise NetworkUnavailableError(
                        "Open-Meteo network service is unavailable"
                    ) from err

                # 1. Handle Rate Limiting (429) -> NEVER retry unless small Retry-After
                if response.status_code == 429:
                    retry_after_header = response.headers.get("Retry-After")
                    retry_after_val: float | None = None
                    if retry_after_header:
                        try:
                            retry_after_val = float(retry_after_header)
                        except ValueError:
                            retry_after_val = None
                    raise RateLimitExceededError(
                        retry_after=retry_after_val,
                        message="Open-Meteo rate limit exceeded. Please retry later.",
                    )

                # 2. Handle HTTP 5xx Server Errors -> Retryable via ProviderError
                if response.status_code >= 500:
                    raise HttpError(
                        status_code=response.status_code,
                        message=f"Open-Meteo server error: HTTP {response.status_code}",
                    )

                # 3. Handle HTTP 4xx Client Errors -> NEVER retry
                if response.status_code >= 400:
                    reason: str | None = None
                    try:
                        error_payload = response.json()
                        if isinstance(error_payload, dict):
                            reason = error_payload.get("reason")
                    except Exception:
                        reason = None

                    raise HttpError(
                        status_code=response.status_code,
                        message=(
                            f"Open-Meteo request error: HTTP {response.status_code}"
                        ),
                        reason=reason,
                    )

                # 4. Successful 2xx response -> Parse JSON
                try:
                    data = response.json()
                except Exception as err:
                    raise MalformedResponseError(
                        "Open-Meteo response could not be parsed as JSON"
                    ) from err

                if not isinstance(data, dict):
                    raise MalformedResponseError(
                        "Open-Meteo JSON response must be an object"
                    )

                return data, request_time

            return await call_with_retry(
                _single_request,
                policy=policy,
                sleep=self._retry_sleep,
                clock=self._retry_clock,
                random_source=self._retry_random,
                on_event=self._retry_on_event,
            )

    def _load_mock_fixture(self, filename: str) -> dict[str, Any]:
        """Load deterministic fixture from local disk in mock mode."""
        fixture_path = FIXTURES_DIR / filename
        if not fixture_path.exists():
            raise MalformedResponseError(f"Mock fixture not found: {filename}")
        with open(fixture_path, encoding="utf-8") as f:
            return json.load(f)

    async def search_destination(
        self,
        name: str,
        count: int = 5,
    ) -> list[GeocodeResult]:
        """Search for a destination by name and return normalized geocoding results."""
        # 1. Validate inputs before any request
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Location name cannot be empty")
        if not (1 <= count <= 100):
            raise ValueError("Count must be between 1 and 100")

        trimmed_name = name.strip()

        # 2. Mock mode handling
        if self.settings.PROVIDER_MODE == "mock":
            normalized_query = trimmed_name.lower()
            if "tokyo" in normalized_query:
                raw_data = self._load_mock_fixture("geocode_tokyo.json")
            elif "empty" in normalized_query or "nonexistent" in normalized_query:
                raw_data = self._load_mock_fixture("geocode_empty.json")
            else:
                raw_data = self._load_mock_fixture("geocode_paris.json")
            return normalize_geocoding_response(
                raw_data,
                data_origin="mock",
                fetched_at=datetime.now(UTC),
            )

        # 3. Live HTTP call
        params = {
            "name": trimmed_name,
            "count": count,
            "language": "en",
            "format": "json",
        }
        raw_data, fetch_time = await self._send_request_with_retries(
            self.settings.OPEN_METEO_GEOCODING_URL,
            params=params,
        )
        return normalize_geocoding_response(
            raw_data,
            data_origin="live",
            fetched_at=fetch_time,
        )

    async def get_daily_forecast(
        self,
        latitude: float,
        longitude: float,
        start: date,
        end: date,
        location_name: str = "Destination",
    ) -> WeatherSummary:
        """Fetch daily weather forecast for geographical coordinates and date range."""
        # 1. Validate inputs before any request
        if not (-90.0 <= latitude <= 90.0):
            raise ValueError("Latitude must be between -90 and 90")
        if not (-180.0 <= longitude <= 180.0):
            raise ValueError("Longitude must be between -180 and 180")
        if end < start:
            raise ValueError("End date must be on or after start date")

        # 2. Mock mode handling
        if self.settings.PROVIDER_MODE == "mock":
            # Check if trip is completely beyond horizon (> 16 days from today)
            today = date.today()
            if (start - today).days > 16:
                raw_data = self._load_mock_fixture("forecast_beyond_horizon.json")
            else:
                raw_data = self._load_mock_fixture("forecast_paris_7day.json")
                daily = raw_data.get("daily", {})
                fixture_times = daily.get("time", [])
                if fixture_times and start.isoformat() not in fixture_times:
                    shifted_times = []
                    curr = start
                    for _ in range(len(fixture_times)):
                        shifted_times.append(curr.isoformat())
                        curr = date.fromordinal(curr.toordinal() + 1)
                    raw_data["daily"]["time"] = shifted_times

            return normalize_forecast_response(
                raw_data,
                location_name=location_name,
                start=start,
                end=end,
                data_origin="mock",
                fetched_at=datetime.now(UTC),
            )

        # 3. Live HTTP call
        daily_vars = (
            "temperature_2m_max,"
            "temperature_2m_min,"
            "precipitation_probability_max,"
            "precipitation_sum,"
            "weather_code"
        )
        params = {
            "latitude": latitude,
            "longitude": longitude,
            "daily": daily_vars,
            "timezone": "auto",
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
        }
        raw_data, fetch_time = await self._send_request_with_retries(
            self.settings.OPEN_METEO_FORECAST_URL,
            params=params,
        )
        return normalize_forecast_response(
            raw_data,
            location_name=location_name,
            start=start,
            end=end,
            data_origin="live",
            fetched_at=fetch_time,
        )


# Global default client functions for direct public imports
async def search_destination(
    name: str,
    count: int = 5,
    client: OpenMeteoClient | None = None,
) -> list[GeocodeResult]:
    """Search destination coordinates using Open-Meteo geocoding."""
    adapter = client or OpenMeteoClient()
    return await adapter.search_destination(name=name, count=count)


async def get_daily_forecast(
    latitude: float,
    longitude: float,
    start: date,
    end: date,
    location_name: str = "Destination",
    client: OpenMeteoClient | None = None,
) -> WeatherSummary:
    """Get daily weather forecast from Open-Meteo."""
    adapter = client or OpenMeteoClient()
    return await adapter.get_daily_forecast(
        latitude=latitude,
        longitude=longitude,
        start=start,
        end=end,
        location_name=location_name,
    )


class OpenMeteoGeocodingAdapter(
    ProviderAdapter[GeocodeRequest | str | dict[str, Any], list[GeocodeResult]]
):
    """ProviderAdapter implementation for Open-Meteo destination geocoding."""

    name: str = "open_meteo_geocoding"
    capability: str = "geocode"

    def __init__(
        self,
        client: OpenMeteoClient | None = None,
        settings: Settings | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        retry_policy: RetryPolicy | None = None,
        retry_sleep: Callable[[float], Awaitable[None]] | None = None,
        retry_clock: Callable[[], float] | None = None,
        retry_random: Callable[[float, float], float] | None = None,
        retry_on_event: Callable[[int, str, float], None] | None = None,
    ) -> None:
        self.settings = settings or (client.settings if client else get_settings())
        self.client = client or OpenMeteoClient(
            settings=self.settings,
            transport=transport,
            retry_policy=retry_policy,
            retry_sleep=retry_sleep,
            retry_clock=retry_clock,
            retry_random=retry_random,
            retry_on_event=retry_on_event,
        )

    @property
    def timeout(self) -> float:
        """Total configured HTTP timeout for geocoding requests."""
        return (
            self.settings.OPEN_METEO_CONNECT_TIMEOUT_SECONDS
            + self.settings.OPEN_METEO_READ_TIMEOUT_SECONDS
        )

    @property
    def source(self) -> SourceInfo:
        """SourceInfo template with official Open-Meteo attribution."""
        is_mock = self.settings.PROVIDER_MODE == "mock"
        return SourceInfo(
            provider="Open-Meteo",
            url=self.settings.OPEN_METEO_GEOCODING_URL,
            attribution=("Geocoding by Open-Meteo | © OpenStreetMap contributors"),
            fetched_at=datetime.now(UTC),
            data_origin="mock" if is_mock else "live",
        )

    def is_available(self) -> bool:
        """Open-Meteo geocoding is open-access and requires no credentials."""
        return True

    async def call(
        self,
        request: GeocodeRequest | str | dict[str, Any],
    ) -> AdapterResult[list[GeocodeResult]]:
        """Execute geocoding request and return standardized AdapterResult envelope."""
        # 1. Validate inputs before issuing network request
        if isinstance(request, GeocodeRequest):
            query = request.query
            count = request.count
        elif isinstance(request, str):
            query = request
            count = 5
        elif isinstance(request, dict):
            query = request.get("query") or request.get("name") or ""
            count = request.get("count", 5)
        elif hasattr(request, "query"):
            query = request.query
            count = getattr(request, "count", 5)
        else:
            req_type = type(request).__name__
            raise ProviderError(
                message=f"Unsupported request type for geocoding: {req_type}",
                code=ErrorCode.INVALID_REQUEST,
                provider="Open-Meteo",
                retryable=False,
                safe_message="Invalid request type for geocoding.",
            )

        if not isinstance(query, str) or not query.strip():
            raise ProviderError(
                message="Location query cannot be empty.",
                code=ErrorCode.INVALID_REQUEST,
                provider="Open-Meteo",
                retryable=False,
                safe_message="Location query cannot be empty.",
            )
        if not (1 <= count <= 100):
            raise ProviderError(
                message=f"Count must be between 1 and 100, got {count}.",
                code=ErrorCode.INVALID_REQUEST,
                provider="Open-Meteo",
                retryable=False,
                safe_message="Invalid result count requested.",
            )

        start_time = time.perf_counter()
        results = await self.client.search_destination(name=query.strip(), count=count)
        latency = round((time.perf_counter() - start_time) * 1000.0, 2)

        if not results:
            return AdapterResult(
                data=None,
                outcome="empty",
                source=self.source,
                fetched_at=datetime.now(UTC),
                data_origin=self.source.data_origin,
                attempts=1,
                latency_ms=latency,
            )

        top_source = results[0].source
        return AdapterResult(
            data=results,
            outcome="ok",
            source=top_source,
            fetched_at=results[0].fetched_at,
            data_origin=top_source.data_origin,
            attempts=1,
            latency_ms=latency,
        )

    async def search_destination(
        self,
        name: str,
        count: int = 5,
    ) -> list[GeocodeResult]:
        """Convenience method delegating to underlying OpenMeteoClient."""
        return await self.client.search_destination(name=name, count=count)


class OpenMeteoWeatherAdapter(
    ProviderAdapter[WeatherRequest | dict[str, Any], WeatherSummary]
):
    """ProviderAdapter implementation for Open-Meteo weather forecasts."""

    name: str = "open_meteo_weather"
    capability: str = "weather"

    def __init__(
        self,
        client: OpenMeteoClient | None = None,
        settings: Settings | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        retry_policy: RetryPolicy | None = None,
        retry_sleep: Callable[[float], Awaitable[None]] | None = None,
        retry_clock: Callable[[], float] | None = None,
        retry_random: Callable[[float, float], float] | None = None,
        retry_on_event: Callable[[int, str, float], None] | None = None,
    ) -> None:
        self.settings = settings or (client.settings if client else get_settings())
        self.client = client or OpenMeteoClient(
            settings=self.settings,
            transport=transport,
            retry_policy=retry_policy,
            retry_sleep=retry_sleep,
            retry_clock=retry_clock,
            retry_random=retry_random,
            retry_on_event=retry_on_event,
        )

    @property
    def timeout(self) -> float:
        """Total configured HTTP timeout for weather forecast requests."""
        return (
            self.settings.OPEN_METEO_CONNECT_TIMEOUT_SECONDS
            + self.settings.OPEN_METEO_READ_TIMEOUT_SECONDS
        )

    @property
    def source(self) -> SourceInfo:
        """SourceInfo template with official Open-Meteo CC BY 4.0 attribution."""
        is_mock = self.settings.PROVIDER_MODE == "mock"
        return SourceInfo(
            provider="Open-Meteo",
            url=self.settings.OPEN_METEO_FORECAST_URL,
            attribution="Weather data by Open-Meteo (open-meteo.com) under CC BY 4.0",
            fetched_at=datetime.now(UTC),
            data_origin="mock" if is_mock else "live",
        )

    def is_available(self) -> bool:
        """Open-Meteo weather is open-access and requires no credentials."""
        return True

    async def call(
        self,
        request: WeatherRequest | dict[str, Any] | Any,
    ) -> AdapterResult[WeatherSummary]:
        """Execute weather request and return standardized AdapterResult envelope."""
        # 1. Validate inputs before issuing network request
        if isinstance(request, WeatherRequest):
            lat = request.latitude
            lon = request.longitude
            start = request.start_date
            end = request.end_date
            loc = request.location_name
        elif isinstance(request, dict):
            try:
                lat = float(request["latitude"])
                lon = float(request["longitude"])
                raw_start = request["start_date"]
                raw_end = request["end_date"]
                start = (
                    raw_start
                    if isinstance(raw_start, date)
                    else date.fromisoformat(str(raw_start))
                )
                end = (
                    raw_end
                    if isinstance(raw_end, date)
                    else date.fromisoformat(str(raw_end))
                )
                loc = request.get("location_name", "Destination")
            except (KeyError, ValueError, TypeError) as err:
                raise ProviderError(
                    message=f"Invalid weather request parameters: {err}",
                    code=ErrorCode.INVALID_REQUEST,
                    provider="Open-Meteo",
                    retryable=False,
                    safe_message="Invalid weather request parameters.",
                ) from err
        elif hasattr(request, "latitude") and hasattr(request, "start_date"):
            lat = float(request.latitude)
            lon = float(request.longitude)
            raw_start = request.start_date
            raw_end = request.end_date
            start = (
                raw_start
                if isinstance(raw_start, date)
                else date.fromisoformat(str(raw_start))
            )
            end = (
                raw_end
                if isinstance(raw_end, date)
                else date.fromisoformat(str(raw_end))
            )
            loc = getattr(request, "location_name", "Destination")
        else:
            req_type = type(request).__name__
            raise ProviderError(
                message=f"Unsupported request type for weather: {req_type}",
                code=ErrorCode.INVALID_REQUEST,
                provider="Open-Meteo",
                retryable=False,
                safe_message="Invalid request type for weather.",
            )

        if not (-90.0 <= lat <= 90.0) or not (-180.0 <= lon <= 180.0) or end < start:
            raise ProviderError(
                message="Invalid coordinates or date range for weather forecast.",
                code=ErrorCode.INVALID_REQUEST,
                provider="Open-Meteo",
                retryable=False,
                safe_message="Invalid coordinates or date range for weather forecast.",
            )

        start_time = time.perf_counter()
        summary = await self.client.get_daily_forecast(
            latitude=lat,
            longitude=lon,
            start=start,
            end=end,
            location_name=loc,
        )
        latency = round((time.perf_counter() - start_time) * 1000.0, 2)

        if not summary.days or len(summary.days) == 0:
            return AdapterResult(
                data=None,
                outcome="empty",
                source=summary.source,
                fetched_at=summary.fetched_at,
                data_origin=summary.data_origin,
                attempts=1,
                latency_ms=latency,
            )

        return AdapterResult(
            data=summary,
            outcome="ok",
            source=summary.source,
            fetched_at=summary.fetched_at,
            data_origin=summary.data_origin,
            attempts=1,
            latency_ms=latency,
        )

    async def get_daily_forecast(
        self,
        latitude: float,
        longitude: float,
        start: date,
        end: date,
        location_name: str = "Destination",
    ) -> WeatherSummary:
        """Convenience method delegating to underlying OpenMeteoClient."""
        return await self.client.get_daily_forecast(
            latitude=latitude,
            longitude=longitude,
            start=start,
            end=end,
            location_name=location_name,
        )
