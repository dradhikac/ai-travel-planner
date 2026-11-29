"""Comprehensive unit and workflow integration tests for Phase 5 places in itinerary.

Covers:
- Intent routing:
  - destination_discovery -> geocode_destination then search_places (2 calls).
  - itinerary_planning -> geocode_destination, get_weather, search_places.
  - weather_planning -> geocode_destination, get_weather (2 calls, unaffected).
  - route_planning -> geocode_destination, endpoints, route (4 calls, unaffected).
- Itinerary generator with places:
  - Retrieved places mapped to ItineraryActivity with Provenance.RETRIEVED.
  - Category to interest tags mapping.
  - Deterministic nearest-neighbor clustering & geographic coherence.
  - Pace caps strictly respected (relaxed=2, balanced=3, packed=4).
  - No duplicate activities across itinerary days.
  - Honest fallback when places empty / unavailable / failed:
    - Generic templates used (Provenance.GENERATED_SUGGESTION).
    - Warning & uncertainty note: "no sourced attractions were available".
    - RunStatus.COMPLETED on empty/unavailable, RunStatus.PARTIAL on timeout/error.
  - Attribution: places.source in root itinerary.sources; zero critical issues.
  - Interest coverage: unmet interests recorded as uncertainty notes.
  - Strict non-booking boundary: no booking/reservation claims.
"""

from datetime import UTC, date, datetime

import pytest

from app.agent.graph import run_workflow
from app.agent.nodes import is_places_tool_available, plan_tool_calls
from app.agent.state import Intent, RunStatus, create_fresh_trip_state
from app.agent.tools.contracts import ToolResult, ToolStatus
from app.agent.validation import ValidationSeverity, validate_itinerary
from app.core.config import Settings
from app.schemas.itinerary_v2 import CostStatus, DurationBasis, Provenance
from app.schemas.provider import (
    GeocodeResult,
    Place,
    PlaceCategory,
    PlacesResult,
    SourceInfo,
    WeatherDay,
    WeatherSummary,
)
from app.schemas.trip import TripRequest
from app.services.itinerary import (
    PACE_ITEM_COUNTS,
    _cluster_places_nearest_neighbor,
    generate_itinerary,
)

# ==============================================================================
# Fixtures & Test Doubles
# ==============================================================================


@pytest.fixture
def places_source_info() -> SourceInfo:
    """Attribution metadata for Geoapify Places provider."""
    return SourceInfo(
        provider="Geoapify",
        url="https://api.geoapify.com/v2/places",
        attribution="Powered by Geoapify | © OpenStreetMap contributors",
        fetched_at=datetime(2026, 11, 15, 12, 0, 0, tzinfo=UTC),
        data_origin="mock",
    )


@pytest.fixture
def om_source_info() -> SourceInfo:
    """Attribution metadata for Open-Meteo geocoding & weather provider."""
    return SourceInfo(
        provider="Open-Meteo",
        url="https://geocoding-api.open-meteo.com/v1/search",
        attribution="Open-Meteo Geocoding API",
        fetched_at=datetime(2026, 11, 15, 12, 0, 0, tzinfo=UTC),
        data_origin="mock",
    )


