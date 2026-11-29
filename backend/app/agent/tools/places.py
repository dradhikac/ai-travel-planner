"""Places discovery tool wrapping the Geoapify Places provider adapter."""

import asyncio
import concurrent.futures
import inspect
import time
from typing import Any

from pydantic import ValidationError

from app.agent.errors import ToolErrorCode
from app.agent.tools.contracts import (
    PlacesArgs,
    ToolResult,
    ToolStatus,
    provider_error_to_tool_result,
)
from app.core.logging import emit_tool_call_finished, is_in_execute_tools
from app.providers.base import PlacesRequest
from app.providers.errors import ProviderError
from app.providers.registry import get_adapter


def _run_coroutine_sync(coro: Any) -> Any:
    """Execute a coroutine synchronously, handling active and idle event loops."""
    if not inspect.isawaitable(coro):
        return coro
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop and loop.is_running():
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, coro).result()
    return asyncio.run(coro)


async def _async_search_places_impl(
    args: PlacesArgs | dict[str, Any] | None = None,
    client: Any | None = None,
    **kwargs: Any,
) -> ToolResult:
    """Internal implementation to search places via Geoapify Places adapter.

    Searches nearby points of interest, attractions, cultural sites, parks,
    and dining by coordinates and category.

    Returns:
        ToolResult envelope with normalized payload or safe error classification.
        Never raises an unhandled exception.
    """
    start_time = time.perf_counter()

    # 1. Validate arguments BEFORE making any external call
    validated_args: PlacesArgs
    try:
        if isinstance(args, PlacesArgs):
            validated_args = args
        elif isinstance(args, dict):
            validated_args = PlacesArgs.model_validate(args)
        elif kwargs:
            validated_args = PlacesArgs.model_validate(kwargs)
        elif args is None:
            raise ValueError("Missing required arguments for search_places")
        else:
            raise ValueError(f"Expected PlacesArgs or dict, got {type(args).__name__}")
    except (ValidationError, ValueError, TypeError) as err:
        elapsed_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
        safe_msg = f"Invalid arguments for places search: {err}"
        if len(safe_msg) > 400:
            safe_msg = safe_msg[:397] + "..."
        return ToolResult(
            tool_name="search_places",
            status=ToolStatus.ERROR,
            data=None,
            error_code=ToolErrorCode.INVALID_ARGUMENTS,
            safe_message=safe_msg,
            data_origin="none",
            latency_ms=elapsed_ms,
            attempts=1,
        )

    # 2. Resolve adapter instance
    try:
        adapter = client or get_adapter("places")
    except ProviderError as err:
        elapsed_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
        return provider_error_to_tool_result(
            err, "search_places", latency_ms=elapsed_ms
        )
    except Exception as err:
        elapsed_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
        return ToolResult(
            tool_name="search_places",
            status=ToolStatus.ERROR,
            data=None,
            error_code=ToolErrorCode.PROVIDER_UNAVAILABLE,
            safe_message=f"Places provider configuration error: {err}",
            data_origin="none",
            latency_ms=elapsed_ms,
            attempts=1,
        )

    # 3. Execute adapter call
    req = PlacesRequest(
        latitude=validated_args.latitude,
        longitude=validated_args.longitude,
        radius_m=validated_args.radius_m,
        categories=validated_args.categories,
        limit=validated_args.limit,
    )

    try:
        # Check if adapter has call() or search_places()
        if hasattr(adapter, "call"):
            res = await adapter.call(req)
            elapsed_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
            if res.outcome == "empty" or res.data is None or res.data.count == 0:
                empty_data: dict[str, Any] = {
                    "places": [],
                    "count": 0,
                    "center_latitude": validated_args.latitude,
                    "center_longitude": validated_args.longitude,
                    "radius_m": validated_args.radius_m,
                }
                if res.data and res.data.uncertainty_note:
                    empty_data["uncertainty_note"] = res.data.uncertainty_note
                return ToolResult(
                    tool_name="search_places",
                    status=ToolStatus.EMPTY,
                    data=empty_data,
                    source=res.source,
                    data_origin=res.data_origin,
                    latency_ms=res.latency_ms or elapsed_ms,
                    attempts=res.attempts,
                )

            return ToolResult(
                tool_name="search_places",
                status=ToolStatus.OK,
                data=res.data.model_dump(mode="json"),
                source=res.source,
                data_origin=res.data_origin,
                latency_ms=res.latency_ms or elapsed_ms,
                attempts=res.attempts,
            )
        else:
            places_res = await adapter.search_places(
                latitude=validated_args.latitude,
                longitude=validated_args.longitude,
                radius_m=validated_args.radius_m,
                categories=validated_args.categories,
                limit=validated_args.limit,
            )
            elapsed_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
            if places_res.count == 0:
                return ToolResult(
                    tool_name="search_places",
                    status=ToolStatus.EMPTY,
                    data=places_res.model_dump(mode="json"),
                    source=places_res.source,
                    data_origin=places_res.data_origin,
                    latency_ms=elapsed_ms,
                    attempts=1,
                )
            return ToolResult(
                tool_name="search_places",
                status=ToolStatus.OK,
                data=places_res.model_dump(mode="json"),
                source=places_res.source,
                data_origin=places_res.data_origin,
                latency_ms=elapsed_ms,
                attempts=1,
            )
    except ProviderError as err:
        elapsed_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
        return provider_error_to_tool_result(
            err, "search_places", latency_ms=elapsed_ms
        )
    except Exception as err:
        elapsed_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
        return ToolResult(
            tool_name="search_places",
            status=ToolStatus.ERROR,
            data=None,
            error_code=ToolErrorCode.EXECUTION_FAILED,
            safe_message=(
                f"An unexpected failure occurred while searching places: {err}"
            ),
            data_origin="none",
            latency_ms=elapsed_ms,
            attempts=1,
        )


async def async_search_places(
    args: PlacesArgs | dict[str, Any] | None = None,
    client: Any | None = None,
    **kwargs: Any,
) -> ToolResult:
    """Asynchronously search places via Geoapify Places adapter."""
    res = await _async_search_places_impl(args=args, client=client, **kwargs)
    if not is_in_execute_tools():
        emit_tool_call_finished(res)
    return res


def search_places(
    args: PlacesArgs | dict[str, Any] | None = None,
    client: Any | None = None,
    **kwargs: Any,
) -> ToolResult:
    """Synchronously search places via Geoapify Places adapter.

    Wraps async_search_places for environments and callers operating
    in synchronous execution contexts.
    """
    return _run_coroutine_sync(async_search_places(args=args, client=client, **kwargs))
