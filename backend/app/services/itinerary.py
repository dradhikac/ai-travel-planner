"""Deterministic itinerary generator service for AI Travel Concierge.

Transforms verified trip intake requests, destination coordinates, and normalized
weather forecasts into structured, daily itineraries with explicit provenance.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Final

from app.providers.geoapify.client import INTEREST_TAG_MAPPING
from app.schemas.itinerary_v2 import (
    ActivityLocation,
    CostStatus,
    DurationBasis,
    DurationEstimate,
    ItineraryActivity,
)
from app.schemas.provider import (
    GeocodeResult,
    Place,
    PlacesResult,
    Provenance,
    SourceInfo,
    WeatherDay,
    WeatherSummary,
)
from app.schemas.trip import (
    Itinerary,
    ItineraryDay,
    PacePreference,
    TimeOfDay,
    TripRequest,
)

# Documented constants
# Generator schedules items strictly below validation pace caps (PACE_ACTIVITY_CAPS
# in app.agent.validation):
# - relaxed: schedules 2 (validation cap: 3)
# - balanced: schedules 3 (validation cap: 4)
# - packed: schedules 4 (validation cap: 5)
PACE_ITEM_COUNTS: Final[dict[PacePreference, int]] = {
    PacePreference.RELAXED: 2,
    PacePreference.BALANCED: 3,
    PacePreference.PACKED: 4,
}

LOW_BUDGET_THRESHOLD_PER_DAY: Final[Decimal] = Decimal("50.00")
PACKED_LONG_TRIP_DAYS: Final[int] = 7
RAIN_PROBABILITY_THRESHOLD_PCT: Final[int] = 40
ADVISORY_NOTE: Final[str] = (
    "Opening hours, admission details, and visitor guidelines should be "
    "verified locally or via official venues."
)


@dataclass(frozen=True)
class ActivityTemplate:
    """Generic activity template without vendor-specific names or unverified prices."""

    category: str
    title_template: str
    description_template: str
    is_indoor: bool
    preferred_time: TimeOfDay


# Curated catalog of generic activity templates keyed by traveler interests
GENERIC_TEMPLATES: Final[dict[str, list[ActivityTemplate]]] = {
    "food": [
        ActivityTemplate(
            category="food",
            title_template="Market Stall & Bakery Sampling in {destination}",
            description_template=(
                "Taste freshly prepared morning specialties and local baked goods "
                "at central food market stalls across {destination}."
            ),
            is_indoor=True,
            preferred_time=TimeOfDay.MORNING,
        ),
        ActivityTemplate(
            category="food",
            title_template="Regional Culinary Food Hall Tasting in {destination}",
            description_template=(
                "Experience authentic regional delicacies and artisanal pantry "
                "staples at a community dining hall in {destination}."
            ),
            is_indoor=True,
            preferred_time=TimeOfDay.AFTERNOON,
        ),
        ActivityTemplate(
            category="food",
            title_template="Traditional Dinner Experience in {destination}",
            description_template=(
                "Savour traditional multi-course dining reflecting centuries of local "
                "gastronomic heritage in {destination}."
            ),
            is_indoor=True,
            preferred_time=TimeOfDay.EVENING,
        ),
    ],
    "museums": [
        ActivityTemplate(
            category="museums",
            title_template="Major Art & Cultural Gallery Visit in {destination}",
            description_template=(
                "Admire permanent exhibitions, fine arts collections, and cultural "
                "artifacts at a premier municipal museum in {destination}."
            ),
            is_indoor=True,
            preferred_time=TimeOfDay.MORNING,
        ),
        ActivityTemplate(
            category="museums",
            title_template="Science & Regional History Museum in {destination}",
            description_template=(
                "Explore historical displays, interactive technological models, "
                "and heritage collections in {destination}."
            ),
            is_indoor=True,
            preferred_time=TimeOfDay.AFTERNOON,
        ),
        ActivityTemplate(
            category="museums",
            title_template="Contemporary Arts Exhibition in {destination}",
            description_template=(
                "Discover modern local artwork, photography installations, and "
                "sculpture galleries in {destination}."
            ),
            is_indoor=True,
            preferred_time=TimeOfDay.EVENING,
        ),
    ],
    "nature": [
        ActivityTemplate(
            category="nature",
            title_template="Botanical Gardens & Parkland Stroll in {destination}",
            description_template=(
                "Walk along manicured garden paths, native plant collections, and "
                "quiet green corridors in {destination}."
            ),
            is_indoor=False,
            preferred_time=TimeOfDay.MORNING,
        ),
        ActivityTemplate(
            category="nature",
            title_template="Waterfront & Scenic Viewpoint Walk in {destination}",
            description_template=(
                "Take in panoramic vistas, coastal walkways, and scenic riverside "
                "trails across {destination}."
            ),
            is_indoor=False,
            preferred_time=TimeOfDay.AFTERNOON,
        ),
        ActivityTemplate(
            category="nature",
            title_template="Sunset Parklands Promenade in {destination}",
            description_template=(
                "Enjoy natural sunset light and evening fresh air from an open public "
                "lookout in {destination}."
            ),
            is_indoor=False,
            preferred_time=TimeOfDay.EVENING,
        ),
    ],
    "history": [
        ActivityTemplate(
            category="history",
            title_template="Historic Quarter Walking Exploration in {destination}",
            description_template=(
                "Stroll through historic architectural streets, heritage squares, "
                "and ancient civic monuments in {destination}."
            ),
            is_indoor=False,
            preferred_time=TimeOfDay.MORNING,
        ),
        ActivityTemplate(
            category="history",
            title_template="Heritage Archive & Historical Library in {destination}",
            description_template=(
                "Explore vintage town records, architectural exhibitions, and historic "
                "documents maintained in {destination}."
            ),
            is_indoor=True,
            preferred_time=TimeOfDay.AFTERNOON,
        ),
        ActivityTemplate(
            category="history",
            title_template="Illuminated Heritage Landmarks in {destination}",
            description_template=(
                "View ancient defensive walls, historic gateways, and illuminated "
                "civic edifices in {destination}."
            ),
            is_indoor=False,
            preferred_time=TimeOfDay.EVENING,
        ),
    ],
    "shopping": [
        ActivityTemplate(
            category="shopping",
            title_template="Artisanal Craft Market Browsing in {destination}",
            description_template=(
                "Discover handmade ceramics, woven textiles, and traditional craft "
                "goods made by local artisans in {destination}."
            ),
            is_indoor=True,
            preferred_time=TimeOfDay.MORNING,
        ),
        ActivityTemplate(
            category="shopping",
            title_template="Independent Boutiques & Specialty Shops in {destination}",
            description_template=(
                "Browse local stationery shops, regional pantry shops, and independent "
                "ateliers in {destination}."
            ),
            is_indoor=True,
            preferred_time=TimeOfDay.AFTERNOON,
        ),
        ActivityTemplate(
            category="shopping",
            title_template="Covered Commercial Arcade Exploration in {destination}",
            description_template=(
                "Stroll through protected 19th-century shopping arcades and design "
                "boutiques in {destination}."
            ),
            is_indoor=True,
            preferred_time=TimeOfDay.EVENING,
        ),
    ],
    "nightlife": [
        ActivityTemplate(
            category="nightlife",
            title_template="Acoustic Music & Cultural Performance in {destination}",
            description_template=(
                "Attend evening live musical performances, theatre presentations, "
                "or acoustic recitals in {destination}."
            ),
            is_indoor=True,
            preferred_time=TimeOfDay.EVENING,
        ),
        ActivityTemplate(
            category="nightlife",
            title_template="Social Hospitality & Evening Lounge in {destination}",
            description_template=(
                "Unwind with house-blended infusions, teas, and local refreshments at "
                "a lively evening gathering spot in {destination}."
            ),
            is_indoor=True,
            preferred_time=TimeOfDay.EVENING,
        ),
    ],
    "general": [
        ActivityTemplate(
            category="general",
            title_template="Civic Centre & Main Square Discovery in {destination}",
            description_template=(
                "Get oriented with main avenues, civic architecture, and public plazas "
                "in {destination}."
            ),
            is_indoor=False,
            preferred_time=TimeOfDay.MORNING,
        ),
        ActivityTemplate(
            category="nature",
            title_template="Scenic Public Park Walk in {destination}",
            description_template=(
                "Stroll through civic parks and fountain courtyards in {destination}."
            ),
            is_indoor=False,
            preferred_time=TimeOfDay.MORNING,
        ),
        ActivityTemplate(
            category="general",
            title_template="Cultural Quarter & Neighbourhood Stroll in {destination}",
            description_template=(
                "Wander through vibrant residential districts, public courtyards, and "
                "scenic lanes in {destination}."
            ),
            is_indoor=True,
            preferred_time=TimeOfDay.AFTERNOON,
        ),
        ActivityTemplate(
            category="general",
            title_template="Evening Promenade & Leisure Walk in {destination}",
            description_template=(
                "Join locals on an evening promenade along pedestrian boulevards and "
                "waterfront paths in {destination}."
            ),
            is_indoor=False,
            preferred_time=TimeOfDay.EVENING,
        ),
    ],
}


def _normalize_key(text: str) -> str:
    """Normalize string for deterministic matching and tag deduplication."""
    return " ".join(text.strip().split()).casefold()


def _cluster_places_nearest_neighbor(places: Sequence[Place]) -> list[Place]:
    """Sort places deterministically using a greedy nearest-neighbor chain.

    Starting from the westernmost place (min longitude, min latitude, min source_id),
    repeatedly selects the closest unvisited place by squared Euclidean distance.
    Ties broken by stable source_id.
    """
    if not places:
        return []
    remaining = list(places)
    start_place = min(remaining, key=lambda p: (p.longitude, p.latitude, p.source_id))
    remaining.remove(start_place)
    ordered = [start_place]

    while remaining:
        curr = ordered[-1]
        next_place = min(
            remaining,
            key=lambda p: (
                (p.latitude - curr.latitude) ** 2 + (p.longitude - curr.longitude) ** 2,
                p.source_id,
            ),
        )
        remaining.remove(next_place)
        ordered.append(next_place)

    return ordered


def _resolve_destination_label(destination: GeocodeResult | str) -> str:
    """Extract human-readable label from destination input."""
    if isinstance(destination, GeocodeResult):
        if destination.admin_region:
            return (
                f"{destination.name}, {destination.admin_region}, {destination.country}"
            )
        return f"{destination.name}, {destination.country}"
    return destination.strip()


def _get_time_slots_for_pace(pace: PacePreference) -> list[TimeOfDay]:
    """Map travel pace to ordered daily time of day slots."""
    if pace == PacePreference.RELAXED:
        return [TimeOfDay.MORNING, TimeOfDay.AFTERNOON]
    if pace == PacePreference.PACKED:
        return [
            TimeOfDay.MORNING,
            TimeOfDay.AFTERNOON,
            TimeOfDay.AFTERNOON,
            TimeOfDay.EVENING,
        ]
    # Default BALANCED
    return [TimeOfDay.MORNING, TimeOfDay.AFTERNOON, TimeOfDay.EVENING]


def _gather_candidate_templates(
    interests: Sequence[str],
) -> list[ActivityTemplate]:
    """Collect templates matching user interests with general fallback."""
    matched: list[ActivityTemplate] = []
    seen_titles: set[str] = set()

    # Normalize user interests
    for interest in interests:
        norm = interest.strip().lower()
        if norm in GENERIC_TEMPLATES:
            for tmpl in GENERIC_TEMPLATES[norm]:
                if tmpl.title_template not in seen_titles:
                    seen_titles.add(tmpl.title_template)
                    matched.append(tmpl)

    # Always ensure fallback templates are available
    for tmpl in GENERIC_TEMPLATES["general"]:
        if tmpl.title_template not in seen_titles:
            seen_titles.add(tmpl.title_template)
            matched.append(tmpl)

    return matched


def _calculate_budget_allocation(
    request: TripRequest,
    total_days: int,
) -> str:
    """Calculate per-day planning allocation or mark unknown."""
    if request.budget_amount is not None and request.currency is not None:
        daily_total = request.budget_amount / Decimal(total_days)
        per_person = daily_total / Decimal(request.party_size)
        return (
            f"Rough planning allocation: ~{daily_total:.2f} {request.currency}/day "
            f"(~{per_person:.2f} {request.currency} per person/day, estimate, not a "
            "price quote). Flights and accommodation are unquoted "
            "(no live rates retrieved)."
        )
    return "unknown (no budget specified; flights and accommodation unquoted)"


def _compile_warnings(
    request: TripRequest,
    total_days: int,
    weather: WeatherSummary | None,
    trip_dates: list[date],
    reference_today: date,
) -> list[str]:
    """Compile comprehensive planning warnings and data limitations."""
    warnings: list[str] = []

    # 1. Weather availability check
    if weather is None:
        warnings.append(
            "Weather forecast could not be retrieved; itinerary generated without "
            "weather context (weather marked unknown)."
        )
    else:
        # Check for mock data in use
        if (
            weather.data_origin == "mock"
            or getattr(weather.source, "data_origin", None) == "mock"
        ):
            warnings.append(
                "Mock weather data in use (data_origin='mock'). Real-time conditions "
                "are not reflected."
            )

        # Check for missing weather on specific dates
        covered_dates = {w.date for w in weather.days}
        missing_dates = [d for d in trip_dates if d not in covered_dates]
        if missing_dates:
            warnings.append(
                f"Weather forecast is missing for {len(missing_dates)} of {total_days} "
                "trip days; weather marked unknown for those dates."
            )

        # Check for out-of-horizon dates note from provider
        if weather.horizon_note:
            warnings.append(f"Weather horizon note: {weather.horizon_note}")
        elif (trip_dates[-1] - reference_today).days > 16:
            warnings.append(
                "Some trip dates exceed the 16-day forecast horizon. Check back closer "
                "to departure for live weather."
            )

    # 2. Budget threshold warning
    if request.budget_amount is not None and request.currency is not None:
        daily_per_person = request.budget_amount / (
            Decimal(total_days) * Decimal(request.party_size)
        )
        if daily_per_person < LOW_BUDGET_THRESHOLD_PER_DAY:
            warnings.append(
                f"Low budget warning: ~{daily_per_person:.2f} {request.currency} per "
                f"person/day is below the standard planning baseline of "
                f"{LOW_BUDGET_THRESHOLD_PER_DAY:.2f} {request.currency}/day. Consider "
                "allocating additional funds for transit and dining."
            )

    # 3. Packed pace with long trip duration warning
    if request.pace == PacePreference.PACKED and total_days > PACKED_LONG_TRIP_DAYS:
        warnings.append(
            f"Pace warning: Packed itinerary schedule spanning {total_days} days may "
            "induce traveler fatigue. Consider adding resting periods."
        )

    return warnings


def generate_itinerary(
    request: TripRequest,
    destination: GeocodeResult | str,
    weather: WeatherSummary | None = None,
    places: PlacesResult | None = None,
    today: date | None = None,
    weather_as_item: bool = False,
) -> Itinerary:
    """Generate a pure, deterministic day-by-day travel itinerary.

    Args:
        request: Validated TripRequest intake model.
        destination: Normalized GeocodeResult or destination name string.
        weather: Optional WeatherSummary forecast from external provider.
        places: Optional PlacesResult with discovered points of interest.
        today: Injectable reference date for deterministic testing.
        weather_as_item: If True, prepends a dedicated retrieved weather briefing item.
                         If False (default), integrates weather details into item notes
                         and source references, strictly preserving pace item counts.

    Returns:
        Structured Itinerary instance conforming to Pydantic domain contracts.
    """
    reference_today = today or request.get_today()
    destination_label = _resolve_destination_label(destination)

    # Compute calendar trip dates
    trip_dates: list[date] = []
    curr_date = request.start_date
    while curr_date <= request.end_date:
        trip_dates.append(curr_date)
        curr_date = curr_date + timedelta(days=1)

    total_days = len(trip_dates)
    time_slots = _get_time_slots_for_pace(request.pace)
    required_item_count = PACE_ITEM_COUNTS[request.pace]
    candidate_templates = _gather_candidate_templates(request.interests)
    budget_allocation_text = _calculate_budget_allocation(request, total_days)

    # Weather map for O(1) date lookup
    weather_by_date: dict[date, WeatherDay] = {}
    if weather is not None:
        for w in weather.days:
            weather_by_date[w.date] = w

    # Compile warnings
    warnings = _compile_warnings(
        request=request,
        total_days=total_days,
        weather=weather,
        trip_dates=trip_dates,
        reference_today=reference_today,
    )

    # Prepare places discovery & deterministic clustering
    has_sourced_places = places is not None and len(places.places) > 0
    ordered_places: list[Place] = []
    if has_sourced_places:
        seen_place_ids: set[str] = set()
        unique_places: list[Place] = []
        for p in places.places:
            if p.source_id not in seen_place_ids:
                seen_place_ids.add(p.source_id)
                unique_places.append(p)
        ordered_places = _cluster_places_nearest_neighbor(unique_places)
    else:
        # Fallback when places are empty, failed, or unavailable
        fallback_msg = (
            "no sourced attractions were available; generated suggestions used."
        )
        if fallback_msg not in warnings:
            warnings.append(fallback_msg)

    # Distribute places across days according to pace caps
    usable_places = min(len(ordered_places), total_days * required_item_count)
    base_per_day = usable_places // total_days if total_days > 0 else 0
    rem_places = usable_places % total_days if total_days > 0 else 0

    day_place_counts = [
        min(required_item_count, base_per_day + (1 if d < rem_places else 0))
        for d in range(total_days)
    ]
    place_cursor = 0

    itinerary_days: list[ItineraryDay] = []
    template_cursor = 0

    for day_idx, day_date in enumerate(trip_dates, start=1):
        day_weather = weather_by_date.get(day_date)
        is_rainy = (
            day_weather is not None
            and day_weather.precipitation_probability_pct
            >= RAIN_PROBABILITY_THRESHOLD_PCT
        )

        # Weather note and source attribution
        if day_weather is not None:
            weather_desc = (
                f"Forecast: {day_weather.condition_description}, "
                f"{day_weather.temp_min_c:.1f}°C to {day_weather.temp_max_c:.1f}°C, "
                f"rain chance {day_weather.precipitation_probability_pct}%."
            )
            weather_source_url: str | None = weather.source.url if weather else None
        else:
            weather_desc = (
                "Weather forecast is unknown for this date. "
                "Check closer to departure date."
            )
            weather_source_url = None

        day_activities: list[ItineraryActivity] = []

        # Optional dedicated weather item
        if weather_as_item:
            w_prov = (
                Provenance.RETRIEVED if day_weather is not None else Provenance.UNKNOWN
            )
            w_sources = (
                [weather_source_url]
                if (day_weather is not None and weather_source_url)
                else []
            )
            day_activities.append(
                ItineraryActivity(
                    id=f"day_{day_idx}_act_1",
                    title=f"Weather Briefing: {destination_label}",
                    description=weather_desc,
                    time_of_day=TimeOfDay.MORNING.value,
                    interest_tags=["weather"],
                    location=None,
                    duration_estimate=DurationEstimate(
                        min_minutes=5,
                        max_minutes=15,
                        basis=DurationBasis.HEURISTIC,
                    ),
                    source_refs=w_sources,
                    provenance=w_prov,
                    cost_status=CostStatus.UNKNOWN,
                    cost_note=None,
                    uncertainty_notes=[
                        (
                            f"Retrieved from {weather.source.provider}."
                            if day_weather is not None and weather is not None
                            else "No weather data retrieved."
                        )
                    ],
                )
            )

        # 1. Schedule retrieved places allocated to this day
        day_place_count = (
            day_place_counts[day_idx - 1] if day_idx - 1 < len(day_place_counts) else 0
        )
        allocated_places = (
            ordered_places[place_cursor : place_cursor + day_place_count]
            if has_sourced_places
            else []
        )
        place_cursor += len(allocated_places)

        for p in allocated_places:
            slot_idx = len(day_activities)
            time_slot = time_slots[slot_idx % len(time_slots)]
            act_id = f"day_{day_idx}_act_{slot_idx + 1}"

            # Honest discovery description without unverified hours or pricing
            if p.address:
                desc = f"Visit {p.name} ({p.address})."
            else:
                desc = f"Visit {p.name} in {destination_label}."

            # Category and interest tag mapping
            matched_tags = [p.category.value]
            for req_int in request.interests:
                norm_int = _normalize_key(req_int)
                if (
                    norm_int == p.category.value
                    or INTEREST_TAG_MAPPING.get(norm_int) == p.category
                ) and norm_int not in matched_tags:
                    matched_tags.append(norm_int)

            place_notes = [
                ADVISORY_NOTE,
                (
                    f"Retrieved from {p.source.provider}. "
                    "Indicative discovery, not a booking or reservation."
                ),
            ]
            if slot_idx == 0:
                place_notes.append(weather_desc)
                if is_rainy:
                    rain_prob = day_weather.precipitation_probability_pct
                    place_notes.append(
                        f"High rain probability ({rain_prob}%); "
                        "indoor activities prioritized."
                    )
            elif day_weather is None:
                place_notes.append(
                    "Weather forecast is unknown for this date. "
                    "Check closer to departure date."
                )

            day_activities.append(
                ItineraryActivity(
                    id=act_id,
                    title=p.name,
                    description=desc,
                    time_of_day=time_slot.value,
                    interest_tags=matched_tags,
                    location=ActivityLocation(
                        name=p.name,
                        latitude=p.latitude,
                        longitude=p.longitude,
                        source_ref=p.source.url,
                    ),
                    duration_estimate=DurationEstimate(
                        min_minutes=60,
                        max_minutes=120,
                        basis=DurationBasis.HEURISTIC,
                    ),
                    source_refs=[p.source.url],
                    provenance=Provenance.RETRIEVED,
                    cost_status=CostStatus.UNKNOWN,
                    cost_note=None,
                    uncertainty_notes=place_notes,
                )
            )

        # 2. Fill remaining daily slots with generic activity templates
        slots_needed = max(0, required_item_count - len(allocated_places))
        day_templates: list[ActivityTemplate] = []
        for _ in range(slots_needed):
            tmpl = candidate_templates[template_cursor % len(candidate_templates)]
            day_templates.append(tmpl)
            template_cursor += 1

        # Rain-driven ordering: prioritize indoor activities on rainy days
        if is_rainy:
            day_templates.sort(key=lambda t: 0 if t.is_indoor else 1)
        else:
            day_templates.sort(key=lambda t: 1 if t.is_indoor else 0)

        for tmpl in day_templates:
            slot_idx = len(day_activities)
            time_slot = time_slots[slot_idx % len(time_slots)]
            title = tmpl.title_template.format(destination=destination_label)
            description = tmpl.description_template.format(
                destination=destination_label
            )

            item_notes: list[str] = [ADVISORY_NOTE]
            if not has_sourced_places:
                item_notes.append(
                    "no sourced attractions were available; generated suggestions used."
                )
            if slot_idx == 0:
                item_notes.append(weather_desc)
                if is_rainy:
                    rain_prob = day_weather.precipitation_probability_pct
                    item_notes.append(
                        f"High rain probability ({rain_prob}%); "
                        "indoor activities prioritized."
                    )
            elif day_weather is None:
                item_notes.append(
                    "Weather forecast is unknown for this date. "
                    "Check closer to departure date."
                )

            act_id = f"day_{day_idx}_act_{slot_idx + 1}"
            source_refs = (
                [weather_source_url]
                if (slot_idx == 0 and weather_source_url and day_weather is not None)
                else []
            )

            cost_status = (
                CostStatus.ESTIMATE if budget_allocation_text else CostStatus.UNKNOWN
            )
            cost_note = budget_allocation_text if budget_allocation_text else None

            dest_location: ActivityLocation | None = None
            if isinstance(destination, GeocodeResult):
                dest_location = ActivityLocation(
                    name=destination.name,
                    latitude=destination.latitude,
                    longitude=destination.longitude,
                    source_ref=destination.source.url if destination.source else None,
                )

            day_activities.append(
                ItineraryActivity(
                    id=act_id,
                    title=title,
                    description=description,
                    time_of_day=time_slot.value,
                    interest_tags=[tmpl.category],
                    location=dest_location,
                    duration_estimate=DurationEstimate(
                        min_minutes=60,
                        max_minutes=120,
                        basis=DurationBasis.HEURISTIC,
                    ),
                    source_refs=source_refs,
                    provenance=Provenance.GENERATED_SUGGESTION,
                    cost_status=cost_status,
                    cost_note=cost_note,
                    uncertainty_notes=item_notes,
                )
            )

        itinerary_days.append(
            ItineraryDay(
                day_number=day_idx,
                date=day_date,
                activities=day_activities,
            )
        )

    # Check interest coverage across scheduled activities
    scheduled_tags = {
        _normalize_key(tag)
        for day in itinerary_days
        for act in day.activities
        for tag in act.interest_tags
    }
    for interest in request.interests:
        norm_int = _normalize_key(interest)
        if norm_int not in scheduled_tags:
            unmet_note = (
                f"No sourced attractions or curated templates matched requested "
                f"interest: {interest}."
            )
            if unmet_note not in warnings:
                warnings.append(unmet_note)
            if itinerary_days and unmet_note not in itinerary_days[0].uncertainty_notes:
                itinerary_days[0].uncertainty_notes.append(unmet_note)

    start_iso = request.start_date.isoformat()
    retrieved_count = sum(
        1
        for day in itinerary_days
        for act in day.activities
        if act.provenance == Provenance.RETRIEVED
    )
    if retrieved_count > 0:
        summary_text = (
            f"{total_days}-day itinerary for {destination_label} starting {start_iso} "
            f"({request.pace.value} pace, party of {request.party_size}). "
            f"{budget_allocation_text} Sourced attractions and suggestions included."
        )
    else:
        summary_text = (
            f"{total_days}-day itinerary for {destination_label} starting {start_iso} "
            f"({request.pace.value} pace, party of {request.party_size}). "
            f"{budget_allocation_text} All activities are generated suggestions."
        )
    if len(summary_text) > 500:
        summary_text = summary_text[:497] + "..."

    sources: list[SourceInfo] = []
    if weather is not None and weather.source is not None:
        sources.append(weather.source)
    if isinstance(destination, GeocodeResult) and destination.source is not None:
        if destination.source not in sources:
            sources.append(destination.source)
    if places is not None and places.source is not None:
        if places.source not in sources:
            sources.append(places.source)

    return Itinerary(
        schema_version=2,
        days=itinerary_days,
        summary=summary_text,
        sources=sources,
        warnings=warnings,
    )