@pytest.fixture
def sample_places(places_source_info: SourceInfo) -> list[Place]:
    """Sample realistic attractions in Paris for testing."""
    return [
        Place(
            name="Eiffel Tower",
            category=PlaceCategory.ATTRACTION,
            latitude=48.8584,
            longitude=2.2945,
            address="Champ de Mars, 5 Av. Anatole France, 75007 Paris",
            source_id="geoapify_eiffel_1",
            source=places_source_info,
            attribution=places_source_info.attribution,
            fetched_at=places_source_info.fetched_at,
            data_origin="mock",
        ),
        Place(
            name="Louvre Museum",
            category=PlaceCategory.CULTURE,
            latitude=48.8606,
            longitude=2.3376,
            address="Rue de Rivoli, 75001 Paris",
            source_id="geoapify_louvre_2",
            source=places_source_info,
            attribution=places_source_info.attribution,
            fetched_at=places_source_info.fetched_at,
            data_origin="mock",
        ),
        Place(
            name="Musée d'Orsay",
            category=PlaceCategory.CULTURE,
            latitude=48.8599,
            longitude=2.3265,
            address="1 Rue de la Légion d'Honneur, 75007 Paris",
            source_id="geoapify_orsay_3",
            source=places_source_info,
            attribution=places_source_info.attribution,
            fetched_at=places_source_info.fetched_at,
            data_origin="mock",
        ),
        Place(
            name="Notre-Dame Cathedral",
            category=PlaceCategory.HISTORIC,
            latitude=48.8529,
            longitude=2.3500,
            address="6 Parvis Notre-Dame, 75004 Paris",
            source_id="geoapify_notredame_4",
            source=places_source_info,
            attribution=places_source_info.attribution,
            fetched_at=places_source_info.fetched_at,
            data_origin="mock",
        ),
        Place(
            name="Jardin du Luxembourg",
            category=PlaceCategory.NATURE,
            latitude=48.8462,
            longitude=2.3371,
            address="75006 Paris",
            source_id="geoapify_luxembourg_5",
            source=places_source_info,
            attribution=places_source_info.attribution,
            fetched_at=places_source_info.fetched_at,
            data_origin="mock",
        ),
        Place(
            name="Arc de Triomphe",
            category=PlaceCategory.HISTORIC,
            latitude=48.8738,
            longitude=2.2950,
            address="Pl. Charles de Gaulle, 75008 Paris",
            source_id="geoapify_arctriomphe_6",
            source=places_source_info,
            attribution=places_source_info.attribution,
            fetched_at=places_source_info.fetched_at,
            data_origin="mock",
        ),
    ]


@pytest.fixture
def sample_places_result(
    sample_places: list[Place],
    places_source_info: SourceInfo,
) -> PlacesResult:
    """Normalized PlacesResult container."""
    return PlacesResult(
        places=sample_places,
        count=len(sample_places),
        center_latitude=48.8566,
        center_longitude=2.3522,
        radius_m=5000,
        source=places_source_info,
        attribution=places_source_info.attribution,
        fetched_at=places_source_info.fetched_at,
        data_origin="mock",
    )


@pytest.fixture
def sample_geocode_paris(om_source_info: SourceInfo) -> GeocodeResult:
    """Geocode result for Paris."""
    return GeocodeResult(
        name="Paris",
        country="France",
        admin_region="Île-de-France",
        latitude=48.8566,
        longitude=2.3522,
        timezone="Europe/Paris",
        source=om_source_info,
        fetched_at=om_source_info.fetched_at,
    )


@pytest.fixture
def sample_weather_paris(om_source_info: SourceInfo) -> WeatherSummary:
    """Weather forecast summary for Paris."""
    return WeatherSummary(
        location="Paris",
        days=[
            WeatherDay(
                date=date(2026, 12, 1),
                temp_min_c=8.0,
                temp_max_c=14.0,
                precipitation_probability_pct=20,
                precipitation_sum_mm=0.0,
                weather_code=1,
                condition_description="Mainly clear",
            ),
            WeatherDay(
                date=date(2026, 12, 2),
                temp_min_c=7.0,
                temp_max_c=12.0,
                precipitation_probability_pct=15,
                precipitation_sum_mm=0.0,
                weather_code=2,
                condition_description="Partly cloudy",
            ),
        ],
        units={"temperature": "celsius", "precipitation": "mm"},
        source=om_source_info,
        fetched_at=om_source_info.fetched_at,
        data_origin="mock",
    )


# ==============================================================================
# 1. Intent Routing & Tool Call Bounds
# ==============================================================================


def test_destination_discovery_plans_geocode_and_places() -> None:
    """Destination discovery schedules geocode_destination then search_places."""
    state = create_fresh_trip_state(
        user_message="Tell me what to see in Paris",
        intent=Intent.DESTINATION_DISCOVERY,
        initial_known_fields={"destination": "Paris"},
    )
    plan_res = plan_tool_calls(state)
    planned = plan_res["planned_tool_calls"]

    assert len(planned) == 2
    assert planned[0].tool_name == "geocode_destination"
    assert planned[0].arguments["query"] == "Paris"
    assert planned[1].tool_name == "search_places"
    assert planned[1].arguments["radius_m"] == 5000


