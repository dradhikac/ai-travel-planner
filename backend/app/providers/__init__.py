"""Provider integration packages and shared error model."""

from app.providers.base import (
    AdapterResult,
    GeocodeRequest,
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
    "ErrorCode",
    "GeocodeRequest",
    "OpenMeteoClient",
    "OpenMeteoGeocodingAdapter",
    "OpenMeteoWeatherAdapter",
    "OpenRouteServiceClient",
    "OpenRouteServiceRoutingAdapter",
    "ProviderAdapter",
    "ProviderError",
    "ProviderErrorCode",
    "RouteRequest",
    "WeatherRequest",
    "classify_exception",
    "classify_http_error",
    "get_adapter",
    "is_adapter_available",
    "parse_retry_after",
    "sanitize_safe_message",
]
