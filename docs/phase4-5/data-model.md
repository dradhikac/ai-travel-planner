# PostgreSQL Data Model & Schema Architecture

This document defines the durable relational schema, indexing strategy, immutability invariants, privacy constraints, and data retention policies for **AI Travel Concierge** (Phase 5).

---

## 1. Schema Consolidation Decision (Option 1)

During Task 22 continuity inspection, it was verified that no pre-existing `trips` or `itineraries` SQLAlchemy models or migrations existed in the repository prior to Phase 5 (`0001_baseline.py` and `0002_users_table.py` only).

**Architectural Decision**:
- Keep **`itineraries`** as the single authoritative itinerary-versions table (no duplicate `itinerary_versions` table created).
- Establish **`user_preferences`**, **`trips`**, **`itineraries`**, **`trip_messages`**, and **`tool_run_metadata`** together in Alembic revision `0003_trip_schema_expansion.py` (building cleanly on top of `0002_users_table.py`).
- All JSON columns use PostgreSQL `JSONB` (with transparent SQLite `JSON` fallback for offline unit/migration tests).
- All timestamp columns are `TIMESTAMP WITH TIME ZONE` (`timestamptz`) normalized to UTC.

```mermaid
erDiagram
    users ||--o| user_preferences : "1:1 (CASCADE)"
    users ||--o{ trips : "1:N (CASCADE)"
    users ||--o{ tool_run_metadata : "1:N (CASCADE)"
    trips ||--o{ itineraries : "1:N immutable snapshots (CASCADE)"
    trips ||--o{ trip_messages : "1:N chat history (CASCADE)"
    trips ||--o{ tool_run_metadata : "1:N telemetry (SET NULL)"
```

---

## 2. Table Definitions

### 2.1 `users` (Established in `0002_users_table`)
Minimal identity linkage only. **Never stores passwords, tokens, emails, or phone numbers.**

| Column | Type | Nullable | Default / Constraint | Description |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `UUID` | No | `uuid.uuid4` (PK) | Internal user UUID. |
| `auth_subject` | `VARCHAR(255)` | No | Unique index `ix_users_auth_subject` | Opaque subject identifier from external IdP (or `"dev-local-user"` in dev mode). |
| `display_name` | `VARCHAR(255)` | Yes | `NULL` | Optional friendly display label. |
| `created_at` | `TIMESTAMPTZ` | No | `now()` | Account creation UTC timestamp. |
| `last_seen_at` | `TIMESTAMPTZ` | No | `now()` | Most recent activity UTC timestamp. |

---

### 2.2 `user_preferences`
Stores only planning defaults actively used by itinerary generation and display.

| Column | Type | Nullable | Default / Constraint | Description |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `UUID` | No | `uuid.uuid4` (PK) | Primary key. |
| `user_id` | `UUID` | No | FK `users.id` (`CASCADE`), Unique `uq_user_preferences_user_id` | Owner user ID (one preference row per user). |
| `default_currency` | `VARCHAR(3)` | Yes | CHECK in `ALLOWED_CURRENCIES` or `NULL` | Default ISO 4217 currency (`USD`, `EUR`, `GBP`, `CAD`, `AUD`, `JPY`, `INR`, `CHF`, `NZD`, `SGD`). |
| `default_pace` | `VARCHAR(16)` | No | `'balanced'`; CHECK in `('relaxed', 'balanced', 'packed')` | Default itinerary pacing. |
| `interests` | `JSONB` | No | `'[]'` | Default interest tags JSON array. |
| `units` | `VARCHAR(16)` | No | `'metric'`; CHECK in `('metric', 'imperial')` | Measurement units preference. |
| `updated_at` | `TIMESTAMPTZ` | No | `now()` | Last preference update UTC timestamp. |

---

### 2.3 `trips`
User-owned travel planning workspace records with soft-delete support.