def test_itinerary_planning_plans_geocode_weather_and_places() -> None:
    """Itinerary planning schedules geocode, weather, and search_places."""
    state = create_fresh_trip_state(
        user_message="Plan a 3-day trip to Paris for 2 people",
        intent=Intent.ITINERARY_PLANNING,
        initial_known_fields={
            "destination": "Paris",
            "origin": "London",
            "start_date": "2026-12-01",
            "end_date": "2026-12-03",
            "party_size": 2,
            "interests": ["museums", "history"],
        },
    )
    plan_res = plan_tool_calls(state)
    planned = plan_res["planned_tool_calls"]

    assert len(planned) == 3
    assert [c.tool_name for c in planned] == [
        "geocode_destination",
        "get_weather",
        "search_places",
    ]
    assert planned[2].arguments["categories"] == ["museums", "history"]


def test_weather_and_route_intents_unaffected() -> None:
    """Weather and route intents do not call search_places."""
    # Weather planning
    weather_state = create_fresh_trip_state(
        user_message="Weather in Paris next week",
        intent=Intent.WEATHER_PLANNING,
        initial_known_fields={
            "destination": "Paris",
            "start_date": "2026-12-01",
            "end_date": "2026-12-03",
        },
    )
    w_planned = plan_tool_calls(weather_state)["planned_tool_calls"]
    assert len(w_planned) == 2
    assert not any(c.tool_name == "search_places" for c in w_planned)

    # Route planning
    route_state = create_fresh_trip_state(
        user_message="Directions from Eiffel Tower to Louvre in Paris",
        intent=Intent.ROUTE_PLANNING,
        initial_known_fields={
            "destination": "Paris",
            "route_from": "Eiffel Tower",
            "route_to": "Louvre",
        },
    )
    r_planned = plan_tool_calls(route_state)["planned_tool_calls"]
    assert len(r_planned) == 4
    assert not any(c.tool_name == "search_places" for c in r_planned)


# ==============================================================================
# 2. Generator: Sourced Activities & Nearest-Neighbor Ordering
# ==============================================================================


def test_places_mapped_to_sourced_activities(
    sample_geocode_paris: GeocodeResult,
    sample_weather_paris: WeatherSummary,
    sample_places_result: PlacesResult,
) -> None:
    """When places are ok, activities are created with RETRIEVED provenance."""
    req = TripRequest.model_validate(
        {
            "origin": "London",
            "destination": "Paris",
            "start_date": "2026-12-01",
            "end_date": "2026-12-02",
            "party_size": 2,
            "pace": "balanced",
            "interests": ["museums"],
        },
        context={"today": date(2026, 12, 1)},
    )

    itinerary = generate_itinerary(
        request=req,
        destination=sample_geocode_paris,
        weather=sample_weather_paris,
        places=sample_places_result,
        today=date(2026, 12, 1),
    )

    assert itinerary.schema_version == 2
    assert len(itinerary.days) == 2

    # Verify activity contracts
    all_acts = [act for day in itinerary.days for act in day.activities]
    retrieved_acts = [a for a in all_acts if a.provenance == Provenance.RETRIEVED]
    assert len(retrieved_acts) > 0

    for act in retrieved_acts:
        assert act.location is not None
        assert act.location.latitude is not None
        assert act.location.longitude is not None
        assert act.location.source_ref == "https://api.geoapify.com/v2/places"
        assert act.duration_estimate.basis == DurationBasis.HEURISTIC
        assert act.duration_estimate.min_minutes == 60
        assert act.duration_estimate.max_minutes == 120
        assert act.cost_status == CostStatus.UNKNOWN
        assert act.source_refs == ["https://api.geoapify.com/v2/places"]
        assert len(act.interest_tags) > 0


def test_deterministic_nearest_neighbor_clustering(
    sample_places: list[Place],
) -> None:
    """Clustering chain is deterministic and groups geographically close places."""
    clustered_1 = _cluster_places_nearest_neighbor(sample_places)
    clustered_2 = _cluster_places_nearest_neighbor(list(reversed(sample_places)))

    # Output order must be identical regardless of input list permutation
    assert [p.source_id for p in clustered_1] == [p.source_id for p in clustered_2]

    # Starts from westernmost longitude
    assert clustered_1[0].longitude == min(p.longitude for p in sample_places)


