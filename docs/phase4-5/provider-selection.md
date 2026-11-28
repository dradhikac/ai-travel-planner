# Phase 5 Provider Access Confirmation, Licensing Terms, and Selection Decision

- **Document Version**: 1.0.0
- **Verification Date**: 2026-11-28
- **Author Role**: Documentation & Planning (`DOCUMENTATION / PLANNING`)
- **Status**: **Recommendation Pending Human Developer Approval**
- **Strict Boundary**: AI Travel Concierge is an AI-powered travel research and planning concierge, **NOT a booking engine**. Never claim or imply that a booking, reservation, purchase, payment, cancellation, or ticketing transaction occurred. All outputs, documentation, and user interfaces must respect this non-negotiable boundary. Any flight or hotel data ever displayed must carry provider, `fetched_at`, and the explicit notice `"indicative, not bookable here"`.

---

## 1. Executive Summary & Verification Methodology

Phase 5 introduces comprehensive travel domain integrations and durable data persistence in PostgreSQL (user profiles, preferences, saved trips, trip messages, itinerary versions, and tool-run audit logs). To support rich destination itineraries, the application requires:
1. **Places / Attractions (POIs)**: Nearby search by geographic coordinates and radius, category filtering, structured addresses, and points of interest.
2. **Routing / Transit Feasibility**: Distance (km), duration (minutes), and modality (walking, cycling, driving) between origins, destinations, and scheduled POIs.
3. **Geocoding**: Resolving user destination query strings to normalized coordinates, country names, and IANA timezones.
4. **Weather**: Historical forecast snapshots for scheduled itinerary date ranges.
5. **Flights / Hotels (Optional)**: Evaluation of developer access, licensing constraints, and feasibility.

### Verification Standards & Truthfulness
Every candidate evaluated in this document was researched against official developer documentation, API usage guidelines, and terms of service accessed on **2026-11-28**.
- **VERIFIED**: Official documentation and terms were directly inspected and verified with live URLs and cited dates.
- **NOT VERIFIED**: Any constraint or term that could not be independently corroborated is explicitly marked as NOT VERIFIED.
- **Relational Persistence Requirement**: Because Phase 5 persists itinerary versions and snapshot history in PostgreSQL, provider licensing **must legally permit server-side storage and caching** of retrieved records. Providers that prohibit database warehousing or restrict caching to short TTLs (such as 30 days or 24 hours) are disqualified.
- **Credential Protection**: No secrets, tokens, or live API keys are written, requested, or stored in this repository. All configurations document variable names only. Missing keys must gracefully degrade to offline mock fixtures or informative degraded statuses, never crashing the application.

---

## 2. Category 1: Places & Attractions (Required Target)

We evaluated four provider candidates for points of interest (POI) discovery. Two open-data candidates permit long-term relational persistence, while two commercial mapping providers strictly forbid it.

### Candidate 1 (Recommended Primary): Geoapify Places API

