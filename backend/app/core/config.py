"""Application configuration and typed settings."""

from functools import lru_cache
from typing import Final, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Phase 5 Agent Workflow Bounds Constants
# Default raised from 5 to 6 to accommodate multi-tool places and route planning.
# Worst-case sequential tool invocations per intent:
# - DESTINATION_DISCOVERY: 2 (destination geocoding + places search)
# - WEATHER_PLANNING: 2 (destination geocoding + weather forecast)
# - ROUTE_PLANNING: 4 (destination geocode + 2 endpoint geocodes + route context)
# - ITINERARY_PLANNING: 3 default (geocode + weather + places search),
#   up to 6 with route pair
MAX_TOOL_CALLS: Final[int] = 6
MAX_REPAIR_ATTEMPTS: Final[int] = 2
AGENT_RECURSION_LIMIT: Final[int] = 25


class Settings(BaseSettings):
    """Application settings backed by environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_ENV: Literal["development", "test", "production"] = "development"
    LOG_LEVEL: str = "INFO"
    CORS_ORIGINS: list[str] | str = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ]
    DATABASE_URL: str | None = None

    # Phase 5 User Identity and Scoping Seam
    AUTH_MODE: Literal["dev", "disabled-for-tests"] = Field(
        default="dev",
        description=(
            "Authentication mode: 'dev' for deterministic local developer identity "
            "(PROHIBITED in production), or 'disabled-for-tests' requiring test "
            "overrides."
        ),
    )

    # Open-Meteo Provider Settings
    PROVIDER_MODE: Literal["live", "mock"] = "live"
    OPEN_METEO_GEOCODING_URL: str = "https://geocoding-api.open-meteo.com/v1/search"
    OPEN_METEO_FORECAST_URL: str = "https://api.open-meteo.com/v1/forecast"
    OPEN_METEO_CONNECT_TIMEOUT_SECONDS: float = 3.0
    OPEN_METEO_READ_TIMEOUT_SECONDS: float = 5.0
    OPEN_METEO_MAX_RETRIES: int = 1

    # Phase 4 Retry and Backoff Settings
    PROVIDER_MAX_RETRIES: int = Field(
        default=2,
        ge=0,
        le=5,
        description="Maximum retry attempts on retryable provider failures.",
    )
    PROVIDER_BACKOFF_BASE_SECONDS: float = Field(
        default=0.5,
        ge=0.1,
        le=10.0,
        description="Initial exponential backoff delay in seconds.",
    )
    PROVIDER_BACKOFF_MAX_SECONDS: float = Field(
        default=4.0,
        ge=0.5,
        le=30.0,
        description="Ceiling for individual backoff wait delay in seconds.",
    )
    PROVIDER_RETRY_BUDGET_SECONDS: float = Field(
        default=8.0,
        ge=1.0,
        le=60.0,
        description=(
            "Hard cumulative time budget across all retry attempts in seconds."
        ),
    )

    # Phase 3 Agent Workflow Bounds and Guardrails
    AGENT_MAX_TOOL_CALLS: int = MAX_TOOL_CALLS
    AGENT_MAX_REPAIR_ATTEMPTS: int = MAX_REPAIR_ATTEMPTS
    AGENT_RECURSION_LIMIT: int = AGENT_RECURSION_LIMIT

    # Phase 4 OpenRouteService Routing Provider Settings
    OPENROUTESERVICE_API_KEY: str | None = Field(
        default=None,
        description="OpenRouteService API key for directions and transit context.",
    )
    OPENROUTESERVICE_BASE_URL: str = Field(
        default="https://api.openrouteservice.org/v2/directions",
        description="OpenRouteService directions API endpoint base URL.",
    )
    OPENROUTESERVICE_TIMEOUT_SECONDS: float = Field(
        default=4.0,
        ge=0.5,
        le=30.0,
        description="Request timeout in seconds for OpenRouteService requests.",
    )
    OPENROUTESERVICE_MAX_RETRIES: int = Field(
        default=1,
        ge=0,
        le=5,
        description="Max retries for transient OpenRouteService failures.",
    )
    ROUTING_PROVIDER_MODE: Literal["live", "mock"] = Field(
        default="mock",
        description="Routing provider operating mode: live API or deterministic mock.",
    )

    # Phase 5 Geoapify Places Provider Settings
    GEOAPIFY_API_KEY: str | None = Field(
        default=None,
        repr=False,
        description="Geoapify API key for Places POI search.",
    )
    GEOAPIFY_BASE_URL: str = Field(
        default="https://api.geoapify.com/v2/places",
        description="Geoapify Places API v2 endpoint base URL.",
    )
    GEOAPIFY_TIMEOUT_SECONDS: float = Field(
        default=5.0,
        ge=0.5,
        le=30.0,
        description="Request timeout in seconds for Geoapify Places requests.",
    )
    GEOAPIFY_MAX_RETRIES: int = Field(
        default=1,
        ge=0,
        le=5,
        description="Max retries for transient Geoapify failures.",
    )
    PLACES_PROVIDER_MODE: Literal["live", "mock"] = Field(
        default="mock",
        description="Places provider operating mode: live API or deterministic mock.",
    )

    # Phase 4 Optional LLM Repair Gateway Settings (off by default)
    LLM_PROVIDER: Literal["none", "openai", "anthropic", "custom"] = Field(
        default="none",
        description=(
            "LLM provider for optional repair gateway: 'none' (default), "
            "'openai', 'anthropic', 'custom'."
        ),
    )
    LLM_API_KEY: str | None = Field(
        default=None,
        repr=False,
        description="API key for optional LLM repair gateway (secret).",
    )
    LLM_MODEL: str = Field(
        default="gpt-4o-mini",
        description="Model identifier for optional LLM repair gateway.",
    )
    LLM_TIMEOUT_SECONDS: float = Field(
        default=10.0,
        ge=0.5,
        le=120.0,
        description="Request timeout in seconds for LLM repair calls.",
    )
    LLM_MAX_OUTPUT_TOKENS: int = Field(
        default=2048,
        ge=64,
        le=8192,
        description="Maximum output token bound for LLM repair responses.",
    )

    @field_validator(
        "DATABASE_URL",
        "OPENROUTESERVICE_API_KEY",
        "GEOAPIFY_API_KEY",
        "LLM_API_KEY",
        mode="before",
    )
    @classmethod
    def empty_str_to_none(cls, v: str | None) -> str | None:
        if isinstance(v, str) and not v.strip():
            return None
        return v

    @field_validator("CORS_ORIGINS", mode="after")
    @classmethod
    def assemble_cors_origins(cls, v: list[str] | str) -> list[str]:
        if isinstance(v, str):
            origins = [i.strip() for i in v.split(",") if i.strip()]
        elif isinstance(v, list):
            origins = [str(i).strip() for i in v if str(i).strip()]
        else:
            return []

        for origin in origins:
            if origin == "*":
                raise ValueError(
                    "Wildcard '*' is not permitted in CORS_ORIGINS; "
                    "specify explicit origins."
                )
        return origins

    @model_validator(mode="after")
    def validate_production_auth_mode(self) -> "Settings":
        if self.APP_ENV == "production" and self.AUTH_MODE == "dev":
            raise ValueError(
                "AUTH_MODE 'dev' is strictly prohibited when APP_ENV='production'. "
                "Development authentication mode provides no identity verification "
                "and must never be enabled in production environments."
            )
        return self


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings singleton."""
    return Settings()
