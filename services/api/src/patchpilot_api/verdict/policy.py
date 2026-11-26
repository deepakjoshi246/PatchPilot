from typing import Literal

from pydantic import BaseModel

Verdict = Literal["VERIFIED", "FAILED", "NEEDS_REVIEW"]


class ExecutionEvidence(BaseModel):
    exit_code: int | None
    timed_out: bool


class VerdictInput(BaseModel):
    patch_approved: bool
    patch_validation_passed: bool | None
    patch_applied: bool
    provider_stage_failed: bool
    runner_available: bool
    baseline: ExecutionEvidence | None
    targeted: ExecutionEvidence | None
    regression: ExecutionEvidence | None
    blocking_risk_flag: bool
    snapshot_hash: str | None
    patch_hash: str | None
    log_hashes: dict[str, str | None]
    report_hash: str | None
    manifest_hash: str | None


class VerdictResult(BaseModel):
    verdict: Verdict
    reasons: list[str]


def _evaluate(input_data: VerdictInput, require_report_hashes: bool) -> VerdictResult:
    if input_data.patch_validation_passed is False or input_data.provider_stage_failed:
        return VerdictResult(
            verdict="FAILED",
            reasons=[
                "provider_stage_failed"
                if input_data.provider_stage_failed
                else "patch_validation_failed"
            ],
        )
    if not input_data.patch_approved or not input_data.patch_applied:
        return VerdictResult(
            verdict="NEEDS_REVIEW",
            reasons=[
                "patch_not_approved" if not input_data.patch_approved else "patch_not_applied"
            ],
        )
    if input_data.patch_validation_passed is None:
        return VerdictResult(
            verdict="NEEDS_REVIEW",
            reasons=["patch_validation_missing"],
        )
    if not input_data.runner_available:
        return VerdictResult(
            verdict="NEEDS_REVIEW",
            reasons=["runner_unavailable"],
        )
    if input_data.baseline is None or input_data.baseline.timed_out:
        return VerdictResult(
            verdict="NEEDS_REVIEW",
            reasons=["baseline_missing_or_timed_out"],
        )
    if input_data.baseline.exit_code is None:
        return VerdictResult(
            verdict="NEEDS_REVIEW",
            reasons=["baseline_exit_code_missing"],
        )
    if input_data.baseline.exit_code == 0:
        return VerdictResult(
            verdict="NEEDS_REVIEW",
            reasons=["baseline_did_not_reproduce_failure"],
        )
    if input_data.targeted is None or input_data.targeted.timed_out:
        return VerdictResult(
            verdict="NEEDS_REVIEW",
            reasons=["targeted_missing_or_timed_out"],
        )
    if input_data.targeted.exit_code is None:
        return VerdictResult(
            verdict="NEEDS_REVIEW",
            reasons=["targeted_exit_code_missing"],
        )
    if input_data.regression is None or input_data.regression.timed_out:
        return VerdictResult(
            verdict="NEEDS_REVIEW",
            reasons=["regression_missing_or_timed_out"],
        )
    if input_data.regression.exit_code is None:
        return VerdictResult(
            verdict="NEEDS_REVIEW",
            reasons=["regression_exit_code_missing"],
        )
    if input_data.targeted.exit_code != 0:
        return VerdictResult(
            verdict="FAILED",
            reasons=["targeted_test_failed"],
        )
    if input_data.regression.exit_code != 0:
        return VerdictResult(
            verdict="FAILED",
            reasons=["regression_test_failed"],
        )
    if input_data.blocking_risk_flag:
        return VerdictResult(
            verdict="NEEDS_REVIEW",
            reasons=["blocking_risk_flag"],
        )

    required_hashes = {
        "snapshot_hash": input_data.snapshot_hash,
        "patch_hash": input_data.patch_hash,
        "baseline_log_hash": input_data.log_hashes.get("baseline"),
        "targeted_log_hash": input_data.log_hashes.get("targeted"),
        "regression_log_hash": input_data.log_hashes.get("regression"),
    }
    if require_report_hashes:
        required_hashes["report_hash"] = input_data.report_hash
        required_hashes["manifest_hash"] = input_data.manifest_hash
    missing_hashes = [name for name, value in required_hashes.items() if not value]
    if missing_hashes:
        return VerdictResult(
            verdict="NEEDS_REVIEW",
            reasons=[f"missing_evidence_hash:{name}" for name in missing_hashes],
        )
    return VerdictResult(verdict="VERIFIED", reasons=["all_required_checks_passed"])


def evaluate_verdict(input_data: VerdictInput) -> VerdictResult:
    return _evaluate(input_data, require_report_hashes=True)


def evaluate_pre_report_verdict(input_data: VerdictInput) -> VerdictResult:
    return _evaluate(input_data, require_report_hashes=False)
