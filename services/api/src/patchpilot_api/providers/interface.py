from typing import Protocol, runtime_checkable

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
)


class ProviderUnavailableError(Exception):
    pass


@runtime_checkable
class ProviderInterface(Protocol):
    async def inspect(self, context: InspectorInput) -> InspectorOutput: ...

    async def diagnose(self, context: AnalystInput) -> AnalystOutput: ...

    async def plan(self, context: PlannerInput) -> PlannerOutput: ...

    async def review(self, context: ReviewerInput) -> ReviewerOutput: ...

    async def strategize(self, context: StrategistInput) -> StrategistOutput: ...