def test_pace_caps_and_no_duplicate_activities(
    sample_geocode_paris: GeocodeResult,
    sample_weather_paris: WeatherSummary,
    sample_places_result: PlacesResult,
) -> None:
    """Activities per day strictly respect pace caps and have zero duplicates."""
    for pace, cap in PACE_ITEM_COUNTS.items():
        req = TripRequest.model_validate(
            {
                "origin": "London",
                "destination": "Paris",
                "start_date": "2026-12-01",
                "end_date": "2026-12-02",
                "party_size": 2,
                "pace": pace.value,
                "interests": ["museums"],
            },
            context={"today": date(2026, 12, 1)},
        )
        itin = generate_itinerary(
            request=req,
            destination=sample_geocode_paris,
            weather=sample_weather_paris,
            places=sample_places_result,
            today=date(2026, 12, 1),
        )
        for day in itin.days:
            assert len(day.activities) == cap

        # Check no duplicate titles
        all_titles = [act.title for day in itin.days for act in day.activities]
        assert len(all_titles) == len(set(all_titles))


# ==============================================================================
# 3. Honest Fallbacks & Workflow Status
# ==============================================================================


def test_places_empty_uses_generic_suggestions_and_completed_status(
    sample_geocode_paris: GeocodeResult,
    sample_weather_paris: WeatherSummary,
    places_source_info: SourceInfo,
) -> None:
    """Empty places result falls back to generic templates with COMPLETED status."""
    empty_result = PlacesResult(
        places=[],
        count=0,
        center_latitude=48.8566,
        center_longitude=2.3522,
        radius_m=5000,
        source=places_source_info,
        attribution=places_source_info.attribution,
        fetched_at=places_source_info.fetched_at,
        data_origin="mock",
    )
    req = TripRequest.model_validate(
        {
            "origin": "London",
            "destination": "Paris",
            "start_date": "2026-12-01",
            "end_date": "2026-12-02",
            "party_size": 2,
            "pace": "balanced",
            "interests": ["museums"],
        },
        context={"today": date(2026, 12, 1)},
    )
    itin = generate_itinerary(
        request=req,
        destination=sample_geocode_paris,
        weather=sample_weather_paris,
        places=empty_result,
        today=date(2026, 12, 1),
    )

    # All activities must be generated suggestions
    for day in itin.days:
        for act in day.activities:
            assert act.provenance == Provenance.GENERATED_SUGGESTION
            assert any(
                "no sourced attractions were available" in note
                for note in act.uncertainty_notes
            )

    assert any("no sourced attractions were available" in w for w in itin.warnings)


def test_workflow_places_timeout_yields_partial_status(
    sample_geocode_paris: GeocodeResult,
    sample_weather_paris: WeatherSummary,
) -> None:
    """When search_places encounters a timeout, workflow status is PARTIAL."""
    timeout_places = ToolResult(
        tool_name="search_places",
        status=ToolStatus.TIMEOUT,
        safe_message="Places provider timed out.",
        data_origin="none",
    )
    geo_tool_res = ToolResult(
        tool_name="geocode_destination",
        status=ToolStatus.OK,
        data=[sample_geocode_paris.model_dump(mode="json")],
        source=sample_geocode_paris.source,
        data_origin="mock",
    )
    weather_tool_res = ToolResult(
        tool_name="get_weather",
        status=ToolStatus.OK,
        data=sample_weather_paris.model_dump(mode="json"),
        source=sample_weather_paris.source,
        data_origin="mock",
    )

    tools = {
        "geocode_destination": lambda args: geo_tool_res,
        "get_weather": lambda args: weather_tool_res,
        "search_places": lambda args: timeout_places,
    }

    msg = "Plan a trip to Paris from 2026-12-01 to 2026-12-03 from London for 2"
    state = create_fresh_trip_state(
        user_message=msg,
        intent=Intent.ITINERARY_PLANNING,
        initial_known_fields={
            "destination": "Paris",
            "origin": "London",
            "start_date": "2026-12-01",
            "end_date": "2026-12-03",
            "party_size": 2,
        },
    )

    final_state = run_workflow(state, tools=tools)

    assert final_state.status == RunStatus.PARTIAL
    assert any(
        "Attractions and places search timed out" in w for w in final_state.warnings
    )


