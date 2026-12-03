import asyncio
from collections.abc import Awaitable, Callable

from pydantic import ValidationError
from sqlmodel import Session

from patchpilot_api.config import Settings
from patchpilot_api.context.service import ContextBundle
from patchpilot_api.detection.service import ProjectInventory
from patchpilot_api.models import AIUsageRecord, PipelineStage, RepairRun, utc_now
from patchpilot_api.patches.service import analyze_patch_risks
from patchpilot_api.providers.interface import (
    ProviderCallCancelledError,
    ProviderInterface,
    ProviderUnavailableError,
)
from patchpilot_api.providers.schemas import (
    AnalystInput,
    AnalystOutput,
    InspectorInput,
    InspectorOutput,
    MockOutput,
    PlannerInput,
    PlannerOutput,
    ProviderRequestUsage,
    ReviewerInput,
    ReviewerOutput,
    RiskFlag,
    StrategistInput,
    StrategistOutput,
)


class PipelineStageFailure(Exception):
    def __init__(self, stage: str, error_code: str) -> None:
        super().__init__(f"Provider stage {stage} failed: {error_code}")
        self.stage = stage
        self.error_code = error_code


async def _execute_stage[OutputModel: MockOutput](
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
    except ProviderCallCancelledError as error:
        _persist_usage(
            session,
            run,
            stage_name,
            error.provider,
            error.model,
            error.request_attempts,
        )
        _fail_stage(session, run, record, "provider_cancelled")
        raise
    except TimeoutError as error:
        _fail_stage(session, run, record, "provider_timeout")
        raise PipelineStageFailure(stage_name, "provider_timeout") from error
    except ProviderUnavailableError as error:
        _persist_usage(
            session,
            run,
            stage_name,
            error.provider,
            error.model,
            error.request_attempts,
        )
        _fail_stage(session, run, record, error.error_code)
        raise PipelineStageFailure(stage_name, error.error_code) from error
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
    _persist_usage(
        session,
        run,
        stage_name,
        output.provider,
        output.model,
        output.request_attempts,
        commit=False,
    )
    session.commit()
    return output


def _persist_usage(
    session: Session,
    run: RepairRun,
    stage: str,
    provider: str,
    model: str | None,
    attempts: list[ProviderRequestUsage],
    *,
    commit: bool = True,
) -> None:
    for attempt in attempts:
        session.add(
            AIUsageRecord(
                workspace_id=run.workspace_id,
                run_id=run.id,
                stage=stage,
                provider=provider,
                model=model,
                attempt=attempt.attempt,
                input_tokens=attempt.input_tokens,
                output_tokens=attempt.output_tokens,
                latency_ms=attempt.latency_ms,
                request_status=attempt.request_status,
            )
        )
    if commit and attempts:
        session.commit()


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
    file_manifest: dict[str, int],
    provider: ProviderInterface,
    settings: Settings,
) -> None:
    inspector = await _execute_stage(
        session,
        run,
        "inspector",
        "inspecting",
        lambda: provider.inspect(InspectorInput(context=context, inventory=inventory)),
        InspectorOutput,
        settings.provider_stage_timeout_seconds,
    )
    diagnosis = await _execute_stage(
        session,
        run,
        "analyst",
        "diagnosing",
        lambda: provider.diagnose(AnalystInput(context=context, inspector=inspector)),
        AnalystOutput,
        settings.provider_stage_timeout_seconds,
    )
    plan = await _execute_stage(
        session,
        run,
        "planner",
        "planning",
        lambda: provider.plan(PlannerInput(context=context, diagnosis=diagnosis)),
        PlannerOutput,
        settings.provider_stage_timeout_seconds,
    )

    patch_valid, deterministic_risks = analyze_patch_risks(
        plan.unified_diff,
        file_manifest,
        settings.patch_max_files,
        settings.max_path_depth,
    )
    reviewer_input = ReviewerInput(
        context=context,
        plan=plan,
        deterministic_risks=[
            RiskFlag.model_validate(flag.model_dump(mode="json")) for flag in deterministic_risks
        ],
    )
    has_blocking_risk = any(flag.severity == "blocking" for flag in deterministic_risks)
    has_high_risk = any(flag.severity == "high" for flag in deterministic_risks)

    async def review_plan() -> ReviewerOutput:
        should_call_provider = run.provider_mode == "mock" or (
            settings.ai_enable_review and has_high_risk and not has_blocking_risk
        )
        if not should_call_provider:
            return ReviewerOutput(
                risk_flags=reviewer_input.deterministic_risks,
                review_ready=patch_valid and not has_blocking_risk and not has_high_risk,
                provider="deterministic_reviewer",
                is_mock=False,
                disclaimer=None,
            )

        model_review = ReviewerOutput.model_validate(await provider.review(reviewer_input))
        risks_by_key = {
            (flag.category, flag.severity, flag.detail): flag
            for flag in [
                *reviewer_input.deterministic_risks,
                *model_review.risk_flags,
            ]
        }
        combined_risks = list(risks_by_key.values())
        blocked = any(flag.severity == "blocking" for flag in combined_risks)
        return model_review.model_copy(
            update={
                "risk_flags": combined_risks,
                "review_ready": model_review.review_ready and not blocked,
            }
        )

    await _execute_stage(
        session,
        run,
        "reviewer",
        "reviewing",
        review_plan,
        ReviewerOutput,
        settings.provider_stage_timeout_seconds,
    )
    await _execute_stage(
        session,
        run,
        "strategist",
        "reviewing",
        lambda: provider.strategize(StrategistInput(inventory=inventory, plan=plan)),
        StrategistOutput,
        settings.provider_stage_timeout_seconds,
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
