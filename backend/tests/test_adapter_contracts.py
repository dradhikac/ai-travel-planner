"""Parametrized contract test suite verifying all ProviderAdapter implementations."""

import asyncio

import pytest

from app.core.config import Settings
from app.providers.errors import ErrorCode, ProviderError
from app.providers.registry import get_adapter, is_adapter_available
from tests.contracts.adapter_contract import (
    ALL_ADAPTER_FACTORIES,
    AdapterTestFactory,
    assert_contract_auth_failure_one_attempt,
    assert_contract_empty_result,
    assert_contract_invalid_input_rejected_before_request,
    assert_contract_is_available,
    assert_contract_malformed_body,
    assert_contract_mock_mode_labelled_mock,
    assert_contract_planted_secret_not_leaked,
    assert_contract_rate_limited,
    assert_contract_success_envelope,
    assert_contract_timeout,
)


@pytest.mark.parametrize("factory", ALL_ADAPTER_FACTORIES, ids=lambda f: f.name)
def test_contract_success_envelope(factory: AdapterTestFactory) -> None:
    """Every adapter normalizes valid response and includes complete envelope fields."""
    asyncio.run(assert_contract_success_envelope(factory))


@pytest.mark.parametrize("factory", ALL_ADAPTER_FACTORIES, ids=lambda f: f.name)
def test_contract_empty_result(factory: AdapterTestFactory) -> None:
    """Every adapter represents empty queries with outcome='empty' and data=None."""
    asyncio.run(assert_contract_empty_result(factory))


@pytest.mark.parametrize("factory", ALL_ADAPTER_FACTORIES, ids=lambda f: f.name)
def test_contract_timeout(factory: AdapterTestFactory) -> None:
    """Socket timeout raises ProviderError with code=TIMEOUT."""
    asyncio.run(assert_contract_timeout(factory))


@pytest.mark.parametrize("factory", ALL_ADAPTER_FACTORIES, ids=lambda f: f.name)
def test_contract_rate_limited(factory: AdapterTestFactory) -> None:
    """HTTP 429 raises ProviderError with code=RATE_LIMITED."""
    asyncio.run(assert_contract_rate_limited(factory))


@pytest.mark.parametrize("factory", ALL_ADAPTER_FACTORIES, ids=lambda f: f.name)
def test_contract_auth_failure_one_attempt(factory: AdapterTestFactory) -> None:
    """HTTP 401/403 yields AUTHENTICATION_FAILED with exactly one attempt."""
    asyncio.run(assert_contract_auth_failure_one_attempt(factory))


@pytest.mark.parametrize("factory", ALL_ADAPTER_FACTORIES, ids=lambda f: f.name)
def test_contract_malformed_body(factory: AdapterTestFactory) -> None:
    """Malformed or non-JSON response yields INVALID_RESPONSE."""
    asyncio.run(assert_contract_malformed_body(factory))


@pytest.mark.parametrize("factory", ALL_ADAPTER_FACTORIES, ids=lambda f: f.name)
def test_contract_invalid_input_rejected_before_request(
    factory: AdapterTestFactory,
) -> None:
    """Invalid input is rejected before any network call (0 requests)."""
    asyncio.run(assert_contract_invalid_input_rejected_before_request(factory))


@pytest.mark.parametrize("factory", ALL_ADAPTER_FACTORIES, ids=lambda f: f.name)
def test_contract_planted_secret_not_leaked(
    factory: AdapterTestFactory,
) -> None:
    """Planted credentials and tokens are scrubbed from safe messages."""
    asyncio.run(assert_contract_planted_secret_not_leaked(factory))


@pytest.mark.parametrize("factory", ALL_ADAPTER_FACTORIES, ids=lambda f: f.name)
def test_contract_mock_mode_labelled_mock(
    factory: AdapterTestFactory,
) -> None:
    """Adapters operating in mock mode explicitly label data_origin as 'mock'."""
    asyncio.run(assert_contract_mock_mode_labelled_mock(factory))


@pytest.mark.parametrize("factory", ALL_ADAPTER_FACTORIES, ids=lambda f: f.name)
def test_contract_is_available(factory: AdapterTestFactory) -> None:
    """is_available() accurately reports false when credentials are missing."""
    assert_contract_is_available(factory)


# --- Registry and Factory Tests ---


def test_registry_get_adapter_valid_capabilities() -> None:
    """get_adapter constructs operational adapters for all supported capabilities."""
    mock_settings = Settings(
        PROVIDER_MODE="mock",
        ROUTING_PROVIDER_MODE="mock",
        PLACES_PROVIDER_MODE="mock",
    )

    geocode_adapter = get_adapter("geocode", settings=mock_settings)
    assert geocode_adapter.capability == "geocode"
    assert geocode_adapter.is_available() is True

    weather_adapter = get_adapter("weather", settings=mock_settings)
    assert weather_adapter.capability == "weather"
    assert weather_adapter.is_available() is True

    routing_adapter = get_adapter("route", settings=mock_settings)
    assert routing_adapter.capability == "route"
    assert routing_adapter.is_available() is True

    places_adapter = get_adapter("places", settings=mock_settings)
    assert places_adapter.capability == "places"
    assert places_adapter.is_available() is True


def test_registry_unavailable_routing_reported_not_constructed() -> None:
    """get_adapter reports unavailable adapters instead of constructing without keys."""
    live_settings_no_key = Settings(
        PROVIDER_MODE="live",
        ROUTING_PROVIDER_MODE="live",
        OPENROUTESERVICE_API_KEY=None,
    )

    assert is_adapter_available("route", settings=live_settings_no_key) is False

    with pytest.raises(ProviderError) as exc_info:
        get_adapter("route", settings=live_settings_no_key)

    assert exc_info.value.code == ErrorCode.AUTHENTICATION_FAILED
    assert "missing required OPENROUTESERVICE_API_KEY" in exc_info.value.message


def test_registry_unavailable_places_reported_not_constructed() -> None:
    """get_adapter reports unavailable places adapter without keys."""
    live_settings_no_key = Settings(
        PROVIDER_MODE="live",
        PLACES_PROVIDER_MODE="live",
        GEOAPIFY_API_KEY=None,
    )

    assert is_adapter_available("places", settings=live_settings_no_key) is False

    with pytest.raises(ProviderError) as exc_info:
        get_adapter("places", settings=live_settings_no_key)

    assert exc_info.value.code == ErrorCode.AUTHENTICATION_FAILED
    assert "missing required GEOAPIFY_API_KEY" in exc_info.value.message


def test_registry_unknown_capability_raises_value_error() -> None:
    """Requesting an unknown capability from registry raises ValueError."""
    with pytest.raises(ValueError) as exc_info:
        get_adapter("unknown_teleportation")

    assert "Unknown provider capability" in str(exc_info.value)
