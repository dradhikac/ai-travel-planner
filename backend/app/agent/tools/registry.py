"""LangChain structured tool registration and registry for agent tools.

Registered tools:
- geocode_destination: backed by Open-Meteo Geocoding
- get_weather: backed by Open-Meteo Weather Forecast
- get_route_context: backed by OpenRouteService Directions
- search_places: backed by Geoapify Places
"""

from typing import Any

from langchain_core.tools import StructuredTool

from app.agent.tools.contracts import GeocodeArgs, PlacesArgs, RouteArgs, WeatherArgs
from app.agent.tools.geocode import async_geocode_destination, geocode_destination
from app.agent.tools.places import async_search_places, search_places
from app.agent.tools.route import async_get_route_context, get_route_context
from app.agent.tools.weather import async_get_weather, get_weather


def create_tool_registry(client: Any | None = None) -> dict[str, StructuredTool]:
    """Construct a dictionary of registered LangChain StructuredTool instances.

    Args:
        client: Optional provider adapter instance for testing/dependency injection.

    Returns:
        Mapping of tool names to StructuredTool instances.
    """

    def _sync_geocode(**kwargs: Any) -> Any:
        return geocode_destination(client=client, **kwargs)

    async def _async_geocode(**kwargs: Any) -> Any:
        return await async_geocode_destination(client=client, **kwargs)

    def _sync_weather(**kwargs: Any) -> Any:
        return get_weather(client=client, **kwargs)

    async def _async_weather(**kwargs: Any) -> Any:
        return await async_get_weather(client=client, **kwargs)

    def _sync_route(**kwargs: Any) -> Any:
        return get_route_context(client=client, **kwargs)

    async def _async_route(**kwargs: Any) -> Any:
        return await async_get_route_context(client=client, **kwargs)

    def _sync_places(**kwargs: Any) -> Any:
        return search_places(client=client, **kwargs)

    async def _async_places(**kwargs: Any) -> Any:
        return await async_search_places(client=client, **kwargs)

    geocode_tool = StructuredTool.from_function(
        func=_sync_geocode,
        coroutine=_async_geocode,
        name="geocode_destination",
        description=(
            "Resolves a place name or city to geographical coordinates "
            "(latitude and longitude) and country metadata. Does not search "
            "attractions, restaurants, or hotels."
        ),
        args_schema=GeocodeArgs,
    )

    weather_tool = StructuredTool.from_function(
        func=_sync_weather,
        coroutine=_async_weather,
        name="get_weather",
        description=(
            "Fetches daily weather forecast metrics (temperatures, precipitation "
            "probability, and condition descriptions) for coordinates and date "
            "range. Dates beyond 16 days return an empty result with "
            "out_of_forecast_range code."
        ),
        args_schema=WeatherArgs,
    )

    route_tool = StructuredTool.from_function(
        func=_sync_route,
        coroutine=_async_route,
        name="get_route_context",
        description=(
            "Calculates travel time and distance between two geographic coordinates "
            "for walking, cycling, or driving. Does not perform flight or transit "
            "scheduling."
        ),
        args_schema=RouteArgs,
    )

    places_tool = StructuredTool.from_function(
        func=_sync_places,
        coroutine=_async_places,
        name="search_places",
        description=(
            "nearby attractions by category; does not return opening hours, "
            "prices or bookings unless the provider returns them"
        ),
        args_schema=PlacesArgs,
    )

    return {
        "geocode_destination": geocode_tool,
        "get_weather": weather_tool,
        "get_route_context": route_tool,
        "search_places": places_tool,
    }


# Default module-level registry
TOOL_REGISTRY: dict[str, StructuredTool] = create_tool_registry()

# Common aliases recognized for convenience
TOOL_ALIASES: dict[str, str] = {
    "geocode": "geocode_destination",
    "geocode_tool": "geocode_destination",
    "weather": "get_weather",
    "weather_tool": "get_weather",
    "route": "get_route_context",
    "routing": "get_route_context",
    "route_tool": "get_route_context",
    "get_route": "get_route_context",
    "places": "search_places",
    "search_places": "search_places",
    "places_tool": "search_places",
    "attractions": "search_places",
}


def get_tool(name: str) -> StructuredTool:
    """Retrieve a registered LangChain StructuredTool by exact name or alias.

    Args:
        name: Name or alias of the tool (e.g. 'geocode_destination', 'get_weather').

    Returns:
        StructuredTool instance from TOOL_REGISTRY.

    Raises:
        KeyError: If the tool name is unknown or unregistered.
    """
    if name in TOOL_REGISTRY:
        return TOOL_REGISTRY[name]
    if name in TOOL_ALIASES:
        return TOOL_REGISTRY[TOOL_ALIASES[name]]
    tools_list = sorted(TOOL_REGISTRY.keys())
    raise KeyError(f"Unknown tool '{name}'. Available registered tools: {tools_list}")