| Column | Type | Nullable | Default / Constraint | Description |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `UUID` | No | `uuid.uuid4` (PK) | Trip UUID. |
| `user_id` | `UUID` | No | FK `users.id` (`CASCADE`) | Owner user ID. |
| `title` | `VARCHAR(120)` | Yes | CHECK `length <= 120` | Optional user-facing trip title. |
| `origin` | `VARCHAR(100)` | No | CHECK `1 <= length <= 100` | Departure city or region. |
| `destination` | `VARCHAR(100)` | No | CHECK `1 <= length <= 100` | Destination city or region. |
| `start_date` | `DATE` | No | — | Trip start date. |
| `end_date` | `DATE` | No | CHECK `end_date >= start_date` | Trip end date. |
| `party_size` | `INTEGER` | No | `1`; CHECK `1 <= party_size <= 20` | Traveler count. |
| `budget_amount` | `NUMERIC(12,2)` | Yes | CHECK `NULL` or `> 0` | Optional total indicative budget amount. |
| `currency` | `VARCHAR(3)` | Yes | CHECK in `ALLOWED_CURRENCIES` or `NULL` | ISO 4217 currency code. |
| `pace` | `VARCHAR(16)` | No | `'balanced'`; CHECK in `('relaxed', 'balanced', 'packed')` | Requested itinerary pace. |
| `interests` | `JSONB` | No | `'[]'` | Normalized travel interest tags. |
| `request_payload` | `JSONB` | No | `'{}'` | Normalized `TripRequest` intake JSON snapshot. |
| `status` | `VARCHAR(16)` | No | `'active'`; CHECK in `('active', 'archived')` | Lifecycle status (`active` or `archived`). |
| `deleted_at` | `TIMESTAMPTZ` | Yes | `NULL` | Soft-delete UTC timestamp (`NULL` = active). |
| `created_at` | `TIMESTAMPTZ` | No | `now()` | Creation UTC timestamp. |
| `updated_at` | `TIMESTAMPTZ` | No | `now()` | Last update UTC timestamp. |

**Indexes**:
- `ix_trips_user_created_active`: `(user_id, created_at DESC) WHERE deleted_at IS NULL` (partial index optimizing active user trip listings).

---

### 2.4 `itineraries` (Immutable Itinerary Versions)
Stores append-only versioned itinerary snapshots for each trip. **Versions are immutable**: updates create a new row with incremented `version` and `parent_version` pointing to the prior snapshot; no repository UPDATE path is permitted.

| Column | Type | Nullable | Default / Constraint | Description |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `UUID` | No | `uuid.uuid4` (PK) | Snapshot row UUID. |
| `trip_id` | `UUID` | No | FK `trips.id` (`CASCADE`) | Parent trip UUID. |
| `version` | `INTEGER` | No | CHECK `version >= 1`; Unique `(trip_id, version)` | Monotonic version number per trip. |
| `parent_version` | `INTEGER` | Yes | CHECK `NULL` or `>= 1` | Immediate predecessor version number (`NULL` for v1). |
| `created_by` | `VARCHAR(16)` | No | `'generator'`; CHECK in `('generator', 'agent', 'user_edit')` | Originator of this version snapshot. |
| `change_summary` | `VARCHAR(300)` | Yes | CHECK `length <= 300` | Concise summary of changes in this snapshot. |
| `schema_version` | `INTEGER` | No | `2`; CHECK in `(1, 2)` | Itinerary payload contract version (`1` legacy, `2` Schema v2). |
| `payload` | `JSONB` | No | — | Full serialized `Itinerary` / `ItineraryV2` JSON document. |
| `weather_snapshot` | `JSONB` | Yes | `NULL` | Optional `WeatherSummary` snapshot fetched at generation time. |
| `sources` | `JSONB` | No | `'[]'` | Provider attribution metadata (`SourceInfo` array). |
| `warnings` | `JSONB` | No | `'[]'` | Planning and degradation warnings array. |
| `created_at` | `TIMESTAMPTZ` | No | `now()` | Snapshot creation UTC timestamp. |

**Constraints & Indexes**:
- `uq_itineraries_trip_version`: `UNIQUE (trip_id, version)`.
- `ix_itineraries_trip_version_desc`: `(trip_id, version DESC)` for fast latest-version lookup.

---

### 2.5 `trip_messages`
Conversational turns associated with a trip planning session.

| Column | Type | Nullable | Default / Constraint | Description |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `UUID` | No | `uuid.uuid4` (PK) | Message UUID. |
| `trip_id` | `UUID` | No | FK `trips.id` (`CASCADE`) | Parent trip UUID. |
| `role` | `VARCHAR(16)` | No | CHECK in `('user', 'assistant')` | Speaker role. |
| `content` | `TEXT` | No | CHECK `1 <= length(content) <= 8000` | Message body bounded to 8000 chars. |
| `request_id` | `VARCHAR(64)` | Yes | CHECK `length <= 64` | Correlation request ID linking turn to telemetry. |
| `created_at` | `TIMESTAMPTZ` | No | `now()` | Message UTC timestamp. |

**Indexes**:
- `ix_trip_messages_trip_created`: `(trip_id, created_at)` for chronological conversation reconstruction.

---

### 2.6 `tool_run_metadata`
Sanitized audit telemetry for external provider/tool invocations.

