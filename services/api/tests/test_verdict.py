from datetime import UTC, datetime
from uuid import uuid4

import pytest

from patchpilot_api.config import Settings
from patchpilot_api.models import TestExecution
from patchpilot_api.verdict.evidence import (
    build_proof_card,
    canonical_sha256,
)
from patchpilot_api.verdict.policy import (
    ExecutionEvidence,
    VerdictInput,
    evaluate_verdict,
)


def valid_verdict_input() -> VerdictInput:
    return VerdictInput(
        patch_approved=True,
        patch_validation_passed=True,
        patch_applied=True,
        provider_stage_failed=False,
        runner_available=True,
        baseline=ExecutionEvidence(exit_code=1, timed_out=False),
        targeted=ExecutionEvidence(exit_code=0, timed_out=False),
        regression=ExecutionEvidence(exit_code=0, timed_out=False),
        blocking_risk_flag=False,
        snapshot_hash="snapshot",
        patch_hash="patch",
        log_hashes={
            "baseline": "baseline-log",
            "targeted": "targeted-log",
            "regression": "regression-log",
        },
        report_hash="report",
        manifest_hash="manifest",
    )


@pytest.mark.parametrize(
    ("updates", "expected_verdict", "expected_reason"),
    [
        ({"patch_approved": False}, "NEEDS_REVIEW", "patch_not_approved"),
        (
            {"patch_validation_passed": False},
            "FAILED",
            "patch_validation_failed",
        ),
        (
            {"patch_validation_passed": None},
            "NEEDS_REVIEW",
            "patch_validation_missing",
        ),
        (
            {"provider_stage_failed": True},
            "FAILED",
            "provider_stage_failed",
        ),
        (
            {"patch_approved": False, "provider_stage_failed": True},
            "FAILED",
            "provider_stage_failed",
        ),
        (
            {"patch_approved": False, "patch_validation_passed": False},
            "FAILED",
            "patch_validation_failed",
        ),
        ({"runner_available": False}, "NEEDS_REVIEW", "runner_unavailable"),
        ({"patch_applied": False}, "NEEDS_REVIEW", "patch_not_applied"),
        ({"baseline": None}, "NEEDS_REVIEW", "baseline_missing_or_timed_out"),
        (
            {"baseline": ExecutionEvidence(exit_code=1, timed_out=True)},
            "NEEDS_REVIEW",
            "baseline_missing_or_timed_out",
        ),
        (
            {"baseline": ExecutionEvidence(exit_code=0, timed_out=False)},
            "NEEDS_REVIEW",
            "baseline_did_not_reproduce_failure",
        ),
        ({"targeted": None}, "NEEDS_REVIEW", "targeted_missing_or_timed_out"),
        (
            {"targeted": ExecutionEvidence(exit_code=0, timed_out=True)},
            "NEEDS_REVIEW",
            "targeted_missing_or_timed_out",
        ),
        (
            {"targeted": ExecutionEvidence(exit_code=1, timed_out=False)},
            "FAILED",
            "targeted_test_failed",
        ),
        ({"regression": None}, "NEEDS_REVIEW", "regression_missing_or_timed_out"),
        (
            {"regression": ExecutionEvidence(exit_code=0, timed_out=True)},
            "NEEDS_REVIEW",
            "regression_missing_or_timed_out",
        ),
        (
            {"regression": ExecutionEvidence(exit_code=1, timed_out=False)},
            "FAILED",
            "regression_test_failed",
        ),
        ({"blocking_risk_flag": True}, "NEEDS_REVIEW", "blocking_risk_flag"),
        ({"snapshot_hash": None}, "NEEDS_REVIEW", "missing_evidence_hash:snapshot_hash"),
        ({"report_hash": None}, "NEEDS_REVIEW", "missing_evidence_hash:report_hash"),
        (
            {"manifest_hash": None},
            "NEEDS_REVIEW",
            "missing_evidence_hash:manifest_hash",
        ),
        ({}, "VERIFIED", "all_required_checks_passed"),
    ],
)
def test_verdict_policy_applies_ordered_conditions(
    updates: dict[str, object],
    expected_verdict: str,
    expected_reason: str,
) -> None:
    result = evaluate_verdict(valid_verdict_input().model_copy(update=updates))

    assert result.verdict == expected_verdict
    assert expected_reason in result.reasons


@pytest.mark.parametrize(
    "updates",
    [
        {"baseline": None},
        {"targeted": None},
        {"regression": None},
        {"baseline": ExecutionEvidence(exit_code=1, timed_out=True)},
        {"targeted": ExecutionEvidence(exit_code=0, timed_out=True)},
        {"regression": ExecutionEvidence(exit_code=0, timed_out=True)},
        {"snapshot_hash": None},
        {"patch_hash": None},
        {"log_hashes": {"baseline": "b", "targeted": None, "regression": "r"}},
        {"report_hash": None},
        {"manifest_hash": None},
    ],
)
def test_missing_or_unusable_evidence_never_verifies(updates: dict[str, object]) -> None:
    result = evaluate_verdict(valid_verdict_input().model_copy(update=updates))

    assert result.verdict != "VERIFIED"


def test_canonical_hash_is_independent_of_mapping_insertion_order() -> None:
    left = {"outer": {"z": 1, "a": 2}, "items": [3, {"y": 4, "b": 5}]}
    right = {"items": [3, {"b": 5, "y": 4}], "outer": {"a": 2, "z": 1}}

    assert canonical_sha256(left) == canonical_sha256(right)


def test_proof_card_redacts_and_bounds_test_output() -> None:
    execution = TestExecution(
        run_id=uuid4(),
        phase="baseline",
        command="python -m pytest",
        exit_code=1,
        duration_ms=25,
        output="API_KEY=top-secret\n" + ("x" * 200),
    )
    card = build_proof_card(
        workspace_id=uuid4(),
        run_id=execution.run_id,
        created_at=datetime.now(UTC),
        run_status="approved",
        provider_mode="mock",
        context_bundle=None,
        diagnosis=None,
        planner_output=None,
        patch_data=None,
        executions=[execution],
        snapshot_hash="snapshot",
        patch_validation_passed=True,
        patch_approved=True,
        patch_applied=True,
        provider_stage_failed=False,
        runner_available=True,
        runner_image="runner:test",
        risk_flags=[],
        settings=Settings(runner_max_output_bytes=32),
    )

    assert card.checks[0].output_truncated is True
    assert "top-secret" not in card.checks[0].output
    assert len(card.checks[0].output.encode("utf-8")) <= 32
    assert card.verdict == "NEEDS_REVIEW"
    assert card.manifest_hash
    assert card.report_hash
    assert card.evidence_manifest["report_hash"] == card.report_hash
    assert canonical_sha256(card.evidence_manifest) == card.manifest_hash
    report_payload = card.model_dump(mode="json", exclude={"report_hash", "manifest_hash"})
    report_manifest = report_payload["evidence_manifest"]
    assert isinstance(report_manifest, dict)
    report_manifest.pop("report_hash")
    assert canonical_sha256(report_payload) == card.report_hash
