# Identity and Query-Scoping Seam Architecture

This document specifies the user identity architecture, privacy boundaries, query-scoping conventions, and developer authentication seam for the AI Travel Concierge.

---

## 1. Architectural Overview & Design Goals

The AI Travel Concierge follows a modular monolith architecture. User identity and query scoping must be enforced cleanly without coupling the application to a specific identity provider (e.g., Auth0, Clerk, Firebase, NextAuth) before production deployment.

```text
[ Incoming HTTP Request ]
           │
           │ (Authorization Header or Dev Context)
           ▼
[ FastAPI Dependency: get_current_user (app/api/deps.py) ]
           │
           │ Resolves / Provisions Principal
           ▼
   [ CurrentUser (UUID id, str auth_subject) ]
           │
           │ Injected into Routes & Services
           ▼
[ User-Scoped Repositories (app/repositories/) ]
           │
           │ scoped(query, user_id)
           ▼
[ PostgreSQL Database (users, trips, itineraries) ]
```

### Key Principles
1. **Single Point of Seam**: Adding a real authentication provider in the future requires modifying only one place: the `get_current_user` dependency in `backend/app/api/deps.py`.
2. **Strict Data Minimization**: We store only the identity provider's opaque subject claim (`auth_subject`) and auditing timestamps. No credentials, tokens, emails, or phone numbers are ever stored.
3. **Deterministic Query Scoping**: Every user-owned database record must be explicitly constrained by `user_id`. Introspection tests enforce this rule in CI.
4. **Fail-Closed Production Safety**: Development authentication mode (`dev`) is strictly prohibited in production environments. The application refuses to start if `APP_ENV=production` and `AUTH_MODE=dev`.

---

## 2. Table `users` Schema & Privacy Boundary

### 2.1 Table Definition
The `users` table is managed via Alembic migration (`0002_users_table.py`):

| Column | Type | Nullable | Default | Description |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `UUID` | No | `uuid.uuid4()` | Internal primary key identifier. |
| `auth_subject` | `VARCHAR(255)` | No | None | Unique opaque identifier from IdP (e.g., `"dev-local-user"`, `"auth0\|12345"`). Indexed and unique. |
| `display_name` | `VARCHAR(255)` | Yes | `None` | Optional friendly display name for UI presentation. |
| `created_at` | `TIMESTAMPTZ` | No | `now()` | Record creation timestamp in UTC. |
| `last_seen_at` | `TIMESTAMPTZ` | No | `now()` | Timestamp of most recent user interaction in UTC. |

### 2.2 Strict Privacy & No-Credentials Policy
> [!IMPORTANT]
> The `users` table strictly prohibits storing:
> - Passwords, password hashes, or salt values.
> - Session tokens, JWT tokens, access tokens, or refresh tokens.
> - Email addresses, phone numbers, or physical mailing addresses.
> - Social security numbers, national identity numbers, or financial account details.

Identity verification, credential rotation, multi-factor authentication (MFA), and password hashing are the exclusive responsibility of external identity providers (OIDC / OAuth 2.0). Our database acts only as an authorization mapping layer from `auth_subject` to internal `user_id`.

---

## 3. The `get_current_user` Dependency & Pluggable Auth Seam

The `get_current_user` dependency in `backend/app/api/deps.py` returns an immutable `CurrentUser` Pydantic model:

```python
class CurrentUser(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    id: UUID
    auth_subject: str
```

### 3.1 Operating Modes (`AUTH_MODE`)
The application supports two configuration modes via `Settings.AUTH_MODE`:

1. **`AUTH_MODE="dev"` (Default for Local Development)**:
   - Returns a single deterministic local user (`DEV_USER_ID = 00000000-0000-0000-0000-000000000001`, `auth_subject = "dev-local-user"`).
   - If an active database session is present, it looks up the user by `auth_subject`. If absent, it inserts the record into PostgreSQL and returns it. If present, it updates `last_seen_at`.
   - If no database is configured (offline unit test / prototype mode), it yields the static `CurrentUser` without database dependency.