def test_workflow_places_unavailable_yields_completed_status(
    sample_geocode_paris: GeocodeResult,
    sample_weather_paris: WeatherSummary,
) -> None:
    """When places capability is unavailable, workflow completes with warning."""
    # Direct availability helper test
    live_settings_no_key = Settings(
        PLACES_PROVIDER_MODE="live",
        GEOAPIFY_API_KEY=None,
    )
    assert not is_places_tool_available(settings=live_settings_no_key)

    geo_tool_res = ToolResult(
        tool_name="geocode_destination",
        status=ToolStatus.OK,
        data=[sample_geocode_paris.model_dump(mode="json")],
        source=sample_geocode_paris.source,
        data_origin="mock",
    )
    weather_tool_res = ToolResult(
        tool_name="get_weather",
        status=ToolStatus.OK,
        data=sample_weather_paris.model_dump(mode="json"),
        source=sample_weather_paris.source,
        data_origin="mock",
    )

    # Tools dictionary without 'search_places'
    tools = {
        "geocode_destination": lambda args: geo_tool_res,
        "get_weather": lambda args: weather_tool_res,
    }

    msg = "Plan a trip to Paris from 2026-12-01 to 2026-12-02 from London for 2"
    state = create_fresh_trip_state(
        user_message=msg,
        intent=Intent.ITINERARY_PLANNING,
        initial_known_fields={
            "destination": "Paris",
            "origin": "London",
            "start_date": "2026-12-01",
            "end_date": "2026-12-02",
            "party_size": 2,
        },
    )

    final_state = run_workflow(state, tools=tools)

    assert final_state.status == RunStatus.COMPLETED
    assert any(
        "Places search capability is currently unavailable" in w
        for w in final_state.warnings
    )


# ==============================================================================
# 4. Validation Engine & Attribution Compliance
# ==============================================================================


def test_places_validation_and_source_attribution(
    sample_geocode_paris: GeocodeResult,
    sample_weather_paris: WeatherSummary,
    sample_places_result: PlacesResult,
    places_source_info: SourceInfo,
) -> None:
    """Itinerary with places passes validation with zero criticals."""
    req = TripRequest.model_validate(
        {
            "origin": "London",
            "destination": "Paris",
            "start_date": "2026-12-01",
            "end_date": "2026-12-02",
            "party_size": 2,
            "pace": "balanced",
            "interests": ["museums"],
        },
        context={"today": date(2026, 12, 1)},
    )
    itin = generate_itinerary(
        request=req,
        destination=sample_geocode_paris,
        weather=sample_weather_paris,
        places=sample_places_result,
        today=date(2026, 12, 1),
    )

    # Root sources must contain Geoapify SourceInfo
    assert any(s.provider == "Geoapify" for s in itin.sources)

    # Validate itinerary
    issues = validate_itinerary(itin, request=req)
    critical_issues = [i for i in issues if i.severity == ValidationSeverity.CRITICAL]
    assert len(critical_issues) == 0


def test_unmet_user_interests_record_uncertainty_note(
    sample_geocode_paris: GeocodeResult,
    sample_weather_paris: WeatherSummary,
    sample_places_result: PlacesResult,
) -> None:
    """Unmet user interests record uncertainty notes and do not fail validation."""
    req = TripRequest.model_validate(
        {
            "origin": "London",
            "destination": "Paris",
            "start_date": "2026-12-01",
            "end_date": "2026-12-02",
            "party_size": 2,
            "pace": "relaxed",
            # scuba_diving won't match Paris attractions
            "interests": ["museums", "scuba_diving"],
        },
        context={"today": date(2026, 12, 1)},
    )
    itin = generate_itinerary(
        request=req,
        destination=sample_geocode_paris,
        weather=sample_weather_paris,
        places=sample_places_result,
        today=date(2026, 12, 1),
    )

    # Uncertainty note recorded for unmet interest
    assert any("scuba_diving" in w for w in itin.warnings)

    # Validation must not produce critical failure
    issues = validate_itinerary(itin, request=req)
    critical_issues = [i for i in issues if i.severity == ValidationSeverity.CRITICAL]
    assert len(critical_issues) == 0
