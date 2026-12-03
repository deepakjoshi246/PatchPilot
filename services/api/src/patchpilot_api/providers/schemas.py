from typing import Literal

from pydantic import BaseModel, Field, model_validator

from patchpilot_api.context.service import ContextBundle
from patchpilot_api.detection.service import SAFE_TEST_COMMANDS, ProjectInventory

RequestStatus = Literal[
    "succeeded",
    "retryable_error",
    "failed",
    "timed_out",
    "invalid_response",
    "cancelled",
]

MOCK_DISCLAIMER = (
    "Deterministic mock output only; no AI diagnosis or code-specific repair was performed."
)


class ProviderRequestUsage(BaseModel):
    attempt: int = Field(ge=1)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    latency_ms: int = Field(ge=0)
    request_status: RequestStatus


class MockOutput(BaseModel):
    provider: str = "deterministic_mock"
    model: str | None = None
    is_mock: bool = True
    disclaimer: str | None = MOCK_DISCLAIMER
    request_attempts: list[ProviderRequestUsage] = Field(default_factory=list, exclude=True)


class EvidenceReference(BaseModel):
    path: str
    start_line: int | None = Field(default=None, ge=1)
    end_line: int | None = Field(default=None, ge=1)
    reason: str


class InspectorInput(BaseModel):
    context: ContextBundle
    inventory: ProjectInventory


class InspectorOutput(MockOutput):
    bug_category: str
    affected_files: list[str]
    severity: Literal["unassessed", "low", "medium", "high", "critical"]


class AnalystInput(BaseModel):
    context: ContextBundle
    inspector: InspectorOutput


class AnalystOutput(MockOutput):
    summary: str
    root_cause_hypothesis: str
    assumptions: list[str]
    unknowns: list[str]
    confidence: Literal["low", "medium", "high"]
    evidence_references: list[EvidenceReference]


class PlannerInput(BaseModel):
    context: ContextBundle
    diagnosis: AnalystOutput


class PlannerOutput(MockOutput):
    unified_diff: str
    test_plan: list[str]


class RiskFlag(BaseModel):
    category: str
    severity: Literal["low", "medium", "high", "blocking"]
    detail: str


class ReviewerInput(BaseModel):
    context: ContextBundle
    plan: PlannerOutput
    deterministic_risks: list[RiskFlag] = Field(default_factory=list)


class ReviewerOutput(MockOutput):
    risk_flags: list[RiskFlag]
    review_ready: bool


class SuggestedCommand(BaseModel):
    command: str
    evidence: str
    requires_confirmation: bool

    @model_validator(mode="after")
    def enforce_confirmation_for_non_allowlisted_command(self) -> "SuggestedCommand":
        if self.command not in SAFE_TEST_COMMANDS and not self.requires_confirmation:
            raise ValueError("Commands outside the safe allowlist require confirmation.")
        return self


class StrategistInput(BaseModel):
    inventory: ProjectInventory
    plan: PlannerOutput


class StrategistOutput(MockOutput):
    baseline_command: SuggestedCommand | None
    targeted_command: SuggestedCommand | None
    regression_command: SuggestedCommand | None
