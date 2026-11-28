"""Integrations package exposing external provider adapters."""

from app.integrations.openrouteservice import (
    OpenRouteServiceClient,
    RouteNotFoundError,
    RouteSummary,
    async_get_route,
    get_route,
)
from app.providers.base import (
    AdapterResult,
    GeocodeRequest,
    ProviderAdapter,
    RouteRequest,
    WeatherRequest,
)
from app.providers.open_meteo.client import (
    OpenMeteoClient,
    OpenMeteoGeocodingAdapter,
    OpenMeteoWeatherAdapter,
)
from app.providers.openrouteservice.client import OpenRouteServiceRoutingAdapter
from app.providers.registry import get_adapter, is_adapter_available

__all__ = [
    "AdapterResult",
    "GeocodeRequest",
    "OpenMeteoClient",
    "OpenMeteoGeocodingAdapter",
    "OpenMeteoWeatherAdapter",
    "OpenRouteServiceClient",
    "OpenRouteServiceRoutingAdapter",
    "ProviderAdapter",
    "RouteNotFoundError",
    "RouteRequest",
    "RouteSummary",
    "WeatherRequest",
    "async_get_route",
    "get_adapter",
    "get_route",
    "is_adapter_available",
]
