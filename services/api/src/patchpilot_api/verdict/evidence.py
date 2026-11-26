import hashlib
import json
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from patchpilot_api.config import Settings
from patchpilot_api.context.service import redact_secrets
from patchpilot_api.models import TestExecution
from patchpilot_api.verdict.policy import (
    ExecutionEvidence,
    VerdictInput,
    VerdictResult,
    evaluate_pre_report_verdict,
    evaluate_verdict,
)

POLICY_VERSION = "1.0"
REPORT_SCHEMA_VERSION = "1.0"
RequiredPhase = Literal["baseline", "targeted", "regression"]
REQUIRED_PHASES: tuple[RequiredPhase, ...] = ("baseline", "targeted", "regression")


def canonical_json_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def canonical_sha256(value: object) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


class ProofCheck(BaseModel):
    phase: RequiredPhase
    status: str
    command: str | None
    created_at: datetime | None
    exit_code: int | None
    duration_ms: int | None
    timed_out: bool
    output: str
    output_truncated: bool


class ProofCard(BaseModel):
    workspace_id: UUID
    run_id: UUID
    created_at: datetime
    run_status: str
    provider_mode: str
    verdict: Literal["VERIFIED", "FAILED", "NEEDS_REVIEW"]
    reasons: list[str]
    original_failure: dict[str, object]
    diagnosis: dict[str, object]
    patch_summary: dict[str, object]
    checks: list[ProofCheck]
    risk_flags: list[dict[str, object]]
    changed_file_coverage: dict[str, object] | None
    limitations: list[str]
    evidence_manifest: dict[str, object]
    snapshot_hash: str | None
    patch_hash: str | None
    log_hashes: dict[str, str | None]
    report_hash: str
    manifest_hash: str
    policy_version: str
    report_schema_version: str


def _bounded_redacted_output(value: str, max_bytes: int) -> tuple[str, bool]:
    redacted = redact_secrets(value)
    encoded = redacted.encode("utf-8")
    if len(encoded) <= max_bytes:
        return redacted, False
    return encoded[:max_bytes].decode("utf-8", errors="ignore"), True


def _check_data(
    executions: list[TestExecution],
    max_output_bytes: int,
) -> tuple[list[ProofCheck], dict[str, str | None], dict[str, ExecutionEvidence | None]]:
    by_phase = {item.phase: item for item in executions}
    checks: list[ProofCheck] = []
    log_hashes: dict[str, str | None] = {}
    execution_evidence: dict[str, ExecutionEvidence | None] = {}
    for phase in REQUIRED_PHASES:
        execution = by_phase.get(phase)
        if execution is None:
            checks.append(
                ProofCheck(
                    phase=phase,
                    status="not_run",
                    command=None,
                    created_at=None,
                    exit_code=None,
                    duration_ms=None,
                    timed_out=False,
                    output="",
                    output_truncated=False,
                )
            )
            log_hashes[phase] = None
            execution_evidence[phase] = None
            continue

        output, output_truncated = _bounded_redacted_output(execution.output, max_output_bytes)
        if execution.timed_out:
            check_status = "timed_out"
        elif execution.exit_code is None:
            check_status = "incomplete"
        else:
            check_status = "passed" if execution.exit_code == 0 else "failed"
        checks.append(
            ProofCheck(
                phase=phase,
                status=check_status,
                command=execution.command,
                created_at=execution.created_at,
                exit_code=execution.exit_code,
                duration_ms=execution.duration_ms,
                timed_out=execution.timed_out,
                output=output,
                output_truncated=output_truncated,
            )
        )
        log_hashes[phase] = hashlib.sha256(output.encode("utf-8")).hexdigest()
        execution_evidence[phase] = ExecutionEvidence(
            exit_code=execution.exit_code,
            timed_out=execution.timed_out,
        )
    return checks, log_hashes, execution_evidence


def _report_payload_hash(card: ProofCard) -> str:
    payload = card.model_dump(mode="json", exclude={"report_hash", "manifest_hash"})
    manifest = payload.get("evidence_manifest")
    if isinstance(manifest, dict):
        manifest.pop("report_hash", None)
    return canonical_sha256(payload)


