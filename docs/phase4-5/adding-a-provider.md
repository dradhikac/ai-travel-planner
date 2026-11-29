# Developer Guide: Adding an External Provider Adapter

- **Document Version**: 1.0.0
- **Document Date**: 2026-11-28
- **Role**: Developer Guide (`DEVELOPER / IMPLEMENTATION`)
- **Applies to**: Phase 5 Travel Domain Integrations and future tool adapters.
- **Strict Boundary**: AI Travel Concierge is a travel discovery and planning assistant, **NOT a booking engine**. Never claim or imply that a booking, reservation, purchase, payment, cancellation, or ticketing transaction occurred. All outputs, documentation, and user interfaces must respect this non-negotiable boundary. Any flight or hotel data ever displayed must carry provider, `fetched_at`, and the explicit notice `"indicative, not bookable here"`.

---

## 1. Architectural Architecture & Interface Overview

All external data sources in AI Travel Concierge are encapsulated behind a standardized adapter seam defined in `backend/app/providers/base.py`. This ensures:
1. **Typed Inputs and Outputs**: Each adapter defines explicit request schemas and returns a strongly-typed `AdapterResult[DataT]` envelope.
2. **Unified Error Classification**: Network failures, timeouts, rate limits, and authentication errors map deterministically to the shared `ProviderError` taxonomy (`backend/app/providers/errors.py`).
3. **Audit & Provenance Metadata**: Every result carries `source` attribution (`SourceInfo`), timezone-aware UTC `fetched_at`, `data_origin` (`live` vs `mock`), execution `attempts`, and round-trip `latency_ms`.
4. **Credential Isolation**: Secrets are never hardcoded, written into tracked files, or exposed in query parameters, log messages, or user-facing error envelopes.
5. **Contract Enforcement**: Every adapter must satisfy the 10 standard assertions defined in the shared contract test harness (`backend/tests/contracts/adapter_contract.py`).

```text
                  ┌──────────────────────────────────────────────┐
                  │            Agent Workflow / Tool             │
                  └──────────────────────┬───────────────────────┘
                                         │ get_adapter(capability)
                                         ▼
                  ┌──────────────────────────────────────────────┐
                  │          ProviderAdapter Registry            │
                  │       (backend/app/providers/registry.py)     │
                  └──────────────┬───────────────────────────────┘
                                 │ returns ProviderAdapter[ReqT, DataT]
                                 ▼
                  ┌──────────────────────────────────────────────┐
                  │       ProviderAdapter (Protocol / ABC)       │
                  │   - name: str                                │
                  │   - capability: str                          │
                  │   - source: SourceInfo                       │
                  │   - timeout: float                           │
                  │   - is_available() -> bool                   │
                  │   - call(request) -> AdapterResult[DataT]    │
                  └──────────────────────┬───────────────────────┘
                                         │ call(request)
                     ┌───────────────────┴───────────────────┐
                     ▼                                       ▼
       ┌───────────────────────────┐           ┌───────────────────────────┐
       │   Live Client Execution   │           │    Mock Fixture Mode      │
       │   - Bounded retry/backoff │           │    - Offline test doubles │
       │   - httpx.AsyncClient     │           │    - No socket connection │
       │   - Error sanitization    │           │    - data_origin = "mock" │
       └───────────────────────────┘           └───────────────────────────┘
```

---

## 2. Standard Adapter Result Envelope

Every adapter's `async def call(request)` returns an `AdapterResult[DataT]`:

```python
class AdapterResult(BaseModel, Generic[DataT]):
    data: DataT | None          # Normalized domain model, or None if outcome == "empty"
    outcome: Literal["ok", "empty"] # "ok" on data found, "empty" on zero matches
    source: SourceInfo          # Provider name, official URL, attribution, fetched_at, data_origin
    fetched_at: datetime        # Timezone-aware UTC timestamp of response receipt
    data_origin: Literal["live", "mock"] # "live" from external API or "mock" from fixture
    attempts: int               # Total attempts executed (1 + retries)
    latency_ms: float           # Measured wall-clock latency in milliseconds
```

---

## 3. Step-by-Step Provider Addition Checklist

Follow this 7-step checklist whenever introducing a new provider (e.g., Geoapify Places, OpenTripMap):

### Step 1: Legal Terms & Database Storage Verification
Before writing code, verify that the provider's terms legally permit:
- **Relational Persistence**: PostgreSQL stores immutable itinerary snapshots in `itinerary_versions`. The provider must permit server-side caching/storage with no short TTL restrictions (disqualifying Google Places or Foursquare).
- **Attribution Compliance**: Note required attribution text and link syntax.
- **Reference Document**: Record findings in `docs/phase4-5/provider-selection.md`.

### Step 2: Settings & Configuration
Add typed environment variables in `backend/app/core/config.py`:
```python
# In Settings class:
MYPROVIDER_API_KEY: str | None = Field(
    default=None,
    description="API key for MyProvider.",
)
MYPROVIDER_BASE_URL: str = Field(
    default="https://api.myprovider.com/v1",
    description="Endpoint base URL.",
)
MYPROVIDER_TIMEOUT_SECONDS: float = Field(
    default=5.0,
    ge=0.5,
    le=30.0,
    description="Timeout in seconds for MyProvider.",
)
MYPROVIDER_MAX_RETRIES: int = Field(
    default=1,
    ge=0,
    le=5,
    description="Max retries for transient upstream failures.",
)
MYPROVIDER_PROVIDER_MODE: Literal["live", "mock"] = Field(
    default="live",
    description="Operation mode for MyProvider.",
)
```
Add variable names (with dummy placeholders) to `backend/.env.example`. **Never commit live keys.**

