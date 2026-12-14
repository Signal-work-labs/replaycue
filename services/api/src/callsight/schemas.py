"""Pydantic request and response schemas for the HTTP API."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from .auth import KeyPurpose
from .scorecard import DEFAULT_WEIGHTS

SpeakerName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
Phrase = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class AnalyzeRequest(BaseModel):
    call_id: str = "adhoc"
    transcript: str = Field(description="Plain text, one turn per line: '[mm:ss] Speaker: text'")
    competitors: list[str] = Field(default_factory=list)
    deal_stage: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)] | None = None


class ConnectorSecret(BaseModel):
    secret: str = Field(default="", max_length=200)  # empty removes it


class DealIn(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    stage: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] | None = None
    amount: float | None = Field(default=None, ge=0)


class CallDeal(BaseModel):
    deal_id: UUID | None = None  # None unlinks


class CommentIn(BaseModel):
    segment_id: int = Field(ge=0, description="The transcript line (segment id) the comment is on")
    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class SpeakerUpdate(BaseModel):
    names: dict[str, SpeakerName] = Field(
        default_factory=dict,
        max_length=20,
        description='Renames, e.g. {"Speaker 1": "Alex"}',
    )
    rep: SpeakerName | None = Field(None, description="Which speaker (after renaming) is the sales rep")


class Tracker(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
    phrases: list[Phrase] = Field(min_length=1, max_length=20)


class OrgSettings(BaseModel):
    competitors: list[Phrase] | None = Field(
        default=None, max_length=50, description="Competitor names to flag when mentioned on a call"
    )
    trackers: list[Tracker] | None = Field(
        default=None, max_length=20, description="Named phrase lists matched on every call, past ones included"
    )


class ScorecardUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    weights: dict[str, Annotated[int, Field(strict=True, ge=0, le=100)]] | None = Field(
        description="All built-in criterion weights (whole points summing to 100), or null to reset.",
    )

    @field_validator("weights")
    @classmethod
    def validate_weights(cls, weights: dict[str, int] | None) -> dict[str, int] | None:
        if weights is not None and (weights.keys() != DEFAULT_WEIGHTS.keys() or sum(weights.values()) != 100):
            raise ValueError("Supply every criterion and make the weights add up to 100")
        return weights


class SavedViewFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: Annotated[str, Field(max_length=240)] = ""
    status: Literal["", "done", "queued", "processing", "failed"] = ""
    meaning: bool = False
    source: Annotated[str, Field(max_length=40)] = ""
    rep: Annotated[str, Field(max_length=200)] = ""
    fromDate: Annotated[str, Field(max_length=10)] = ""
    toDate: Annotated[str, Field(max_length=10)] = ""
    severity: Literal["", "high", "medium", "low", "info"] = ""
    tracker: Annotated[str, Field(max_length=80)] = ""

    @field_validator("fromDate", "toDate")
    @classmethod
    def validate_filter_date(cls, value: str) -> str:
        if value:
            try:
                date.fromisoformat(value)
            except ValueError as exc:
                raise ValueError("Dates must use YYYY-MM-DD format") from exc
        return value


class SharedSavedViewCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    filters: SavedViewFilters


class PlaybookCriterion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40, pattern=r"^[a-z0-9][a-z0-9_-]*$")]
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    guidance: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=700)]
    weight: Annotated[int, Field(strict=True, ge=1, le=100)]


class PlaybookUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    criteria: list[PlaybookCriterion] = Field(min_length=1, max_length=12)

    @field_validator("criteria")
    @classmethod
    def validate_criteria(cls, criteria: list[PlaybookCriterion]) -> list[PlaybookCriterion]:
        keys = [item.key for item in criteria]
        if len(set(keys)) != len(keys):
            raise ValueError("Playbook criterion keys must be unique")
        if sum(item.weight for item in criteria) != 100:
            raise ValueError("Playbook criterion weights must add up to 100")
        return criteria


class StagePlaybookUpdate(PlaybookUpdate):
    stage: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class PlaybookPreviewRequest(PlaybookUpdate):
    call_id: UUID


class PlaybookReviewUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Annotated[int, Field(strict=True, ge=1)]
    rating: Literal["met", "partially_met", "not_met", "not_applicable"] | None
    note: Annotated[str, StringConstraints(max_length=1000)] = ""


class KeyCreate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    admin: bool = False  # legacy API clients; scoped keys never get this flag
    purpose: KeyPurpose = "workspace"
    expires_in_days: Annotated[int, Field(strict=True, ge=1, le=365)] = 30


class AdminGrant(BaseModel):
    email: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=254)]


class InvitationAcceptRequest(BaseModel):
    token: Annotated[str, StringConstraints(min_length=32, max_length=256)]


class PlatformOrgCreate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]


class PlatformInvitationCreate(BaseModel):
    org_id: UUID
    email: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=254)]
    role: Literal["member", "admin"] = "member"


class GeminiSettingsIn(BaseModel):
    api_key: str | None = Field(default=None, max_length=256)
    model: str | None = Field(default=None, max_length=80)


class GeminiSettingsOut(BaseModel):
    configured: bool
    env_configured: bool
    model: str
    default_model: str
