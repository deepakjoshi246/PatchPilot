import asyncio
from collections.abc import Awaitable, Callable

from pydantic import BaseModel, ValidationError
from sqlmodel import Session

from patchpilot_api.context.service import ContextBundle
from patchpilot_api.detection.service import ProjectInventory
from patchpilot_api.models import PipelineStage, RepairRun, utc_now
from patchpilot_api.providers.interface import ProviderInterface, ProviderUnavailableError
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


class PipelineStageFailure(Exception):
    def __init__(self, stage: str, error_code: str) -> None:
        super().__init__(f"Provider stage {stage} failed: {error_code}")
        self.stage = stage
        self.error_code = error_code


async def _execute_stage[OutputModel: BaseModel](
    session: Session,
    run: RepairRun,
    stage_name: str,
    run_status: str,
    provider_call: Callable[[], Awaitable[object]],
    output_model: type[OutputModel],
    timeout_seconds: float,
) -> OutputModel:
    record = PipelineStage(
        run_id=run.id,
        stage=stage_name,
        status="running",
        started_at=utc_now(),
    )
    run.status = run_status
    session.add(record)
    session.add(run)
    session.commit()

    try:
        raw_output = await asyncio.wait_for(provider_call(), timeout=timeout_seconds)
    except TimeoutError as error:
        _fail_stage(session, run, record, "provider_timeout")
        raise PipelineStageFailure(stage_name, "provider_timeout") from error
    except ProviderUnavailableError as error:
        _fail_stage(session, run, record, "provider_unavailable")
        raise PipelineStageFailure(stage_name, "provider_unavailable") from error
    except ValidationError as error:
        _fail_stage(session, run, record, "provider_schema_invalid")
        raise PipelineStageFailure(stage_name, "provider_schema_invalid") from error

    try:
        output = output_model.model_validate(raw_output)
    except ValidationError as error:
        _fail_stage(session, run, record, "provider_schema_invalid")
        raise PipelineStageFailure(stage_name, "provider_schema_invalid") from error

    record.status = "completed"
    record.output = output.model_dump(mode="json")
    record.completed_at = utc_now()
    session.add(record)
    session.commit()
    return output


def _fail_stage(
    session: Session,
    run: RepairRun,
    record: PipelineStage,
    error_code: str,
) -> None:
    record.status = "failed"
    record.error_code = error_code
    record.completed_at = utc_now()
    run.status = "failed"
    session.add(record)
    session.add(run)
    session.commit()


async def execute_pipeline(
    session: Session,
    run: RepairRun,
    context: ContextBundle,
    inventory: ProjectInventory,
    provider: ProviderInterface,
    timeout_seconds: float,
) -> None:
    inspector = await _execute_stage(
        session,
        run,
        "inspector",
        "inspecting",
        lambda: provider.inspect(InspectorInput(context=context, inventory=inventory)),
        InspectorOutput,
        timeout_seconds,
    )
    diagnosis = await _execute_stage(
        session,
        run,
        "analyst",
        "diagnosing",
        lambda: provider.diagnose(AnalystInput(context=context, inspector=inspector)),
        AnalystOutput,
        timeout_seconds,
    )
    plan = await _execute_stage(
        session,
        run,
        "planner",
        "planning",
        lambda: provider.plan(PlannerInput(context=context, diagnosis=diagnosis)),
        PlannerOutput,
        timeout_seconds,
    )
    await _execute_stage(
        session,
        run,
        "reviewer",
        "reviewing",
        lambda: provider.review(ReviewerInput(context=context, plan=plan)),
        ReviewerOutput,
        timeout_seconds,
    )
    await _execute_stage(
        session,
        run,
        "strategist",
        "reviewing",
        lambda: provider.strategize(StrategistInput(inventory=inventory, plan=plan)),
        StrategistOutput,
        timeout_seconds,
    )

    run.status = "awaiting_review"
    session.add(run)
    session.commit()


def validate_run_context(
    run: RepairRun,
    project_metadata: dict[str, object],
) -> tuple[ContextBundle, ProjectInventory]:
    if run.context_bundle is None:
        raise ValueError("Repair run has no stored context bundle.")
    context = ContextBundle.model_validate(run.context_bundle)
    inventory = ProjectInventory.model_validate(project_metadata)
    return context, inventory
