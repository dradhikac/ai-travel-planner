"""Geoapify Places API provider client and ProviderAdapter implementation.

Documentation & Attribution:
- API: Geoapify Places API v2 (https://api.geoapify.com/v2/places)
- Attribution: "Powered by Geoapify | © OpenStreetMap contributors"
- Storage & Terms: Permanent storage of discovery POIs permitted under ODbL.
  Strictly compliant: never stores or claims bookings, reservations, or transactions.
"""

import json
import re
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from app.core.config import Settings, get_settings
from app.core.retry import RetryPolicy, call_with_retry
from app.providers.base import AdapterResult, PlacesRequest, ProviderAdapter
from app.providers.errors import ErrorCode, ProviderError
from app.schemas.provider import Place, PlaceCategory, PlacesResult, SourceInfo

GEOAPIFY_ATTRIBUTION = "Powered by Geoapify | © OpenStreetMap contributors"
GEOAPIFY_BASE_URL = "https://api.geoapify.com/v2/places"
FIXTURES_PATH = (
    Path(__file__).resolve().parents[3]
    / "tests"
    / "fixtures"
    / "places"
    / "places_fixtures.json"
)

# Documented taxonomy mapping between internal PlaceCategory and Geoapify
# category filters
CATEGORY_MAPPING: dict[PlaceCategory, str] = {
    PlaceCategory.ATTRACTION: "tourism.attraction,tourism.sights",
    PlaceCategory.CULTURE: "entertainment.culture,heritage",
    PlaceCategory.NATURE: "leisure.park,natural",
    PlaceCategory.FOOD: "catering.restaurant,catering.cafe",
    PlaceCategory.HISTORIC: "building.historic,heritage",
    PlaceCategory.ENTERTAINMENT: "entertainment,leisure",
}

# Interest tag synonym mapping for user/caller query tags
INTEREST_TAG_MAPPING: dict[str, PlaceCategory] = {
    "attraction": PlaceCategory.ATTRACTION,
    "sights": PlaceCategory.ATTRACTION,
    "sightseeing": PlaceCategory.ATTRACTION,
    "tourism": PlaceCategory.ATTRACTION,
    "culture": PlaceCategory.CULTURE,
    "cultural": PlaceCategory.CULTURE,
    "museum": PlaceCategory.CULTURE,
    "museums": PlaceCategory.CULTURE,
    "art": PlaceCategory.CULTURE,
    "gallery": PlaceCategory.CULTURE,
    "nature": PlaceCategory.NATURE,
    "park": PlaceCategory.NATURE,
    "parks": PlaceCategory.NATURE,
    "outdoor": PlaceCategory.NATURE,
    "outdoors": PlaceCategory.NATURE,
    "food": PlaceCategory.FOOD,
    "dining": PlaceCategory.FOOD,
    "restaurant": PlaceCategory.FOOD,
    "restaurants": PlaceCategory.FOOD,
    "cafe": PlaceCategory.FOOD,
    "historic": PlaceCategory.HISTORIC,
    "historical": PlaceCategory.HISTORIC,
    "history": PlaceCategory.HISTORIC,
    "heritage": PlaceCategory.HISTORIC,
    "monument": PlaceCategory.HISTORIC,
    "entertainment": PlaceCategory.ENTERTAINMENT,
    "leisure": PlaceCategory.ENTERTAINMENT,
    "nightlife": PlaceCategory.ENTERTAINMENT,
}


def normalize_place_name(name: str) -> str:
    """Normalize place name for stable de-duplication (lowercase, stripped)."""
    return re.sub(r"[^\w\s]", "", name.lower()).strip()


def resolve_geoapify_category(geoapify_cats: list[str]) -> PlaceCategory:
    """Classify a Geoapify categories array into our internal PlaceCategory enum."""
    cats_str = " ".join(geoapify_cats).lower()
    if "catering" in cats_str or "restaurant" in cats_str or "cafe" in cats_str:
        return PlaceCategory.FOOD
    if "leisure.park" in cats_str or "natural" in cats_str:
        return PlaceCategory.NATURE
    if "building.historic" in cats_str or "heritage" in cats_str:
        return PlaceCategory.HISTORIC
    if "entertainment.culture" in cats_str or "museum" in cats_str or "art" in cats_str:
        return PlaceCategory.CULTURE
    if "entertainment" in cats_str or "leisure" in cats_str:
        return PlaceCategory.ENTERTAINMENT
    return PlaceCategory.ATTRACTION