### Step 3: Offline Deterministic Fixtures
Create deterministic offline fixtures in `backend/tests/fixtures/<provider_name>/`:
- `success_sample.json`: Representative response with realistic metadata.
- `empty_sample.json`: Empty response (e.g. `{"results": []}`).

### Step 4: Implement `ProviderAdapter[RequestT, DataT]`
Implement the client adapter in `backend/app/providers/<provider_name>/client.py`:
```python
from app.providers.base import AdapterResult, ProviderAdapter
from app.providers.errors import ErrorCode, ProviderError
from app.schemas.provider import SourceInfo

class MyProviderPlacesAdapter(ProviderAdapter[MyPlaceRequest, list[PlaceResult]]):
    name: str = "myprovider_places"
    capability: str = "places"

    def __init__(self, settings: Settings | None = None, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings or get_settings()
        self.transport = transport

    @property
    def timeout(self) -> float:
        return float(self.settings.MYPROVIDER_TIMEOUT_SECONDS)

    @property
    def source(self) -> SourceInfo:
        is_mock = self.settings.PROVIDER_MODE == "mock" or self.settings.MYPROVIDER_PROVIDER_MODE == "mock"
        return SourceInfo(
            provider="MyProvider",
            url=self.settings.MYPROVIDER_BASE_URL,
            attribution="Powered by MyProvider | © Contributors",
            fetched_at=datetime.now(UTC),
            data_origin="mock" if is_mock else "live",
        )

    def is_available(self) -> bool:
        """Return False when required API key is missing in live mode."""
        is_mock = self.settings.PROVIDER_MODE == "mock" or self.settings.MYPROVIDER_PROVIDER_MODE == "mock"
        if is_mock:
            return True
        key = self.settings.MYPROVIDER_API_KEY
        return bool(key and key.strip())

    async def call(self, request: MyPlaceRequest) -> AdapterResult[list[PlaceResult]]:
        # 1. Availability check
        if not self.is_available():
            raise ProviderError(
                message="MyProvider API key is missing.",
                code=ErrorCode.AUTHENTICATION_FAILED,
                provider="MyProvider",
                retryable=False,
                safe_message="Places service is unavailable due to missing credentials.",
            )

        # 2. Input validation before request
        if not request.query or len(request.query.strip()) < 2:
            raise ProviderError(
                message="Query must be at least 2 characters.",
                code=ErrorCode.INVALID_REQUEST,
                provider="MyProvider",
                retryable=False,
                safe_message="Search query is too short.",
            )

        # 3. Execution & normalization
        ...
```

### Step 5: Shared Contract Test Factory
Add an `AdapterTestFactory` entry in `backend/tests/contracts/adapter_contract.py`:
```python
MYPROVIDER_FACTORY = AdapterTestFactory(
    name="myprovider_places",
    capability="places",
    requires_api_key=True,
    valid_request=MyPlaceRequest(query="Museum", lat=48.85, lon=2.35),
    invalid_request=MyPlaceRequest(query="", lat=48.85, lon=2.35),
    sample_success_body=MYPROVIDER_SAMPLE_SUCCESS,
    sample_empty_body=MYPROVIDER_SAMPLE_EMPTY,
    expected_data_type=list,
    create_adapter=create_myprovider_adapter,
)

# Append to ALL_ADAPTER_FACTORIES:
ALL_ADAPTER_FACTORIES.append(MYPROVIDER_FACTORY)
```
Running `pytest tests/test_adapter_contracts.py` automatically executes all 10 contract tests against the new adapter!

### Step 6: Agent Tool Wrapper
Create or update `backend/app/agent/tools/<capability>.py`:
```python
from app.providers.registry import get_adapter

async def _async_search_places_impl(args: PlacesArgs, client: Any | None = None) -> ToolResult:
    adapter = client or get_adapter("places")
    ...
```

### Step 7: Registry Registration
Register the capability in `backend/app/providers/registry.py`:
```python
def is_adapter_available(capability: str, settings: Settings | None = None) -> bool:
    ...
    if cap == "places":
        if cfg.PROVIDER_MODE == "mock":
            return True
        return bool(cfg.MYPROVIDER_API_KEY and cfg.MYPROVIDER_API_KEY.strip())

def get_adapter(capability: str, settings: Settings | None = None, ...) -> ProviderAdapter:
    ...
    if cap == "places":
        adapter = MyProviderPlacesAdapter(settings=cfg, transport=transport)
        if not adapter.is_available():
            raise ProviderError(
                message="Places provider is unavailable: missing MYPROVIDER_API_KEY.",
                code=ErrorCode.AUTHENTICATION_FAILED,
                provider="MyProvider",
                retryable=False,
                safe_message="Places service is unavailable due to missing credentials.",
            )
        return adapter
```

---

## 4. Secret & Path Hygiene Rules

When implementing any provider adapter:
1. **Zero Credential Printing**: Never format secrets into log strings or exception messages.
2. **URL Parameter Stripping**: Query parameters containing secrets (e.g., `?apiKey=...` or `?token=...`) are automatically stripped by `sanitize_safe_message` in `ProviderError`.
3. **No Local Machine Paths**: Never write paths such as `C:\Users\...` or `/home/...` into tracked files or fixtures.
4. **Mock Default**: When running tests or offline environments, `PROVIDER_MODE="mock"` must bypass network requests entirely using local fixtures.
