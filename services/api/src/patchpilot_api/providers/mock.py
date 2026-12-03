from patchpilot_api.providers.mock_fixtures import (
    ANALYST_OUTPUT,
    INSPECTOR_OUTPUT,
    PLANNER_OUTPUT,
    REVIEWER_OUTPUT,
    STRATEGIST_OUTPUT,
)
from patchpilot_api.providers.schemas import (
    AnalystInput,
    AnalystOutput,
    InspectorInput,
    InspectorOutput,
    PlannerInput,
    PlannerOutput,
    ReviewerInput,
    ReviewerOutput,
    StrategistInput,
    StrategistOutput,
    SuggestedCommand,
)


class DeterministicMockProvider:
    async def aclose(self) -> None:
        return None

    async def list_models(self) -> list[str]:
        return []

    async def inspect(self, context: InspectorInput) -> InspectorOutput:
        return InspectorOutput.model_validate(
            {
                **INSPECTOR_OUTPUT,
                "affected_files": [item.path for item in context.context.files],
            }
        )

    async def diagnose(self, context: AnalystInput) -> AnalystOutput:
        fixture = {
            **ANALYST_OUTPUT,
            "evidence_references": [
                {
                    "path": path,
                    "reason": (
                        "Included in bounded context; mock provider did not analyze its contents."
                    ),
                }
                for path in context.inspector.affected_files
            ],
        }
        return AnalystOutput.model_validate(fixture)

    async def plan(self, context: PlannerInput) -> PlannerOutput:
        return PlannerOutput.model_validate(PLANNER_OUTPUT)

    async def review(self, context: ReviewerInput) -> ReviewerOutput:
        return ReviewerOutput.model_validate(REVIEWER_OUTPUT)

    async def strategize(self, context: StrategistInput) -> StrategistOutput:
        suggestions = [
            SuggestedCommand(
                command=command.command,
                evidence=command.evidence,
                requires_confirmation=command.requires_confirmation,
            )
            for command in context.inventory.candidate_test_commands
        ]
        baseline = suggestions[0] if suggestions else None
        return StrategistOutput.model_validate(
            {
                **STRATEGIST_OUTPUT,
                "baseline_command": baseline,
            }
        )