- **Status**: **VERIFIED** (Inspected 2026-11-28)
- **Official Documentation URL**: [https://apidocs.geoapify.com/docs/places/](https://apidocs.geoapify.com/docs/places/)
- **Product Overview URL**: [https://www.geoapify.com/places-api](https://www.geoapify.com/places-api)
- **Terms & Conditions URL**: [https://www.geoapify.com/terms-and-conditions](https://www.geoapify.com/terms-and-conditions)

#### Technical Specification
- **Endpoint**:
  `GET https://api.geoapify.com/v2/places`
- **Authentication**: API key required via query parameter `apiKey` (`GEOAPIFY_API_KEY`).
- **Nearby Search & Radius Parameters**:
  - `categories` (*Required/Recommended*, string): Comma-separated list of place categories (e.g., `tourism.attraction`, `tourism.sights`, `entertainment.culture`, `catering.restaurant`, `leisure.park`).
  - `filter` (*Required*, string): Geometric circle boundary in format `circle:{lon},{lat},{radius_in_meters}` (e.g., `circle:2.3522,48.8566,5000`).
  - `bias` (*Optional*, string): Proximity sorting bias in format `proximity:{lon},{lat}` to rank closest POIs first.
  - `limit` (*Optional*, integer): Number of results to return (default: `20`, range: `1` to `500`).
  - `lang` (*Optional*, string): Language code for localized names (e.g., `en`).
- **Fields Returned**:
  Geoapify returns a GeoJSON FeatureCollection. Each feature in `features[].properties` contains:
  - `name`: Place name (e.g., `"Musée du Louvre"`).
  - `categories`: List of category strings (e.g., `["tourism", "tourism.attraction", "entertainment.culture"]`).
  - `lat` / `lon`: Floating-point geographic coordinates.
  - `formatted`: Full human-readable street address.
  - `address_line1`: Primary street address line.
  - `address_line2`: City, postal code, and country line.
  - `place_id`: Stable unique identifier for the place.
  - `datasource`: Data origin metadata (`raw.osm_id`, `raw.osm_type`).

#### Free-Tier & Rate Limits
- **Daily Quota**: **3,000 API credits/day** on the free tier.
- **Rate Limit**: **5 requests/second** burst limit on the free tier.
- **Cost Weight**: Standard place queries returning up to 20 places consume 1 credit per call.
- **Commercial Usage**: Permitted on the free tier provided attribution rules are observed.

#### Licensing & Database Storage Evaluation
- **Data Licence**: OpenStreetMap (OSM) data licensed under Open Data Commons Open Database License (ODbL).
- **Database Storage & Caching**: **EXPLICITLY PERMITTED**. Geoapify's terms and documentation explicitly state that developers are permitted to store, cache, and index Places API responses in their own databases with no time limits.
- **Attribution Notice**: Required. Text: `"Powered by Geoapify | © OpenStreetMap contributors"` linking to `https://www.geoapify.com` and `https://www.openstreetmap.org/copyright`.

---

### Candidate 2 (Viable Alternative): OpenTripMap API

- **Status**: **VERIFIED** (Inspected 2026-11-28)
- **Official Documentation URL**: [https://opentripmap.io/docs](https://opentripmap.io/docs)
- **API Portal URL**: [https://opentripmap.org](https://opentripmap.org)
- **Terms & License URL**: [https://opentripmap.org](https://opentripmap.org) (ODbL terms)

#### Technical Specification
- **Endpoints**:
  - Radius Search: `GET https://api.opentripmap.com/0.1/{lang}/places/radius`
  - Place Details: `GET https://api.opentripmap.com/0.1/{lang}/places/xid/{xid}`
- **Authentication**: API key required via query parameter `apikey` (`OPENTRIPMAP_API_KEY`).
- **Nearby Search & Radius Parameters**:
  - `radius` (*Required*, integer): Search radius in meters (e.g., `5000`).
  - `lon` (*Required*, float): Longitude of center point.
  - `lat` (*Required*, float): Latitude of center point.
  - `kinds` (*Optional*, string): Comma-separated category filters (e.g., `interesting_places`, `museums`, `historic`, `cultural`).
  - `rate` (*Optional*, string): Minimum importance rating filter (`1`, `2`, or `3`).
  - `format` (*Optional*, string): `json` or `geojson`.
  - `limit` (*Optional*, integer): Result count cap.
- **Fields Returned**:
  - Radius endpoint returns: `xid` (unique object ID), `name`, `dist` (distance in meters), `rate`, `wikidata`, `kinds`, and `point` (`{ "lon": float, "lat": float }`).
  - Details endpoint (`/places/xid/{xid}`) returns: `name`, `address` (city, road, house_number, country), `wikipedia_extracts`, `image`, `url`, and preview metadata.

#### Free-Tier & Rate Limits
- **Daily Quota**: Free tier upon registration offers **~1,000 requests/hour** and up to **5,000 requests/day**.
- **Commercial Usage**: Permitted under ODbL terms with proper attribution.

#### Licensing & Database Storage Evaluation
- **Data Licence**: Open Data Commons Open Database License (ODbL), derived from OpenStreetMap, Wikidata, and Wikipedia.
- **Database Storage & Caching**: **EXPLICITLY PERMITTED**. OpenTripMap explicitly permits caching, indexing, and storing records in local and relational databases.
- **Attribution Notice**: Required. Text: `"Places data by OpenTripMap and contributors (ODbL / OpenStreetMap)"`.

---

### Candidate 3 (Disqualified): Google Places API (New & Legacy)

- **Status**: **VERIFIED** (Inspected 2026-11-28)
- **Official Terms URL**: [https://cloud.google.com/maps-platform/terms](https://cloud.google.com/maps-platform/terms)
- **Service Specific Terms**: Section 3.2.3(a) ("No Caching")
- **Disqualification Reason**:
  - **Strict No-Caching Rule**: Google Maps Platform terms strictly forbid storing, indexing, pre-fetching, or caching Google Places content (business names, addresses, ratings, photos, descriptions) outside the service.
  - **Narrow Exceptions**: Only `place_id` can be retained indefinitely. Latitude and longitude coordinates may only be temporarily cached for up to **30 consecutive calendar days**, after which they must be deleted or re-fetched.
  - **Incompatibility with Phase 5**: Phase 5 requires storing immutable itinerary version snapshots in PostgreSQL (`itinerary_versions` table). Purging place names or coordinates after 30 days would corrupt historical user itineraries.

---

### Candidate 4 (Disqualified): Foursquare Places API

- **Status**: **VERIFIED** (Inspected 2026-11-28)
- **Official Documentation URL**: [https://location.foursquare.com/developer/reference/places-api-overview](https://location.foursquare.com/developer/reference/places-api-overview)
- **Developer Guidelines URL**: Developer Usage & Caching Policy
- **Disqualification Reason**:
  - **No Server-Side Caching on Standard Tiers**: Developer guidelines strictly forbid server-side relational database caching of attribute data (names, addresses, lat/lng, categories) for Sandbox and Pay-as-you-go tiers. Only place identifiers (`fsq_place_id`) may be cached.
  - **Incompatibility with Phase 5**: Prevents storing complete activity and POI descriptions in saved itineraries.

---

## 3. Category 2: Routing & Geocoding (Re-verification)

### 3.1 Routing Provider: OpenRouteService Directions API v2

- **Status**: **VERIFIED** (Inspected 2026-11-28)
- **Official API Documentation URL**: [https://openrouteservice.org/dev/#/api-docs/v2/directions/{profile}/get](https://openrouteservice.org/dev/#/api-docs/v2/directions/{profile}/get)
- **Terms of Service URL**: [https://openrouteservice.org/terms-of-service/](https://openrouteservice.org/terms-of-service/)
- **Integration Baseline**: Implemented in Phase 4 via `backend/app/providers/openrouteservice/client.py` and `backend/app/agent/tools/route.py`.
- **Endpoint Structure**:
  - `POST https://api.openrouteservice.org/v2/directions/{profile}` (or `GET` with coordinate query)
  - Supported profiles: `foot-walking` (`walking`), `cycling-regular` (`cycling`), `driving-car` (`driving`).
- **Authentication**: `OPENROUTESERVICE_API_KEY` passed via `Authorization` header.
- **Free-Tier Limits**:
  - **2,000 requests/day**.
  - **40 requests/minute**.
- **Licence & Storage Rules**:
  - OpenStreetMap data under ODbL; Heidelberg Institute for Geoinformation Technology (HeiGIT) service terms.
  - Storing route feasibility summaries (`distance_km`, `duration_minutes`, `mode`, coordinates) in PostgreSQL `itinerary_versions` and `trips` is compliant under ODbL, provided OpenRouteService and OpenStreetMap attribution is preserved.
- **Attribution Notice**:
  `"Directions powered by OpenRouteService | Data © OpenStreetMap contributors"`

### 3.2 Geocoding Provider: Open-Meteo Geocoding API

- **Status**: **VERIFIED** (Inspected 2026-11-28)
- **Official Documentation URL**: [https://open-meteo.com/en/docs/geocoding-api](https://open-meteo.com/en/docs/geocoding-api)
- **Terms & Licence URLs**: [https://open-meteo.com/en/terms](https://open-meteo.com/en/terms) and [https://open-meteo.com/en/licence](https://open-meteo.com/en/licence)
- **Integration Baseline**: Implemented in Phase 2 via `backend/app/providers/open_meteo/client.py` and used in Phase 3/4 agent tools.
- **Endpoint Structure**:
  - `GET https://geocoding-api.open-meteo.com/v1/search?name={query}&count=5&language=en&format=json`
- **Authentication**: No API key required for non-commercial open-source/educational use.
- **Free-Tier Limits**: Up to **10,000 calls/day**.
- **Licence & Storage Rules**:
  - Licensed under Creative Commons Attribution 4.0 International (CC BY 4.0) and ODbL.
  - Permanent storage of geocoded metadata (`name`, `country`, `latitude`, `longitude`, `timezone`) in PostgreSQL `trips` table is explicitly permitted.
- **Attribution Notice**:
  `"Geocoding data by Open-Meteo (open-meteo.com) | © OpenStreetMap contributors"`

---

## 4. Category 3: Weather (Re-verification for Stored Snapshots)

### Open-Meteo Weather Forecast API

- **Status**: **VERIFIED** (Inspected 2026-11-28)
- **Official Documentation URL**: [https://open-meteo.com/en/docs](https://open-meteo.com/en/docs)
- **Terms & Licence URLs**: [https://open-meteo.com/en/terms](https://open-meteo.com/en/terms) and [https://open-meteo.com/en/licence](https://open-meteo.com/en/licence)
- **Integration Baseline**: Implemented in Phase 2/3/4 via `backend/app/providers/open_meteo/client.py`.
- **Endpoint Structure**:
  - `GET https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum,weather_code&timezone=auto`
- **Authentication**: No API key required for non-commercial use (`OPEN_METEO_API_KEY` optional/unset).
- **Free-Tier Limits**: Up to **10,000 calls/day**.
- **Licence & Storage Rules**:
  - Licensed under CC BY 4.0. Weather model outputs originate from national meteorological agencies (DWD, NOAA, ECMWF, Météo-France) redistributed under open data mandates.
  - **Stored Snapshots in PostgreSQL**: Persisting immutable weather summary snapshots (temperature metrics, precipitation sums, WMO weather interpretation codes) in `itinerary_versions` and `trips` at the moment of plan creation is fully compliant under CC BY 4.0.
- **Attribution Notice**:
  `"Weather data by Open-Meteo (open-meteo.com) under CC BY 4.0"`

---

## 5. Category 4: Flights & Hotels (Optional Category — DEFERRED)

### 5.1 Provider Access & Feasibility Audit

We investigated flight and hotel data providers to assess whether developer access is available without commercial contracts, what data types are returned, and whether storage and non-booking display are permitted.

| Provider | Access Model | Data Returned | Storage / Caching Allowed? | Compatibility with "Indicative, Not Bookable Here" |
| :--- | :--- | :--- | :--- | :--- |
| **Amadeus for Developers** | **Decommissioned** (July 17, 2026) | GDS flight offers, hotel room search | Caching permitted only with short TTL; mandatory re-pricing | Requires enterprise contract and corporate onboarding |
| **Skyscanner Travel API** | **Vetted Partners Only** (No self-service) | Real-time flight search & live fares | Database warehousing prohibited; short memory cache only | Requires commercial affiliate agreement and booking conversion metrics |
| **Expedia Partner Solutions** | **Commercial Contract Only** | Hotel rates & room availability | Relational database caching strictly prohibited | Mandates commercial booking flow and booking commission model |
| **Booking.com Demand API** | **Affiliate / Partner Only** | Hotel inventory and pricing | Storing rates prohibited; real-time check required | Mandates booking conversion and affiliate handoff |

#### Key Findings:
1. **Decommissioning of Amadeus Self-Service**: Amadeus officially decommissioned its public self-service developer portal on **July 17, 2026**. All self-service API keys were disabled. Accessing Amadeus APIs now requires enterprise agreements, travel consultancy review, and formal corporate onboarding.
2. **Absence of Open Self-Service Flight/Hotel APIs**: No primary GDS, airline aggregator, or hotel bedbank offers open self-service registration without commercial agreements, business vetting, or affiliate booking commitments.
3. **Volatility & Caching Prohibitions**: Flight and hotel fares are volatile live shopping inventory. Airline and hotel distribution terms strictly prohibit relational database warehousing of room rates or fare offers, requiring mandatory live re-pricing immediately prior to booking.
4. **Product Boundary Conflict**: AI Travel Concierge is strictly a planning assistant and **NOT a booking engine**. Commercial flight/hotel APIs mandate conversion-oriented booking funnels (deep-linking to checkouts or executing bookings), which conflicts with our architectural scope and boundary.

### 5.2 Recommendation: Defer Flights & Hotels in Phase 5
Because flights and hotels are strictly **OPTIONAL** in Phase 5 and must never block the project, the flight and hotel category is formally marked as **DEFERRED**.

### 5.3 README Limitation Statement

The following limitation statement must be incorporated into documentation to clearly establish boundaries:

> **Project Limitation: Flight & Hotel Search (Deferred)**  
> AI Travel Concierge is an itinerary planning and travel research assistant, **not a booking engine**. It never claims to execute bookings, reservations, ticketing, purchases, or cancellations. Due to global distribution system (GDS) industry constraints—specifically the decommissioning of public self-service developer portals, mandatory enterprise commercial agreements, rapid fare volatility, and strict licensing terms that prohibit relational database warehousing of rates—live flight and hotel search integrations are formally **DEFERRED** in Phase 5.  
> The application concentrates on core destination discovery: address geocoding, multi-day weather forecasting, transit feasibility routing, and point-of-interest research. Any mock flight or hotel estimates displayed in experimental components carry the source name, `fetched_at` timestamp, and the mandatory label `"indicative, not bookable here"`.

---

## 6. Comprehensive Provider Decision Table

The table below presents the verified provider decision matrix across all five travel concierge domains:

| Domain / Category | Selected Provider | Decision Status | Environment Variable Names | Quota & Rate Limits | Required Attribution Text | PostgreSQL Storage / Caching Rule | Fallback Behaviour when Key is Missing / Down |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Places / Attractions** | **Geoapify Places API** (Alt: OpenTripMap) | **Recommended** (Pending Approval) | `GEOAPIFY_API_KEY` (or `OPENTRIPMAP_API_KEY`) | 3,000 credits/day; 5 req/sec burst (Free tier) | `"Powered by Geoapify \| © OpenStreetMap contributors"` | **Permitted**: Permanent storage in `itinerary_versions` and POI cache tables is explicitly allowed. | Degrade to offline deterministic fixtures (`backend/tests/fixtures/places/`); emit `places_unavailable: true` warning; provenance `ESTIMATE`. |
| **Routing / Transit** | **OpenRouteService Directions API v2** | **Confirmed** (Phase 4 Baseline) | `OPENROUTESERVICE_API_KEY` | 2,000 req/day; 40 req/min (Free tier) | `"Directions powered by OpenRouteService \| Data © OpenStreetMap contributors"` | **Permitted**: Distance, duration, and transit mode may be stored permanently in saved itineraries under ODbL. | Degrade to Haversine straight-line distance and pacing estimates; provenance `ESTIMATE`; offline fixtures in tests. |
| **Geocoding** | **Open-Meteo Geocoding API** | **Confirmed** (Phase 2 Baseline) | `OPEN_METEO_API_KEY` (Optional; unset for free tier) | 10,000 req/day (Non-commercial) | `"Geocoding by Open-Meteo (open-meteo.com) \| © OpenStreetMap contributors"` | **Permitted**: Normalized destination coordinates, country, and timezone may be stored permanently in `trips` table under CC BY 4.0. | Degrade to offline geocode fixtures (`backend/tests/fixtures/open_meteo/geocoding_*.json`); never crash. |
| **Weather** | **Open-Meteo Weather Forecast API** | **Confirmed** (Phase 2 Baseline) | `OPEN_METEO_API_KEY` (Optional; unset for free tier) | 10,000 req/day (Non-commercial) | `"Weather data by Open-Meteo (open-meteo.com) under CC BY 4.0"` | **Permitted**: Daily forecast snapshots (min/max temp, precipitation, weather code) may be stored permanently in `itinerary_versions` under CC BY 4.0. | Degrade to offline weather fixtures (`backend/tests/fixtures/open_meteo/forecast_*.json`); emit horizon note if >16 days out. |
| **Flights / Hotels** | **None** | **DEFERRED** | None (or placeholder `AMADEUS_API_KEY`) | N/A | `"indicative, not bookable here"` (applied to any mock data) | **Prohibited by commercial terms**: Real GDS terms forbid database warehousing. Category deferred. | Feature omitted from active orchestration graph. Static UI placeholder informs user of non-booking boundary. |

---

## 7. Actionable "To Verify Yourself" Checklist

Before approving this provider selection and proceeding to adapter implementation (`feature/phase5-provider-adapters`), the human developer should verify the following items:

1. **Geoapify Developer Account & Free API Key**:
   - Visit [https://myprojects.geoapify.com/](https://myprojects.geoapify.com/) and register for a free developer account.
   - Confirm that the free tier grants 3,000 daily credits without requiring credit card entry.
   - Note the project API key for local configuration in `.env` as `GEOAPIFY_API_KEY=your_key_here`.
2. **OpenTripMap Fallback Option**:
   - If Geoapify is not preferred, register at [https://opentripmap.io/product](https://opentripmap.io/product) to obtain an API key for `OPENTRIPMAP_API_KEY`.
   - Verify that ODbL attribution fits the frontend footer requirements.
3. **OpenRouteService Key Verification**:
   - Confirm that your existing `OPENROUTESERVICE_API_KEY` is active in `backend/.env` and that quota usage at [https://openrouteservice.org/dev/#/home](https://openrouteservice.org/dev/#/home) is within the 2,000 req/day allowance.
4. **Open-Meteo Unauthenticated Operation**:
   - Confirm that `backend/.env` operates without `OPEN_METEO_API_KEY`, relying on Open-Meteo's generous 10,000 calls/day non-commercial allowance.
5. **PostgreSQL Relational Schema Alignment**:
   - Review planned Phase 5 migration (`0002_user_trip_persistence.py`) to confirm that `itinerary_versions` stores JSON payloads with `source` attribution metadata (`provider`, `url`, `attribution`, `fetched_at`, `data_origin`) complying with Geoapify and OpenStreetMap attribution rules.
6. **Graceful Degradation Without Keys**:
   - Confirm that clearing `GEOAPIFY_API_KEY` and `OPENROUTESERVICE_API_KEY` in `backend/.env` allows the test suite (`pytest`) to pass 100% using local deterministic mock fixtures.
