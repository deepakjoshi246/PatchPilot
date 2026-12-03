import asyncio
from typing import Protocol, runtime_checkable

from patchpilot_api.providers.schemas import (
    AnalystInput,
    AnalystOutput,
    InspectorInput,
    InspectorOutput,
    PlannerInput,
    PlannerOutput,
    ProviderRequestUsage,
    ReviewerInput,
    ReviewerOutput,
    StrategistInput,
    StrategistOutput,
)


class ProviderUnavailableError(Exception):
    def __init__(
        self,
        error_code: str = "provider_unavailable",
        *,
        provider: str = "unknown",
        model: str | None = None,
        request_attempts: list[ProviderRequestUsage] | None = None,
    ) -> None:
        super().__init__(error_code)
        self.error_code = error_code
        self.provider = provider
        self.model = model
        self.request_attempts = request_attempts or []


class ProviderCallCancelledError(asyncio.CancelledError):
    def __init__(
        self,
        *,
        provider: str,
        model: str | None,
        request_attempts: list[ProviderRequestUsage],
    ) -> None:
        super().__init__("Provider call cancelled.")
        self.provider = provider
        self.model = model
        self.request_attempts = request_attempts


@runtime_checkable
class ProviderInterface(Protocol):
    async def aclose(self) -> None: ...

    async def list_models(self) -> list[str]: ...

    async def inspect(self, context: InspectorInput) -> InspectorOutput: ...

    async def diagnose(self, context: AnalystInput) -> AnalystOutput: ...

    async def plan(self, context: PlannerInput) -> PlannerOutput: ...

    async def review(self, context: ReviewerInput) -> ReviewerOutput: ...

    async def strategize(self, context: StrategistInput) -> StrategistOutput: ...
