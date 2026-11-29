"""Provider integration packages and shared error model."""

from app.providers.base import (
    AdapterResult,
    GeocodeRequest,
    PlacesRequest,
    ProviderAdapter,
    RouteRequest,
    WeatherRequest,
)
from app.providers.errors import (
    ErrorCode,
    ProviderError,
    ProviderErrorCode,
    classify_exception,
    classify_http_error,
    parse_retry_after,
    sanitize_safe_message,
)
from app.providers.geoapify.client import (
    CATEGORY_MAPPING,
    GEOAPIFY_ATTRIBUTION,
    GEOAPIFY_BASE_URL,
    GeoapifyPlacesAdapter,
    GeoapifyPlacesClient,
    normalize_place_name,
    resolve_geoapify_category,
)
from app.providers.open_meteo.client import (
    OpenMeteoClient,
    OpenMeteoGeocodingAdapter,
    OpenMeteoWeatherAdapter,
)
from app.providers.openrouteservice.client import (
    OpenRouteServiceClient,
    OpenRouteServiceRoutingAdapter,
)
from app.providers.registry import get_adapter, is_adapter_available

__all__ = [
    "AdapterResult",
    "CATEGORY_MAPPING",
    "ErrorCode",
    "GEOAPIFY_ATTRIBUTION",
    "GEOAPIFY_BASE_URL",
    "GeoapifyPlacesAdapter",
    "GeoapifyPlacesClient",
    "GeocodeRequest",
    "OpenMeteoClient",
    "OpenMeteoGeocodingAdapter",
    "OpenMeteoWeatherAdapter",
    "OpenRouteServiceClient",
    "OpenRouteServiceRoutingAdapter",
    "PlacesRequest",
    "ProviderAdapter",
    "ProviderError",
    "ProviderErrorCode",
    "RouteRequest",
    "WeatherRequest",
    "classify_exception",
    "classify_http_error",
    "get_adapter",
    "is_adapter_available",
    "normalize_place_name",
    "parse_retry_after",
    "resolve_geoapify_category",
    "sanitize_safe_message",
]
