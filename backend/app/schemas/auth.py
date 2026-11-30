"""Pydantic schemas for authentication and identity principal representation."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict


class CurrentUser(BaseModel):
    """Immutable representation of the currently authenticated identity principal.

    Contains minimal identity linkage: the internal user UUID and the identity
    provider subject claim string.
    STRICT PRIVACY POLICY: Never store or expose passwords, tokens, emails,
    or phone numbers in this principal.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: UUID
    auth_subject: str