def build_proof_card(
    *,
    workspace_id: UUID,
    run_id: UUID,
    created_at: datetime,
    run_status: str,
    provider_mode: str,
    context_bundle: dict[str, object] | None,
    diagnosis: dict[str, object] | None,
    planner_output: dict[str, object] | None,
    patch_data: dict[str, object] | None,
    executions: list[TestExecution],
    snapshot_hash: str | None,
    patch_validation_passed: bool | None,
    patch_approved: bool,
    patch_applied: bool,
    provider_stage_failed: bool,
    runner_available: bool,
    runner_image: str,
    risk_flags: list[dict[str, object]],
    settings: Settings,
) -> ProofCard:
    checks, log_hashes, execution_evidence = _check_data(
        executions,
        settings.runner_max_output_bytes,
    )
    patch_hash = (
        str(patch_data["patch_hash"])
        if patch_data is not None and patch_data.get("patch_hash")
        else None
    )
    blocking_risk = any(flag.get("severity") == "blocking" for flag in risk_flags)
    verdict_input = VerdictInput(
        patch_approved=patch_approved,
        patch_validation_passed=patch_validation_passed,
        patch_applied=patch_applied,
        provider_stage_failed=provider_stage_failed,
        runner_available=runner_available,
        baseline=execution_evidence["baseline"],
        targeted=execution_evidence["targeted"],
        regression=execution_evidence["regression"],
        blocking_risk_flag=blocking_risk,
        snapshot_hash=snapshot_hash,
        patch_hash=patch_hash,
        log_hashes=log_hashes,
        report_hash=None,
        manifest_hash=None,
    )
    preliminary = evaluate_pre_report_verdict(verdict_input)
    limitations = (
        []
        if runner_available
        else ["The isolated runner is not integrated; uploaded project code was not executed."]
    )
    manifest: dict[str, object] = {
        "workspace_id": str(workspace_id),
        "run_id": str(run_id),
        "snapshot_hash": snapshot_hash,
        "patch_hash": patch_hash,
        "log_hashes": log_hashes,
        "checks": [
            {
                "phase": item.phase,
                "command": item.command,
                "created_at": item.created_at.isoformat() if item.created_at is not None else None,
                "exit_code": item.exit_code,
                "duration_ms": item.duration_ms,
                "timed_out": item.timed_out,
            }
            for item in checks
        ],
        "created_at": created_at.isoformat(),
        "runner_image": runner_image if runner_available else None,
        "policy_version": POLICY_VERSION,
        "report_schema_version": REPORT_SCHEMA_VERSION,
    }
    card = ProofCard(
        workspace_id=workspace_id,
        run_id=run_id,
        created_at=created_at,
        run_status=run_status,
        provider_mode=provider_mode,
        verdict=preliminary.verdict,
        reasons=preliminary.reasons,
        original_failure=context_bundle or {},
        diagnosis=diagnosis or {},
        patch_summary={
            **(planner_output or {}),
            **(patch_data or {}),
        },
        checks=checks,
        risk_flags=risk_flags,
        changed_file_coverage=None,
        limitations=limitations,
        evidence_manifest=manifest,
        snapshot_hash=snapshot_hash,
        patch_hash=patch_hash,
        log_hashes=log_hashes,
        report_hash="",
        manifest_hash="",
        policy_version=POLICY_VERSION,
        report_schema_version=REPORT_SCHEMA_VERSION,
    )
    report_hash = _report_payload_hash(card)
    manifest["report_hash"] = report_hash
    card.evidence_manifest["report_hash"] = report_hash
    manifest_hash = canonical_sha256(manifest)
    final_result: VerdictResult = evaluate_verdict(
        verdict_input.model_copy(
            update={
                "report_hash": report_hash,
                "manifest_hash": manifest_hash,
            }
        )
    )
    if final_result.verdict != card.verdict or final_result.reasons != card.reasons:
        card.verdict = final_result.verdict
        card.reasons = final_result.reasons
        report_hash = _report_payload_hash(card)
        manifest["report_hash"] = report_hash
        card.evidence_manifest["report_hash"] = report_hash
        manifest_hash = canonical_sha256(manifest)
        final_result = evaluate_verdict(
            verdict_input.model_copy(
                update={
                    "report_hash": report_hash,
                    "manifest_hash": manifest_hash,
                }
            )
        )
        card.verdict = final_result.verdict
        card.reasons = final_result.reasons
        card.manifest_hash = manifest_hash
    card.manifest_hash = manifest_hash
    card.report_hash = report_hash
    return card