| Column | Type | Nullable | Default / Constraint | Description |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `UUID` | No | `uuid.uuid4` (PK) | Telemetry record UUID. |
| `trip_id` | `UUID` | Yes | FK `trips.id` (`SET NULL`) | Optional trip UUID (retained as `NULL` if trip is deleted). |
| `user_id` | `UUID` | No | FK `users.id` (`CASCADE`) | Requesting user UUID. |
| `request_id` | `VARCHAR(64)` | No | CHECK `1 <= length <= 64` | Request correlation identifier. |
| `tool_name` | `VARCHAR(100)` | No | CHECK `1 <= length <= 100` | Tool identifier (e.g., `geocode_destination`, `get_weather`). |
| `status` | `VARCHAR(24)` | No | CHECK in `('ok', 'empty', 'error', 'timeout', 'rate_limited', 'skipped')` | Normalized execution outcome. |
| `error_code` | `VARCHAR(64)` | Yes | CHECK `length <= 64` | Safe normalized error code if failed. |
| `latency_ms` | `INTEGER` | Yes | CHECK `NULL` or `>= 0` | Execution duration in milliseconds. |
| `attempts` | `INTEGER` | No | `1`; CHECK `attempts >= 1` | Total attempt count including retries. |
| `source` | `VARCHAR(120)` | Yes | CHECK `length <= 120` | Provider name only (e.g., `"Open-Meteo"`). |
| `data_origin` | `VARCHAR(16)` | No | `'none'`; CHECK in `('live', 'mock', 'fallback', 'none')` | Origin classification of returned facts. |
| `fetched_at` | `TIMESTAMPTZ` | Yes | `NULL` | UTC timestamp when provider fact was fetched. |
| `created_at` | `TIMESTAMPTZ` | No | `now()` | Audit row creation UTC timestamp. |

**Indexes**:
- `ix_tool_run_metadata_request_id`: `(request_id)`
- `ix_tool_run_metadata_trip_id`: `(trip_id)`

---

## 3. Data Retention & Privacy Policy

1. **`trip_messages` Minimal Free-Text Retention**:
   - Message rows store raw user free text (`role = 'user'`) and planner summaries (`role = 'assistant'`). Keep stored history minimal, bounded (`<= 8000` characters per turn), and purged automatically via `ON DELETE CASCADE` when parent trips or users are removed.
2. **`tool_run_metadata` Strict Secret Isolation**:
   - **Never store** raw tool arguments, HTTP response payloads, full provider URLs with query parameters, API keys, authorization tokens, or stack traces. Only sanitized timing, status, error code, and provider source names are persisted.
3. **`users` Non-PII Boundary**:
   - Never persist passwords, tokens, email addresses, or phone numbers.
4. **Non-Booking Boundary**:
   - No table models reservations, tickets, confirmations, or financial payment transactions. Indicative budget fields are purely planning estimates.

---

## 4. Transaction Boundaries, Repositories & Optimistic Concurrency

### 4.1 Service-Owned Transaction Boundaries (Unit of Work)
- **Commits Live in Services, Never Repositories**: Repository functions in `backend/app/repositories/trips.py` (`create_trip`, `get_trip`, `list_trips`, `update_trip_metadata`, `soft_delete_trip`) execute `session.add(...)` and `session.flush()` only—they **never** call `session.commit()` or `session.rollback()`.
- **Atomic Persistence (`transaction_scope`)**: Service operations in `backend/app/services/trips.py` wrap multi-table operations inside `with transaction_scope(session):` (defined in `backend/app/db/session.py`). Creating a trip persists the `trips` row, initial `itineraries` snapshot (`version=1`), and any initial `trip_messages` / `tool_run_metadata` rows in **one database transaction**; any mid-flight exception automatically rolls back every table.

### 4.2 User-Scoped Queries & Non-Leaking 404 Policy
- Every public repository function on `trips` requires `user_id: UUID` explicitly (`@user_scoped`) and filters SQL queries through `scoped(stmt, user_id)` plus `deleted_at IS NULL`.
- Cross-user lookups, updates, and deletes return `None` / `False`, which the service maps to HTTP **`404 trip_not_found`** rather than `403`, preventing existence leakage of another user's UUIDs.

### 4.3 Optimistic Concurrency via `updated_at`
- **Choice**: Trips use `trips.updated_at` (monotonic UTC timestamp serialized in both JSON `updated_at` and HTTP `ETag: "<iso8601>"`) rather than adding a separate mutable trip row counter column (`itineraries.version` remains dedicated exclusively to immutable itinerary snapshots).
- When `PATCH /api/trips/{id}` includes an `If-Match` header or body field `expected_updated_at`, `update_trip_metadata` compares UTC timestamps against `trips.updated_at`. If stale, the update aborts and returns HTTP **`409 trip_conflict`**. Each committed update advances `updated_at`.

---

## 5. Migration Verification Commands

### PowerShell (Windows 11)
```powershell
Set-Location backend
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic current
.\.venv\Scripts\python.exe -m pytest -m integration -v
Set-Location ..
```

### Bash (Linux / macOS / Git Bash)
```bash
cd backend
./.venv/bin/python -m alembic upgrade head
./.venv/bin/python -m alembic current
./.venv/bin/python -m pytest -m integration -v
cd ..
```
