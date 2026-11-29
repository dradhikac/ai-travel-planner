"""Provider adapter contract test harness and test factories."""

from tests.contracts.adapter_contract import (
    ALL_ADAPTER_FACTORIES,
    GEOCODE_FACTORY,
    ROUTING_FACTORY,
    WEATHER_FACTORY,
    AdapterTestFactory,
    TrackingTransport,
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

__all__ = [
    "ALL_ADAPTER_FACTORIES",
    "AdapterTestFactory",
    "GEOCODE_FACTORY",
    "ROUTING_FACTORY",
    "TrackingTransport",
    "WEATHER_FACTORY",
    "assert_contract_auth_failure_one_attempt",
    "assert_contract_empty_result",
    "assert_contract_invalid_input_rejected_before_request",
    "assert_contract_is_available",
    "assert_contract_malformed_body",
    "assert_contract_mock_mode_labelled_mock",
    "assert_contract_planted_secret_not_leaked",
    "assert_contract_rate_limited",
    "assert_contract_success_envelope",
    "assert_contract_timeout",
]
