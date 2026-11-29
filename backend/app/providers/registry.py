"""Adapter registry and factory for provider adapters."""

from typing import Any

import httpx

from app.core.config import Settings, get_settings
from app.providers.base import ProviderAdapter
from app.providers.errors import ErrorCode, ProviderError
from app.providers.geoapify.client import GeoapifyPlacesAdapter
from app.providers.open_meteo.client import (
    OpenMeteoGeocodingAdapter,
    OpenMeteoWeatherAdapter,
)
from app.providers.openrouteservice.client import OpenRouteServiceRoutingAdapter


def is_adapter_available(
    capability: str,
    settings: Settings | None = None,
) -> bool:
    """Check whether adapter for capability is operational and configured."""
    cfg = settings or get_settings()
    cap = capability.strip().lower()

    if cap in ("geocode", "geocoding"):
        return True
    if cap in ("weather", "forecast"):
        return True
    if cap in ("route", "routing", "transit"):
        mode = cfg.ROUTING_PROVIDER_MODE
        if mode == "mock" or cfg.PROVIDER_MODE == "mock":
            return True
        key = cfg.OPENROUTESERVICE_API_KEY
        return bool(key and key.strip())
    if cap in ("places", "place", "attractions"):
        mode = cfg.PLACES_PROVIDER_MODE
        if mode == "mock" or cfg.PROVIDER_MODE == "mock":
            return True
        key = cfg.GEOAPIFY_API_KEY
        return bool(key and key.strip())

    return False


def get_adapter(
    capability: str,
    settings: Settings | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    **kwargs: Any,
) -> ProviderAdapter[Any, Any]:
    """Factory returning configured ProviderAdapter for capability.

    Args:
        capability: Capability string ('geocode', 'weather', or 'route').
        settings: Optional Settings override.
        transport: Optional HTTP transport for testing.

    Returns:
        Configured ProviderAdapter instance.

    Raises:
        ProviderError: When provider is unavailable (e.g., missing API key).
        ValueError: For unknown capability names.
    """
    cfg = settings or get_settings()
    cap = capability.strip().lower()

    if cap in ("geocode", "geocoding"):
        return OpenMeteoGeocodingAdapter(settings=cfg, transport=transport, **kwargs)

    if cap in ("weather", "forecast"):
        return OpenMeteoWeatherAdapter(settings=cfg, transport=transport, **kwargs)

    if cap in ("route", "routing", "transit"):
        adapter = OpenRouteServiceRoutingAdapter(
            settings=cfg, transport=transport, **kwargs
        )
        if not adapter.is_available():
            raise ProviderError(
                message=(
                    "Routing provider 'OpenRouteService' is unavailable: "
                    "missing required OPENROUTESERVICE_API_KEY."
                ),
                code=ErrorCode.AUTHENTICATION_FAILED,
                provider="OpenRouteService",
                retryable=False,
                safe_message="Routing service is unavailable: missing credentials.",
            )
        return adapter

    if cap in ("places", "place", "attractions"):
        adapter = GeoapifyPlacesAdapter(settings=cfg, transport=transport, **kwargs)
        if not adapter.is_available():
            raise ProviderError(
                message=(
                    "Places provider 'Geoapify' is unavailable: "
                    "missing required GEOAPIFY_API_KEY."
                ),
                code=ErrorCode.AUTHENTICATION_FAILED,
                provider="Geoapify",
                retryable=False,
                safe_message="Places service is unavailable: missing credentials.",
            )
        return adapter

    raise ValueError(
        f"Unknown provider capability: '{capability}'. "
        "Supported capabilities: 'geocode', 'weather', 'route', 'places'."
    )