2. **`AUTH_MODE="disabled-for-tests"`**:
   - Raises `HTTPException(401 Unauthorized)` if invoked directly without an override.
   - Designed for test suites that explicitly inject specific test personas via `app.dependency_overrides[get_current_user]`.

### 3.2 Plugging In Real Authentication (Production Flow)
When real authentication (e.g., Clerk, Auth0, Firebase, or Supabase Auth) is implemented:

1. Update `Settings.AUTH_MODE` to accept `"oidc"` or `"jwt"`.
2. In `backend/app/api/deps.py`, update `get_current_user`:
   ```python
   # Future Production Seam Example:
   def get_current_user(
       authorization: Annotated[str | None, Header()] = None,
       session: Annotated[Session, Depends(get_session)] = None,
   ) -> CurrentUser:
       if not authorization or not authorization.startswith("Bearer "):
           raise HTTPException(status_code=401, detail="Missing or invalid Authorization header")
       token = authorization.split(" ", 1)[1]
       payload = verify_jwt_with_idp(token)  # Validates RS256 signature against IdP JWKS
       auth_subject = payload["sub"]
       user = get_or_create_user_by_subject(session, auth_subject=auth_subject)
       return CurrentUser(id=user.id, auth_subject=user.auth_subject)
   ```
3. **No changes to routes or repositories**: All downstream code receives `current_user: CurrentUser` and continues operating without modification.

---

## 4. Risk Statement: Development Mode (`dev`)

> [!WARNING]
> **DEVELOPMENT MODE PROVIDES ZERO SECURITY OR IDENTITY VERIFICATION.**
>
> 1. **No Authentication**: `AUTH_MODE="dev"` does not check passwords, validate cryptographic signatures, verify certificates, or inspect tokens. Every HTTP request is treated as originating from the local developer account.
> 2. **Single-Tenant Assumption**: In `dev` mode, all requests share the identical `user_id`. Multi-user isolation cannot be verified unless explicit dependency overrides are used in test harnesses.
> 3. **Production Guardrail**: To prevent catastrophic misconfiguration:
>    - `Settings.validate_production_auth_mode` raises a `ValueError` during configuration loading if `APP_ENV="production"` and `AUTH_MODE="dev"`.
>    - `create_app` in `backend/app/main.py` raises a `RuntimeError` during application boot if `APP_ENV="production"` and `AUTH_MODE="dev"`.
>    - The backend process will immediately crash rather than expose unauthenticated endpoints in production.

---

## 5. Query Scoping Helpers & Repository Conventions

### 5.1 Repository Pattern & Explicit Parameters
Every repository function accessing user-owned tables (e.g., trips, itineraries, preferences) MUST:
1. Accept `user_id: UUID` as an explicit parameter.
2. Filter all `SELECT`, `UPDATE`, and `DELETE` queries with `WHERE user_id = :user_id`.

```python
# Compliant repository function:
@user_scoped
def get_user_trip(session: Session, trip_id: UUID, user_id: UUID) -> Trip | None:
    stmt = select(Trip).where(Trip.id == trip_id)
    return session.scalar(scoped(stmt, user_id))
```

### 5.2 The `scoped(query, user_id)` Helper
Located in `backend/app/repositories/scoping.py`:
- Inspects the SQLAlchemy `Select` statement for the target entity or table containing a `user_id` attribute.
- Appends `WHERE entity.user_id = :user_id` to the statement.
- Raises `ValueError` if `user_id` is null or if the target entity lacks a `user_id` column and none was explicitly provided via `user_id_column`.

### 5.3 Introspection Lint-Style Test Guardrail
To prevent developer oversight, `backend/tests/test_user_scoping.py` implements an automated AST/introspection lint test:
- Scans all modules under `app.repositories`.
- Inspects every function marked with `@user_scoped`.
- Verifies that `"user_id"` exists in `inspect.signature(func).parameters`.
- Fails the test suite in CI if any developer introduces a user-owned query without an explicit `user_id` parameter.