class GeoapifyPlacesClient:
    """Client for Geoapify Places API v2 with retry and mock fixture fallback."""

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
        timeout_val = self.settings.GEOAPIFY_TIMEOUT_SECONDS
        return httpx.AsyncClient(
            transport=self.transport,
            timeout=httpx.Timeout(timeout_val),
        )

    def _load_fixtures(self) -> list[dict[str, Any]]:
        """Load deterministic offline places fixtures."""
        if not FIXTURES_PATH.exists():
            return []
        try:
            with open(FIXTURES_PATH, encoding="utf-8") as f:
                data = json.load(f)
                return data.get("features", [])
        except Exception:
            return []

    def _resolve_categories(
        self, raw_categories: list[str] | None
    ) -> tuple[list[PlaceCategory], list[str], str | None]:
        """Resolve requested category tags into categories, filters, and note."""
        if not raw_categories:
            return [], [], None

        resolved_cats: list[PlaceCategory] = []
        unknown_tags: list[str] = []

        for item in raw_categories:
            tag = str(item).strip().lower()
            if not tag:
                continue
            # Direct enum match
            try:
                resolved_cats.append(PlaceCategory(tag))
                continue
            except ValueError:
                pass

            # Synonym dictionary match
            if tag in INTEREST_TAG_MAPPING:
                resolved_cats.append(INTEREST_TAG_MAPPING[tag])
            else:
                unknown_tags.append(tag)

        # Build Geoapify filter string list
        geoapify_filter_list: list[str] = []
        for cat in set(resolved_cats):
            if cat in CATEGORY_MAPPING:
                geoapify_filter_list.extend(CATEGORY_MAPPING[cat].split(","))

        uncertainty_note: str | None = None
        if unknown_tags:
            uncertainty_note = (
                f"Unrecognized category tag(s): {sorted(set(unknown_tags))}. "
                "No category filter applied for unknown tags."
            )

        return (
            list(dict.fromkeys(resolved_cats)),
            list(dict.fromkeys(geoapify_filter_list)),
            uncertainty_note,
        )

    def _deduplicate_and_sort(
        self,
        raw_features: list[dict[str, Any]],
        source_info: SourceInfo,
        limit: int,
    ) -> list[Place]:
        """De-duplicate places; preserve rank with name tie-break."""
        seen_ids: set[str] = set()
        seen_names: set[str] = set()
        candidates: list[tuple[int, Place]] = []

        for idx, feat in enumerate(raw_features):
            props = feat.get("properties", {})
            name = str(props.get("name") or "").strip()
            source_id = str(props.get("place_id") or props.get("osm_id") or "").strip()
            if not name or not source_id:
                continue

            norm_name = normalize_place_name(name)
            if source_id in seen_ids or norm_name in seen_names:
                continue

            seen_ids.add(source_id)
            seen_names.add(norm_name)

            lat = float(props.get("lat", 0.0))
            lon = float(props.get("lon", 0.0))
            addr = props.get("formatted") or props.get("address_line1")
            cats = props.get("categories") or []
            category = resolve_geoapify_category(cats)

            place = Place(
                name=name,
                category=category,
                latitude=lat,
                longitude=lon,
                address=str(addr) if addr else None,
                source_id=source_id,
                source=source_info,
                attribution=source_info.attribution,
                fetched_at=source_info.fetched_at,
                data_origin=source_info.data_origin,
            )
            candidates.append((idx, place))

        # Stable sort: provider rank (idx) primary, place.name secondary
        candidates.sort(key=lambda item: (item[0], item[1].name))
        return [p for _, p in candidates[:limit]]

    async def search_places(
        self,
        latitude: float,
        longitude: float,
        radius_m: int = 5000,
        categories: list[str] | None = None,
        limit: int = 10,
    ) -> PlacesResult:
        """Execute places search query, returning PlacesResult domain model."""
        # 1. Parameter bounds validation
        if not (-90.0 <= latitude <= 90.0):
            raise ProviderError(
                message=f"Latitude {latitude} out of range [-90.0, 90.0].",
                code=ErrorCode.INVALID_REQUEST,
                provider="Geoapify",
                retryable=False,
            )
        if not (-180.0 <= longitude <= 180.0):
            raise ProviderError(
                message=f"Longitude {longitude} out of range [-180.0, 180.0].",
                code=ErrorCode.INVALID_REQUEST,
                provider="Geoapify",
                retryable=False,
            )
        if not (100 <= radius_m <= 25000):
            raise ProviderError(
                message=f"radius_m {radius_m} out of allowed range [100, 25000].",
                code=ErrorCode.INVALID_REQUEST,
                provider="Geoapify",
                retryable=False,
            )
        if not (1 <= limit <= 20):
            raise ProviderError(
                message=f"limit {limit} out of allowed range [1, 20].",
                code=ErrorCode.INVALID_REQUEST,
                provider="Geoapify",
                retryable=False,
            )

        resolved_cats, geoapify_filters, uncertainty_note = self._resolve_categories(
            categories
        )
        is_mock = (
            self.settings.PROVIDER_MODE == "mock"
            or self.settings.PLACES_PROVIDER_MODE == "mock"
        )

        source_info = SourceInfo(
            provider="Geoapify",
            url=self.settings.GEOAPIFY_BASE_URL,
            attribution=GEOAPIFY_ATTRIBUTION,
            fetched_at=datetime.now(UTC),
            data_origin="mock" if is_mock else "live",
        )

        # 2. Mock mode path
        if is_mock:
            features = self._load_fixtures()
            if resolved_cats:
                filtered_features: list[dict[str, Any]] = []
                for feat in features:
                    f_cats = feat.get("properties", {}).get("categories", [])
                    f_cat = resolve_geoapify_category(f_cats)
                    if f_cat in resolved_cats:
                        filtered_features.append(feat)
                features = filtered_features

            places = self._deduplicate_and_sort(features, source_info, limit)
            return PlacesResult(
                places=places,
                count=len(places),
                center_latitude=latitude,
                center_longitude=longitude,
                radius_m=radius_m,
                source=source_info,
                attribution=source_info.attribution,
                fetched_at=source_info.fetched_at,
                data_origin=source_info.data_origin,
                uncertainty_note=uncertainty_note,
            )

        # 3. Live API mode path
        api_key = self.settings.GEOAPIFY_API_KEY
        if not api_key or not api_key.strip():
            raise ProviderError(
                message=(
                    "Geoapify API key is missing. Set GEOAPIFY_API_KEY "
                    "or configure mock mode."
                ),
                code=ErrorCode.AUTHENTICATION_FAILED,
                provider="Geoapify",
                retryable=False,
                safe_message="Places service is unavailable: missing credentials.",
            )

        params: dict[str, Any] = {
            "filter": f"circle:{longitude},{latitude},{radius_m}",
            "bias": f"proximity:{longitude},{latitude}",
            "limit": limit,
            "apiKey": api_key,
        }
        if geoapify_filters:
            params["categories"] = ",".join(geoapify_filters)

        url = self.settings.GEOAPIFY_BASE_URL

        policy = self.retry_policy or RetryPolicy(
            max_retries=self.settings.GEOAPIFY_MAX_RETRIES,
            base_delay_seconds=self.settings.PROVIDER_BACKOFF_BASE_SECONDS,
            backoff_factor=2.0,
            max_delay_seconds=self.settings.PROVIDER_BACKOFF_MAX_SECONDS,
            total_budget_seconds=self.settings.PROVIDER_RETRY_BUDGET_SECONDS,
            jitter=True,
        )

        async with self._get_http_client() as client:

            async def _execute_single_request() -> dict[str, Any]:
                try:
                    resp = await client.get(url, params=params)
                except httpx.TimeoutException as exc:
                    raise ProviderError(
                        message=f"Geoapify Places request timed out: {exc}",
                        code=ErrorCode.TIMEOUT,
                        provider="Geoapify",
                        retryable=True,
                        safe_message="Places search timed out. Retrying may succeed.",
                    ) from exc
                except httpx.RequestError as exc:
                    raise ProviderError(
                        message=f"Geoapify Places network failure: {exc}",
                        code=ErrorCode.TIMEOUT,
                        provider="Geoapify",
                        retryable=True,
                        safe_message="Places search failed due to a network error.",
                    ) from exc

                status = resp.status_code
                if status == 429:
                    raise ProviderError(
                        message=f"Geoapify rate limit exceeded (HTTP {status})",
                        code=ErrorCode.RATE_LIMITED,
                        provider="Geoapify",
                        retryable=True,
                        safe_message=(
                            "Places service is busy. Please try again shortly."
                        ),
                    )
                if status in (401, 403):
                    raise ProviderError(
                        message=f"Geoapify authentication failed (HTTP {status})",
                        code=ErrorCode.AUTHENTICATION_FAILED,
                        provider="Geoapify",
                        retryable=False,
                        safe_message=(
                            "Places service is unavailable: authentication error."
                        ),
                    )
                if status in (400, 422):
                    raise ProviderError(
                        message=f"Geoapify rejected parameters (HTTP {status})",
                        code=ErrorCode.INVALID_REQUEST,
                        provider="Geoapify",
                        retryable=False,
                        safe_message="Invalid location or search parameters provided.",
                    )
                if status >= 500:
                    raise ProviderError(
                        message=f"Geoapify server error (HTTP {status})",
                        code=ErrorCode.UNKNOWN_FAILURE,
                        provider="Geoapify",
                        retryable=True,
                        safe_message="Places service encountered an upstream error.",
                    )
                if not (200 <= status < 300):
                    raise ProviderError(
                        message=f"Geoapify unexpected HTTP response {status}",
                        code=ErrorCode.INVALID_RESPONSE,
                        provider="Geoapify",
                        retryable=False,
                    )

                try:
                    return resp.json()
                except Exception as exc:
                    raise ProviderError(
                        message=f"Failed to parse Geoapify JSON response: {exc}",
                        code=ErrorCode.INVALID_RESPONSE,
                        provider="Geoapify",
                        retryable=False,
                    ) from exc

            raw_payload = await call_with_retry(
                _execute_single_request,
                policy=policy,
                sleep=self._retry_sleep,
                clock=self._retry_clock,
                random_source=self._retry_random,
                on_event=self._retry_on_event,
            )

        features = raw_payload.get("features", [])
        places = self._deduplicate_and_sort(features, source_info, limit)
        return PlacesResult(
            places=places,
            count=len(places),
            center_latitude=latitude,
            center_longitude=longitude,
            radius_m=radius_m,
            source=source_info,
            attribution=source_info.attribution,
            fetched_at=source_info.fetched_at,
            data_origin=source_info.data_origin,
            uncertainty_note=uncertainty_note,
        )


class GeoapifyPlacesAdapter(
    GeoapifyPlacesClient,
    ProviderAdapter[PlacesRequest | dict[str, Any], PlacesResult],
):
    """ProviderAdapter implementation for Geoapify Places discovery."""

    name: str = "geoapify_places"
    capability: str = "places"

    @property
    def timeout(self) -> float:
        """Configured timeout in seconds for Geoapify Places requests."""
        return float(self.settings.GEOAPIFY_TIMEOUT_SECONDS)

    @property
    def source(self) -> SourceInfo:
        """SourceInfo template with official Geoapify attribution."""
        is_mock = (
            self.settings.PROVIDER_MODE == "mock"
            or self.settings.PLACES_PROVIDER_MODE == "mock"
        )
        return SourceInfo(
            provider="Geoapify",
            url=self.settings.GEOAPIFY_BASE_URL,
            attribution=GEOAPIFY_ATTRIBUTION,
            fetched_at=datetime.now(UTC),
            data_origin="mock" if is_mock else "live",
        )

    def is_available(self) -> bool:
        """Return False when GEOAPIFY_API_KEY is missing in live mode."""
        is_mock = (
            self.settings.PROVIDER_MODE == "mock"
            or self.settings.PLACES_PROVIDER_MODE == "mock"
        )
        if is_mock:
            return True
        key = self.settings.GEOAPIFY_API_KEY
        return bool(key and key.strip())

    async def call(
        self, request: PlacesRequest | dict[str, Any]
    ) -> AdapterResult[PlacesResult]:
        """Execute Places query and return AdapterResult envelope."""
        if isinstance(request, dict):
            try:
                parsed_request = PlacesRequest(**request)
            except Exception as exc:
                raise ProviderError(
                    message=f"Invalid places request attributes: {exc}",
                    code=ErrorCode.INVALID_REQUEST,
                    provider="Geoapify",
                    retryable=False,
                ) from exc
        elif isinstance(request, PlacesRequest):
            parsed_request = request
        else:
            raise ProviderError(
                message=f"Unsupported request type: {type(request)}",
                code=ErrorCode.INVALID_REQUEST,
                provider="Geoapify",
                retryable=False,
            )

        attempt_count = 0

        def _count_attempt(attempt_idx: int, error_msg: str, delay: float) -> None:
            nonlocal attempt_count
            attempt_count = attempt_idx + 1

        self._retry_on_event = _count_attempt
        start_time = time.monotonic()

        try:
            places_result = await self.search_places(
                latitude=parsed_request.latitude,
                longitude=parsed_request.longitude,
                radius_m=parsed_request.radius_m,
                categories=parsed_request.categories,
                limit=parsed_request.limit,
            )
        finally:
            attempt_count = max(1, attempt_count)

        elapsed_ms = (time.monotonic() - start_time) * 1000.0
        outcome = "ok" if places_result.count > 0 else "empty"

        return AdapterResult[PlacesResult](
            data=places_result if outcome == "ok" else None,
            outcome=outcome,
            source=places_result.source,
            fetched_at=places_result.fetched_at,
            data_origin=places_result.data_origin,
            attempts=attempt_count,
            latency_ms=elapsed_ms,
        )
