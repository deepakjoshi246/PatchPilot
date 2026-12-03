import asyncio
import hashlib
import io
import os
import stat
import zipfile
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from patchpilot_api.config import Settings
from patchpilot_api.main import create_app
from patchpilot_api.models import (
    AIUsageRecord,
    PatchProposal,
    PipelineStage,
    ProofReport,
    RepairRun,
    ReviewEvent,
    SourceSnapshot,
    TestExecution,
    WorkspaceCredential,
)
from patchpilot_api.patches.service import PatchValidationError, validate_patch
from patchpilot_api.providers.interface import ProviderUnavailableError
from patchpilot_api.providers.mock import DeterministicMockProvider
from patchpilot_api.providers.schemas import (
    AnalystInput,
    InspectorInput,
    InspectorOutput,
    PlannerInput,
    PlannerOutput,
    ProviderRequestUsage,
    ReviewerInput,
    ReviewerOutput,
)


def make_zip(
    entries: list[tuple[str | zipfile.ZipInfo, bytes]],
    compression: int = zipfile.ZIP_DEFLATED,
) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=compression) as archive:
        for name, content in entries:
            archive.writestr(name, content)
    return buffer.getvalue()


def create_workspace(client: TestClient) -> dict[str, str]:
    response = client.post("/api/workspaces", json={"name": "  demo project  "})
    assert response.status_code == 201
    workspace = response.json()
    assert workspace["name"] == "demo project"
    return workspace


def upload_archive(
    client: TestClient,
    workspace: dict[str, str],
    archive: bytes,
    token: str | None = None,
):
    headers = {"Content-Type": "application/zip"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return client.post(
        f"/api/workspaces/{workspace['id']}/upload",
        content=archive,
        headers=headers,
    )


def make_client(tmp_path, provider=None, **settings_overrides) -> TestClient:
    database_path = (tmp_path / "workspaces.db").as_posix()
    settings = Settings(
        database_url=f"sqlite:///{database_path}",
        workspace_root=tmp_path / "stored-workspaces",
        **settings_overrides,
    )
    return TestClient(create_app(settings, provider))


def create_run(client: TestClient, workspace: dict[str, str]) -> dict[str, str]:
    response = client.post(
        f"/api/workspaces/{workspace['id']}/runs",
        headers={"Authorization": f"Bearer {workspace['access_token']}"},
        json={"issue_text": "The example crashes for an empty input"},
    )
    assert response.status_code == 201
    return response.json()


def test_upload_stores_hashed_immutable_snapshot_and_rejects_replacement(tmp_path) -> None:
    archive = make_zip([("src/main.py", b"print('hello')\n"), ("README.md", b"demo\n")])
    client = make_client(tmp_path)

    with client:
        workspace = create_workspace(client)
        response = upload_archive(client, workspace, archive, workspace["access_token"])

        assert response.status_code == 201
        result = response.json()
        assert result["workspace_id"] == workspace["id"]
        assert result["status"] == "uploaded"
        assert result["archive_sha256"] == hashlib.sha256(archive).hexdigest()
        assert result["file_count"] == 2
        assert result["files"] == [
            {"path": "README.md", "size": 5},
            {"path": "src/main.py", "size": 15},
        ]

        snapshot_dir = tmp_path / "stored-workspaces" / workspace["id"] / result["snapshot_id"]
        original_source = snapshot_dir / "src" / "main.py"
        assert original_source.read_bytes() == b"print('hello')\n"

        replacement = upload_archive(
            client,
            workspace,
            make_zip([("src/main.py", b"replacement\n")]),
            workspace["access_token"],
        )
        assert replacement.status_code == 409
        assert original_source.read_bytes() == b"print('hello')\n"

        with Session(client.app.state.database_engine) as session:
            stored_snapshot = session.get(SourceSnapshot, UUID(result["snapshot_id"]))
            stored_credential = session.get(WorkspaceCredential, UUID(workspace["id"]))

        assert stored_snapshot is not None
        assert stored_snapshot.is_immutable is True
        assert stored_credential is not None
        assert stored_credential.token_hash != workspace["access_token"]
        assert result["project_inventory"]["detected_stacks"] == []
        assert result["project_inventory"]["unsupported"] is True


@pytest.mark.parametrize(
    ("manifest", "lockfile", "expected_stack", "expected_manager", "expected_command"),
    [
        ("pyproject.toml", "uv.lock", "python", "uv", "python -m pytest"),
        ("setup.py", "poetry.lock", "python", "poetry", "python -m pytest"),
        ("requirements.txt", "Pipfile", "python", "pipenv", "python -m pytest"),
        ("package.json", "pnpm-lock.yaml", "node", "pnpm", "pnpm test"),
    ],
)
def test_upload_detects_stack_package_manager_and_command_evidence(
    tmp_path,
    manifest: str,
    lockfile: str,
    expected_stack: str,
    expected_manager: str,
    expected_command: str,
) -> None:
    client = make_client(tmp_path)
    archive = make_zip([(manifest, b""), (lockfile, b"")])

    with client:
        workspace = create_workspace(client)
        response = upload_archive(client, workspace, archive, workspace["access_token"])

    assert response.status_code == 201
    inventory = response.json()["project_inventory"]
    assert inventory["detected_stacks"] == [expected_stack]
    assert inventory["package_managers"] == [expected_manager]
    suggestion = inventory["candidate_test_commands"][0]
    assert suggestion["command"] == expected_command
    assert suggestion["evidence"] == manifest
    assert suggestion["requires_confirmation"] == (expected_command != "python -m pytest")
    assert any(item["path"] == manifest for item in inventory["manifest_evidence"])
    assert any(item["path"] == lockfile for item in inventory["manifest_evidence"])


def test_run_intake_requires_uploaded_snapshot_and_workspace_token(tmp_path) -> None:
    client = make_client(tmp_path)

    with client:
        workspace = create_workspace(client)
        no_token = client.post(
            f"/api/workspaces/{workspace['id']}/runs",
            json={"issue_text": "The example crashes"},
        )
        no_snapshot = client.post(
            f"/api/workspaces/{workspace['id']}/runs",
            headers={"Authorization": f"Bearer {workspace['access_token']}"},
            json={"issue_text": "The example crashes"},
        )

    assert no_token.status_code == 401
    assert no_snapshot.status_code == 409
    assert no_snapshot.json()["detail"]["code"] == "source_snapshot_required"


def test_run_intake_persists_bounded_redacted_context(tmp_path) -> None:
    client = make_client(tmp_path, context_max_files=2, context_max_file_bytes=128)
    archive = make_zip(
        [
            ("pyproject.toml", b"[project]\n"),
            ("src/main.py", b'API_KEY="secret-value-should-not-leak"\nprint("broken")\n'),
            (".env", b"PASSWORD=private-environment-value\n"),
        ]
    )

    with client:
        workspace = create_workspace(client)
        upload = upload_archive(client, workspace, archive, workspace["access_token"])
        response = client.post(
            f"/api/workspaces/{workspace['id']}/runs",
            headers={"Authorization": f"Bearer {workspace['access_token']}"},
            json={
                "issue_text": "src/main.py crashes when invoked",
                "stack_trace": "Bearer super-secret-access-token",
                "test_name": "test_main",
                "reproduction_steps": "Run the command",
            },
        )
        assert upload.status_code == 201
        assert response.status_code == 201
        result = response.json()
        with Session(client.app.state.database_engine) as session:
            run = session.get(RepairRun, UUID(result["id"]))

    assert run is not None
    assert result["context_file_count"] == 2
    assert result["context_total_bytes"] <= 40_000
    serialized_context = str(run.context_bundle)
    assert "[REDACTED]" in serialized_context
    assert "secret-value-should-not-leak" not in serialized_context
    assert "super-secret-access-token" not in serialized_context
    assert "private-environment-value" not in serialized_context
    assert run.context_bundle is not None
    assert run.stack_trace == "[REDACTED]"
    assert run.context_bundle["trust_notice"]
    assert "src/main.py" in str(run.context_bundle["files"])


def test_run_context_respects_total_byte_budget(tmp_path) -> None:
    client = make_client(tmp_path, context_max_total_bytes=256)
    archive = make_zip([("main.py", b"print('hello')\n")])

    with client:
        workspace = create_workspace(client)
        upload = upload_archive(client, workspace, archive, workspace["access_token"])
        response = client.post(
            f"/api/workspaces/{workspace['id']}/runs",
            headers={"Authorization": f"Bearer {workspace['access_token']}"},
            json={"issue_text": "The failure is described here. " * 20},
        )

    assert upload.status_code == 201
    assert response.status_code == 201
    assert response.json()["context_total_bytes"] <= 256
    assert response.json()["context_truncated"] is True


def test_retry_limit_caps_a_request_at_three_attempts(tmp_path) -> None:
    client = make_client(tmp_path, ai_max_repair_attempts=3)
    archive = make_zip([("main.py", b"pass\n")])

    with client:
        workspace = create_workspace(client)
        upload = upload_archive(client, workspace, archive, workspace["access_token"])
        current_run = create_run(client, workspace)
        headers = {"Authorization": f"Bearer {workspace['access_token']}"}

        for expected_attempt in (2, 3):
            with Session(client.app.state.database_engine) as session:
                stored_run = session.get(RepairRun, UUID(current_run["id"]))
                assert stored_run is not None
                stored_run.status = "failed"
                session.add(stored_run)
                session.commit()

            retry = client.post(
                f"/api/workspaces/{workspace['id']}/runs/{current_run['id']}/retry",
                headers=headers,
            )
            assert retry.status_code == 201
            current_run = retry.json()
            assert current_run["attempt_number"] == expected_attempt

        with Session(client.app.state.database_engine) as session:
            stored_run = session.get(RepairRun, UUID(current_run["id"]))
            assert stored_run is not None
            stored_run.status = "failed"
            session.add(stored_run)
            session.commit()

        exceeded = client.post(
            f"/api/workspaces/{workspace['id']}/runs/{current_run['id']}/retry",
            headers=headers,
        )

    assert upload.status_code == 201
    assert exceeded.status_code == 409
    assert exceeded.json()["detail"]["code"] == "repair_attempt_limit_reached"


def test_concurrent_pipeline_starts_are_accepted_once(tmp_path) -> None:
    client = make_client(tmp_path)
    archive = make_zip([("main.py", b"pass\n")])

    with client:
        workspace = create_workspace(client)
        upload = upload_archive(client, workspace, archive, workspace["access_token"])
        run = create_run(client, workspace)
        headers = {"Authorization": f"Bearer {workspace['access_token']}"}
        endpoint = f"/api/workspaces/{workspace['id']}/runs/{run['id']}/pipeline"

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: client.post(endpoint, headers=headers), range(2)))

    assert upload.status_code == 201
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert [
        response.json()["detail"]["code"] for response in responses if response.status_code == 409
    ] == ["repair_run_already_started"]


def test_concurrent_retries_cannot_duplicate_attempt_numbers(tmp_path) -> None:
    client = make_client(tmp_path, ai_max_repair_attempts=3)
    archive = make_zip([("main.py", b"pass\n")])

    with client:
        workspace = create_workspace(client)
        upload = upload_archive(client, workspace, archive, workspace["access_token"])
        run = create_run(client, workspace)
        headers = {"Authorization": f"Bearer {workspace['access_token']}"}
        with Session(client.app.state.database_engine) as session:
            stored_run = session.get(RepairRun, UUID(run["id"]))
            assert stored_run is not None
            stored_run.status = "failed"
            session.add(stored_run)
            session.commit()

        endpoint = f"/api/workspaces/{workspace['id']}/runs/{run['id']}/retry"
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: client.post(endpoint, headers=headers), range(2)))

    assert upload.status_code == 201
    assert sum(response.status_code == 201 for response in responses) == 1


def test_non_allowlisted_test_command_requires_manifest_match_and_confirmation(
    tmp_path,
) -> None:
    client = make_client(tmp_path)
    archive = make_zip(
        [
            ("package.json", b'{"scripts":{"test":"node test.js"}}\n'),
            ("package-lock.json", b"{}\n"),
        ]
    )

    with client:
        workspace = create_workspace(client)
        upload = upload_archive(client, workspace, archive, workspace["access_token"])
        endpoint = f"/api/workspaces/{workspace['id']}/runs"
        headers = {"Authorization": f"Bearer {workspace['access_token']}"}
        unconfirmed = client.post(
            endpoint,
            headers=headers,
            json={
                "issue_text": "The test fails.",
                "test_command": "npm test",
                "test_command_evidence": "package.json",
            },
        )
        unsupported_command = client.post(
            endpoint,
            headers=headers,
            json={
                "issue_text": "The test fails.",
                "test_command": "node -e 'process.exit(1)'",
                "test_command_evidence": "package.json",
                "test_command_confirmed": True,
            },
        )
        confirmed = client.post(
            endpoint,
            headers=headers,
            json={
                "issue_text": "The test fails.",
                "test_command": "npm test",
                "test_command_evidence": "package.json",
                "test_command_confirmed": True,
            },
        )
        with Session(client.app.state.database_engine) as session:
            saved_run = session.get(RepairRun, UUID(confirmed.json()["id"]))
            assert saved_run is not None
            saved_command = (
                saved_run.test_command,
                saved_run.test_command_evidence,
                saved_run.test_command_confirmed,
            )
            saved_run.status = "failed"
            session.add(saved_run)
            session.commit()
        retry = client.post(
            f"{endpoint}/{confirmed.json()['id']}/retry",
            headers=headers,
        )
        with Session(client.app.state.database_engine) as session:
            retried_run = session.get(RepairRun, UUID(retry.json()["id"]))
            retried_command = (
                (
                    retried_run.test_command,
                    retried_run.test_command_evidence,
                    retried_run.test_command_confirmed,
                )
                if retried_run is not None
                else None
            )

    assert upload.status_code == 201
    assert unconfirmed.status_code == 409
    assert unconfirmed.json()["detail"]["code"] == "test_command_confirmation_required"
    assert unsupported_command.status_code == 422
    assert unsupported_command.json()["detail"]["code"] == "test_command_not_suggested"
    assert confirmed.status_code == 201
    assert saved_command == ("npm test", "package.json", True)
    assert retry.status_code == 201
    assert retried_command == ("npm test", "package.json", True)


def test_mock_pipeline_persists_all_labeled_stages_and_cannot_be_restarted(tmp_path) -> None:
    client = make_client(tmp_path)
    archive = make_zip([("pyproject.toml", b"[project]\n"), ("main.py", b"pass\n")])

    with client:
        workspace = create_workspace(client)
        upload = upload_archive(client, workspace, archive, workspace["access_token"])
        run = create_run(client, workspace)
        response = client.post(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/pipeline",
            headers={"Authorization": f"Bearer {workspace['access_token']}"},
        )
        blocked_approval = client.post(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/approve",
            headers={"Authorization": f"Bearer {workspace['access_token']}"},
        )
        repeat = client.post(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/pipeline",
            headers={"Authorization": f"Bearer {workspace['access_token']}"},
        )
        with Session(client.app.state.database_engine) as session:
            stored_run = session.get(RepairRun, UUID(run["id"]))
            stages = session.exec(
                select(PipelineStage).where(PipelineStage.run_id == UUID(run["id"]))
            ).all()

    assert upload.status_code == 201
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "awaiting_review"
    assert result["provider_mode"] == "mock"
    assert [stage["stage"] for stage in result["stages"]] == [
        "inspector",
        "analyst",
        "planner",
        "reviewer",
        "strategist",
    ]
    assert all(stage["status"] == "completed" for stage in result["stages"])
    assert all(stage["output"]["is_mock"] is True for stage in result["stages"])
    assert result["stages"][2]["output"]["unified_diff"] == ""
    assert result["stages"][3]["output"]["review_ready"] is False
    assert blocked_approval.status_code == 409
    assert blocked_approval.json()["detail"]["code"] == "validated_patch_required"
    assert repeat.status_code == 409
    assert stored_run is not None
    assert stored_run.status == "awaiting_review"
    assert len(stages) == 5


class InvalidInspectorProvider(DeterministicMockProvider):
    async def inspect(self, context: InspectorInput) -> InspectorOutput:
        return {"bug_category": "missing-fields"}  # type: ignore[return-value]


class UnavailableInspectorProvider(DeterministicMockProvider):
    async def inspect(self, context: InspectorInput) -> InspectorOutput:
        raise ProviderUnavailableError


class TimeoutInspectorProvider(DeterministicMockProvider):
    async def inspect(self, context: InspectorInput) -> InspectorOutput:
        await asyncio.sleep(1)
        return await super().inspect(context)


class InvalidReviewerProvider(DeterministicMockProvider):
    async def review(self, context: ReviewerInput) -> ReviewerOutput:
        return {"risk_flags": []}  # type: ignore[return-value]


_REVIEWABLE_DIFF = (
    "--- a/main.py\n+++ b/main.py\n@@ -1,2 +1,2 @@\n-value = 1\n+value = 2\n print(value)\n"
)


class ReviewableMockProvider(DeterministicMockProvider):
    async def plan(self, context: PlannerInput) -> PlannerOutput:
        return PlannerOutput(
            unified_diff=_REVIEWABLE_DIFF,
            test_plan=["python -m pytest"],
            provider="test_fixture",
            is_mock=False,
            disclaimer="Test-only review fixture.",
        )

    async def review(self, context: ReviewerInput) -> ReviewerOutput:
        return ReviewerOutput(
            risk_flags=[],
            review_ready=True,
            provider="test_fixture",
            is_mock=False,
            disclaimer="Test-only review fixture.",
        )


class MeteredNebiusProvider(ReviewableMockProvider):
    def __init__(self, unified_diff: str = _REVIEWABLE_DIFF) -> None:
        self.unified_diff = unified_diff
        self.calls: list[str] = []

    async def diagnose(self, context: AnalystInput):
        self.calls.append("diagnose")
        output = await super().diagnose(context)
        return output.model_copy(
            update={
                "provider": "nebius",
                "model": "catalog-test-model",
                "is_mock": False,
                "disclaimer": None,
                "request_attempts": [
                    ProviderRequestUsage(
                        attempt=1,
                        input_tokens=17,
                        output_tokens=9,
                        latency_ms=35,
                        request_status="succeeded",
                    )
                ],
            }
        )

    async def plan(self, context: PlannerInput) -> PlannerOutput:
        self.calls.append("plan")
        output = await super().plan(context)
        return output.model_copy(
            update={
                "unified_diff": self.unified_diff,
                "provider": "nebius",
                "model": "catalog-test-model",
                "is_mock": False,
                "disclaimer": None,
                "request_attempts": [
                    ProviderRequestUsage(
                        attempt=1,
                        input_tokens=27,
                        output_tokens=14,
                        latency_ms=45,
                        request_status="succeeded",
                    )
                ],
            }
        )

    async def review(self, context: ReviewerInput) -> ReviewerOutput:
        self.calls.append("review")
        return await super().review(context)


@pytest.mark.parametrize(
    ("provider", "settings", "expected_error"),
    [
        (InvalidInspectorProvider(), {}, "provider_schema_invalid"),
        (UnavailableInspectorProvider(), {}, "provider_unavailable"),
        (TimeoutInspectorProvider(), {"provider_timeout_seconds": 0.01}, "provider_timeout"),
    ],
)
def test_provider_failure_marks_stage_failed_without_persisting_output(
    tmp_path,
    provider,
    settings: dict[str, object],
    expected_error: str,
) -> None:
    client = make_client(tmp_path, provider=provider, **settings)
    archive = make_zip([("main.py", b"pass\n")])

    with client:
        workspace = create_workspace(client)
        upload = upload_archive(client, workspace, archive, workspace["access_token"])
        run = create_run(client, workspace)
        response = client.post(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/pipeline",
            headers={"Authorization": f"Bearer {workspace['access_token']}"},
        )
        with Session(client.app.state.database_engine) as session:
            stored_run = session.get(RepairRun, UUID(run["id"]))
            stage = session.exec(
                select(PipelineStage).where(PipelineStage.run_id == UUID(run["id"]))
            ).one()

    assert upload.status_code == 201
    assert response.status_code == 502
    assert response.json()["detail"]["code"] == expected_error
    assert stored_run is not None
    assert stored_run.status == "failed"
    assert stage.stage == "inspector"
    assert stage.status == "failed"
    assert stage.error_code == expected_error
    assert stage.output is None


def test_invalid_later_stage_does_not_run_following_stages(tmp_path) -> None:
    client = make_client(tmp_path, provider=InvalidReviewerProvider())
    archive = make_zip([("main.py", b"pass\n")])

    with client:
        workspace = create_workspace(client)
        upload = upload_archive(client, workspace, archive, workspace["access_token"])
        run = create_run(client, workspace)
        response = client.post(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/pipeline",
            headers={"Authorization": f"Bearer {workspace['access_token']}"},
        )
        with Session(client.app.state.database_engine) as session:
            stages = session.exec(
                select(PipelineStage).where(PipelineStage.run_id == UUID(run["id"]))
            ).all()

    assert upload.status_code == 201
    assert response.status_code == 502
    assert response.json()["detail"]["stage"] == "reviewer"
    assert [stage.stage for stage in stages] == [
        "inspector",
        "analyst",
        "planner",
        "reviewer",
    ]
    assert [stage.status for stage in stages] == [
        "completed",
        "completed",
        "completed",
        "failed",
    ]
    assert stages[-1].output is None


@pytest.mark.parametrize(
    ("diff", "expected_calls", "expected_risk"),
    [
        (_REVIEWABLE_DIFF, ["diagnose", "plan"], None),
        (
            "--- /dev/null\n+++ b/added.py\n@@ -0,0 +1 @@\n+value = 1\n",
            ["diagnose", "plan", "review"],
            "executable_or_config_added",
        ),
    ],
)
def test_nebius_pipeline_limits_calls_and_preserves_deterministic_risks(
    tmp_path,
    diff: str,
    expected_calls: list[str],
    expected_risk: str | None,
) -> None:
    provider = MeteredNebiusProvider(diff)
    client = make_client(
        tmp_path,
        provider=provider,
        ai_provider="nebius",
        nebius_api_key="test-key",
        nebius_model="catalog-test-model",
    )
    archive = make_zip([("main.py", b"value = 1\nprint(value)\n")])

    with client:
        workspace = create_workspace(client)
        upload = upload_archive(client, workspace, archive, workspace["access_token"])
        run = create_run(client, workspace)
        response = client.post(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/pipeline",
            headers={"Authorization": f"Bearer {workspace['access_token']}"},
        )
        with Session(client.app.state.database_engine) as session:
            usage = session.exec(
                select(AIUsageRecord).where(AIUsageRecord.run_id == UUID(run["id"]))
            ).all()
            reviewer_stage = session.exec(
                select(PipelineStage).where(
                    PipelineStage.run_id == UUID(run["id"]),
                    PipelineStage.stage == "reviewer",
                )
            ).one()

    assert upload.status_code == 201
    assert response.status_code == 200
    assert provider.calls == expected_calls
    assert len(usage) == 2
    assert {(item.provider, item.model) for item in usage} == {("nebius", "catalog-test-model")}
    assert {(item.input_tokens, item.output_tokens) for item in usage} == {(17, 9), (27, 14)}
    assert all(item.workspace_id == UUID(workspace["id"]) for item in usage)
    assert all(item.request_status == "succeeded" for item in usage)
    reviewer_output = reviewer_stage.output
    assert reviewer_output is not None
    if expected_risk is None:
        assert reviewer_output["risk_flags"] == []
    else:
        risk_flags = reviewer_output["risk_flags"]
        assert isinstance(risk_flags, list)
        assert expected_risk in [flag["category"] for flag in risk_flags]


def test_failed_nebius_request_usage_is_persisted(tmp_path) -> None:
    class FailedDiagnosisProvider(DeterministicMockProvider):
        async def diagnose(self, context: AnalystInput):
            raise ProviderUnavailableError(
                "provider_timeout",
                provider="nebius",
                model="catalog-test-model",
                request_attempts=[
                    ProviderRequestUsage(
                        attempt=1,
                        input_tokens=8,
                        output_tokens=None,
                        latency_ms=90000,
                        request_status="timed_out",
                    )
                ],
            )

    client = make_client(
        tmp_path,
        provider=FailedDiagnosisProvider(),
        ai_provider="nebius",
        nebius_api_key="test-key",
        nebius_model="catalog-test-model",
    )
    archive = make_zip([("main.py", b"pass\n")])

    with client:
        workspace = create_workspace(client)
        upload = upload_archive(client, workspace, archive, workspace["access_token"])
        run = create_run(client, workspace)
        response = client.post(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/pipeline",
            headers={"Authorization": f"Bearer {workspace['access_token']}"},
        )
        with Session(client.app.state.database_engine) as session:
            usage = session.exec(
                select(AIUsageRecord).where(AIUsageRecord.run_id == UUID(run["id"]))
            ).one()

    assert upload.status_code == 201
    assert response.status_code == 502
    assert response.json()["detail"]["code"] == "provider_timeout"
    assert usage.provider == "nebius"
    assert usage.model == "catalog-test-model"
    assert usage.input_tokens == 8
    assert usage.output_tokens is None
    assert usage.request_status == "timed_out"


def test_approved_patch_changes_only_the_working_copy(tmp_path) -> None:
    client = make_client(tmp_path, provider=ReviewableMockProvider())
    archive = make_zip([("main.py", b"value = 1\nprint(value)\n")])

    with client:
        workspace = create_workspace(client)
        upload = upload_archive(client, workspace, archive, workspace["access_token"])
        run = create_run(client, workspace)
        pipeline = client.post(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/pipeline",
            headers={"Authorization": f"Bearer {workspace['access_token']}"},
        )
        proposal_response = client.post(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/patch",
            headers={"Authorization": f"Bearer {workspace['access_token']}"},
            json={"unified_diff": _REVIEWABLE_DIFF},
        )
        proposal = proposal_response.json()
        approval = client.post(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/approve",
            headers={"Authorization": f"Bearer {workspace['access_token']}"},
        )
        patch_artifact = client.get(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/artifacts/patch.diff",
            headers={"Authorization": f"Bearer {workspace['access_token']}"},
        )
        with Session(client.app.state.database_engine) as session:
            approved_run = session.get(RepairRun, UUID(run["id"]))
            assert approved_run is not None
            approved_run.status = "needs_review"
            session.add(approved_run)
            session.commit()
        proof_card = client.get(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/proof-card",
            headers={"Authorization": f"Bearer {workspace['access_token']}"},
        )
        repaired_archive = client.get(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/artifacts/repaired.zip",
            headers={"Authorization": f"Bearer {workspace['access_token']}"},
        )
        with Session(client.app.state.database_engine) as session:
            stored_run = session.get(RepairRun, UUID(run["id"]))
            stored_patch = session.get(PatchProposal, UUID(proposal["id"]))
            review_event = session.exec(
                select(ReviewEvent).where(ReviewEvent.run_id == UUID(run["id"]))
            ).one()

    snapshot_root = tmp_path / "stored-workspaces" / workspace["id"] / upload.json()["snapshot_id"]
    working_copy_file = (
        tmp_path
        / "stored-workspaces"
        / workspace["id"]
        / "working-copies"
        / run["id"]
        / proposal["id"]
        / "main.py"
    )
    assert pipeline.status_code == 200
    assert proposal_response.status_code == 201
    assert proposal["changed_files"] == [
        {"path": "main.py", "action": "modified", "additions": 1, "deletions": 1}
    ]
    assert approval.status_code == 200
    assert patch_artifact.status_code == 200
    assert patch_artifact.text == _REVIEWABLE_DIFF
    assert proof_card.status_code == 200
    assert proof_card.json()["verdict"] == "NEEDS_REVIEW"
    assert repaired_archive.status_code == 200
    with zipfile.ZipFile(io.BytesIO(repaired_archive.content)) as repaired:
        assert repaired.read("main.py") == b"value = 2\nprint(value)\n"
    assert stored_run is not None and stored_run.status == "needs_review"
    assert stored_patch is not None and stored_patch.approval_status == "approved"
    assert review_event.action == "approved"
    assert (snapshot_root / "main.py").read_bytes() == b"value = 1\nprint(value)\n"
    assert working_copy_file.read_bytes() == b"value = 2\nprint(value)\n"


def test_rejected_patch_is_terminal_and_not_applied(tmp_path) -> None:
    client = make_client(tmp_path, provider=ReviewableMockProvider())
    archive = make_zip([("main.py", b"value = 1\nprint(value)\n")])

    with client:
        workspace = create_workspace(client)
        upload = upload_archive(client, workspace, archive, workspace["access_token"])
        run = create_run(client, workspace)
        pipeline = client.post(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/pipeline",
            headers={"Authorization": f"Bearer {workspace['access_token']}"},
        )
        proposal = client.post(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/patch",
            headers={"Authorization": f"Bearer {workspace['access_token']}"},
            json={"unified_diff": _REVIEWABLE_DIFF},
        ).json()
        rejection = client.post(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/reject",
            headers={"Authorization": f"Bearer {workspace['access_token']}"},
        )
        approval = client.post(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/approve",
            headers={"Authorization": f"Bearer {workspace['access_token']}"},
        )
        with Session(client.app.state.database_engine) as session:
            stored_run = session.get(RepairRun, UUID(run["id"]))
            stored_patch = session.get(PatchProposal, UUID(proposal["id"]))
            event = session.exec(
                select(ReviewEvent).where(ReviewEvent.run_id == UUID(run["id"]))
            ).one()

    assert upload.status_code == 201
    assert pipeline.status_code == 200
    assert rejection.status_code == 200
    assert approval.status_code == 409
    assert stored_run is not None and stored_run.status == "rejected"
    assert stored_patch is not None and stored_patch.approval_status == "rejected"
    assert event.action == "rejected"
    assert not (
        tmp_path / "stored-workspaces" / workspace["id"] / "working-copies" / run["id"]
    ).exists()


def test_proof_card_requires_workspace_access_and_is_persisted_once(tmp_path) -> None:
    client = make_client(tmp_path)
    archive = make_zip([("main.py", b"print('example')\n")])

    with client:
        workspace = create_workspace(client)
        upload = upload_archive(client, workspace, archive, workspace["access_token"])
        assert upload.status_code == 201
        run = create_run(client, workspace)
        with Session(client.app.state.database_engine) as session:
            stored_run = session.get(RepairRun, UUID(run["id"]))
            assert stored_run is not None
            stored_run.status = "failed"
            session.add(stored_run)
            session.add(
                TestExecution(
                    run_id=stored_run.id,
                    phase="baseline",
                    command="python -m pytest",
                    exit_code=1,
                    duration_ms=10,
                    output="Bearer abcdefghijklmnopqrstuvwxyz",
                )
            )
            session.commit()
        endpoint = f"/api/workspaces/{workspace['id']}/runs/{run['id']}/proof-card"

        unauthorized = client.get(endpoint)
        headers = {"Authorization": f"Bearer {workspace['access_token']}"}
        first = client.get(endpoint, headers=headers)
        second = client.get(endpoint, headers=headers)
        report_download = client.get(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/artifacts/report.json",
            headers=headers,
        )
        manifest_download = client.get(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/artifacts/manifest.json",
            headers=headers,
        )
        missing_log = client.get(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/artifacts/logs-targeted.txt",
            headers=headers,
        )
        redacted_log = client.get(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/artifacts/logs-baseline.txt",
            headers=headers,
        )
        history_before_retry = client.get(
            f"/api/workspaces/{workspace['id']}/runs",
            headers=headers,
        )
        retry = client.post(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/retry",
            headers=headers,
        )
        history_after_retry = client.get(
            f"/api/workspaces/{workspace['id']}/runs",
            headers=headers,
        )

        with Session(client.app.state.database_engine) as session:
            reports = session.exec(select(ProofReport)).all()
            old_run = session.get(RepairRun, UUID(run["id"]))
        workspace_details = client.get(
            f"/api/workspaces/{workspace['id']}",
            headers=headers,
        )

    assert unauthorized.status_code == 401
    assert first.status_code == 200
    assert workspace_details.status_code == 200
    assert workspace_details.json()["name"] == workspace["name"]
    assert workspace_details.json()["archive_sha256"] == upload.json()["archive_sha256"]
    assert first.json()["verdict"] == "NEEDS_REVIEW"
    assert "patch_not_approved" in first.json()["reasons"]
    assert first.json() == second.json()
    assert len(reports) == 1
    assert report_download.status_code == 200
    assert report_download.json() == first.json()
    assert manifest_download.status_code == 200
    assert manifest_download.json() == first.json()["evidence_manifest"]
    assert missing_log.status_code == 404
    assert redacted_log.status_code == 200
    assert "[REDACTED]" in redacted_log.text
    assert "abcdefghijklmnopqrstuvwxyz" not in redacted_log.text
    assert history_before_retry.json()[0]["proof_card_available"] is True
    assert history_before_retry.json()[0]["verdict"] == "NEEDS_REVIEW"
    assert retry.status_code == 201
    assert retry.json()["attempt_number"] == 2
    assert retry.json()["retry_of_run_id"] == run["id"]
    assert len(history_after_retry.json()) == 2
    assert old_run is not None and old_run.status == "failed"


def test_unsafe_patch_fails_run_without_persisting_patch_content(tmp_path) -> None:
    traversal_diff = "--- a/../outside.py\n+++ b/../outside.py\n@@ -1 +1 @@\n-old\n+new\n"

    class TraversalProvider(ReviewableMockProvider):
        async def plan(self, context: PlannerInput) -> PlannerOutput:
            return PlannerOutput(
                unified_diff=traversal_diff,
                test_plan=[],
                provider="test_fixture",
                is_mock=False,
                disclaimer="Test-only invalid patch fixture.",
            )

    client = make_client(tmp_path, provider=TraversalProvider())
    archive = make_zip([("main.py", b"original\n")])

    with client:
        workspace = create_workspace(client)
        upload = upload_archive(client, workspace, archive, workspace["access_token"])
        run = create_run(client, workspace)
        pipeline = client.post(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/pipeline",
            headers={"Authorization": f"Bearer {workspace['access_token']}"},
        )
        response = client.post(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/patch",
            headers={"Authorization": f"Bearer {workspace['access_token']}"},
            json={"unified_diff": traversal_diff},
        )
        with Session(client.app.state.database_engine) as session:
            stored_run = session.get(RepairRun, UUID(run["id"]))
            proposal = session.exec(
                select(PatchProposal).where(PatchProposal.run_id == UUID(run["id"]))
            ).one()

    assert upload.status_code == 201
    assert pipeline.status_code == 200
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "unsafe_patch_path"
    assert stored_run is not None and stored_run.status == "failed"
    assert proposal.unified_diff is None
    assert proposal.validation_status == "failed"


def test_patch_context_mismatch_fails_before_approval_or_source_mutation(tmp_path) -> None:
    client = make_client(tmp_path, provider=ReviewableMockProvider())
    archive = make_zip([("main.py", b"value = 9\nprint(value)\n")])

    with client:
        workspace = create_workspace(client)
        upload = upload_archive(client, workspace, archive, workspace["access_token"])
        run = create_run(client, workspace)
        pipeline = client.post(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/pipeline",
            headers={"Authorization": f"Bearer {workspace['access_token']}"},
        )
        response = client.post(
            f"/api/workspaces/{workspace['id']}/runs/{run['id']}/patch",
            headers={"Authorization": f"Bearer {workspace['access_token']}"},
            json={"unified_diff": _REVIEWABLE_DIFF},
        )
        with Session(client.app.state.database_engine) as session:
            stored_run = session.get(RepairRun, UUID(run["id"]))
            proposal = session.exec(
                select(PatchProposal).where(PatchProposal.run_id == UUID(run["id"]))
            ).one()

    snapshot_file = (
        tmp_path / "stored-workspaces" / workspace["id"] / upload.json()["snapshot_id"] / "main.py"
    )
    assert pipeline.status_code == 200
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "patch_context_mismatch"
    assert stored_run is not None and stored_run.status == "failed"
    assert proposal.unified_diff is None
    assert snapshot_file.read_bytes() == b"value = 9\nprint(value)\n"


def test_patch_risk_analysis_flags_dependencies_broad_edits_and_script_additions() -> None:
    diff = (
        "--- a/requirements.txt\n"
        "+++ b/requirements.txt\n"
        "@@ -1 +1,2 @@\n"
        "-pytest\n"
        "+pytest\n"
        "+requests\n"
        "--- /dev/null\n"
        "+++ b/run.sh\n"
        "@@ -0,0 +1 @@\n"
        "+echo unsafe\n"
    )

    parsed = validate_patch(
        diff,
        {"requirements.txt": 7},
        max_files=1,
        max_path_depth=20,
    )

    assert {flag.category for flag in parsed.risk_flags} == {
        "broad_edit",
        "dependency_change",
        "executable_or_config_added",
    }


def test_git_diff_metadata_must_match_unified_file_headers() -> None:
    diff = (
        "diff --git a/main.py b/other.py\n"
        "index 1111111..2222222 100644\n"
        "--- a/main.py\n"
        "+++ b/main.py\n"
        "@@ -1 +1 @@\n"
        "-old\n"
        "+new\n"
    )

    with pytest.raises(PatchValidationError) as error:
        validate_patch(diff, {"main.py": 4}, max_files=10, max_path_depth=20)

    assert error.value.code == "invalid_diff_header"


@pytest.mark.parametrize(
    ("diff", "manifest", "expected_code"),
    [
        ("GIT binary patch\n", {}, "binary_patch_rejected"),
        (
            '--- /dev/null\n+++ b/main.py\n@@ -0,0 +1 @@\n+API_KEY="secret-value"\n',
            {},
            "patch_contains_secret",
        ),
        (
            "--- /dev/null\n+++ b/main.py\n@@ -0,0 +1 @@\n+print(1)\n",
            {"Main.py": 8},
            "patch_target_already_exists",
        ),
        (
            "--- /dev/null\n+++ b/program.exe\n@@ -0,0 +1 @@\n+data\n",
            {},
            "unsupported_patch_file_type",
        ),
    ],
)
def test_patch_validation_rejects_binary_secrets_case_aliases_and_unknown_types(
    diff: str,
    manifest: dict[str, int],
    expected_code: str,
) -> None:
    with pytest.raises(PatchValidationError) as error:
        validate_patch(diff, manifest, max_files=10, max_path_depth=20)

    assert error.value.code == expected_code


@pytest.mark.parametrize("operation", ["update", "delete"])
def test_snapshot_metadata_is_immutable_in_database(tmp_path, operation: str) -> None:
    client = make_client(tmp_path)
    archive = make_zip([("source.txt", b"original")])

    with client:
        workspace = create_workspace(client)
        response = upload_archive(client, workspace, archive, workspace["access_token"])
        snapshot_id = UUID(response.json()["snapshot_id"])
        with Session(client.app.state.database_engine) as session:
            snapshot = session.get(SourceSnapshot, snapshot_id)
            assert snapshot is not None
            if operation == "update":
                snapshot.file_count = 42
            else:
                session.delete(snapshot)
            with pytest.raises(IntegrityError):
                session.commit()


def test_upload_requires_workspace_scoped_bearer_token(tmp_path) -> None:
    client = make_client(tmp_path)
    archive = make_zip([("file.txt", b"content")])

    with client:
        first_workspace = create_workspace(client)
        other_workspace = create_workspace(client)
        missing_token = upload_archive(client, first_workspace, archive)
        invalid_token = upload_archive(client, first_workspace, archive, "not-the-token")
        other_workspace_token = upload_archive(
            client,
            other_workspace,
            archive,
            first_workspace["access_token"],
        )

    assert missing_token.status_code == 401
    assert missing_token.json()["detail"]["code"] == "workspace_authorization_required"
    assert invalid_token.status_code == 404
    assert invalid_token.json()["detail"]["code"] == "workspace_not_found"
    assert other_workspace_token.status_code == 404
    assert other_workspace_token.json()["detail"]["code"] == "workspace_not_found"


def test_upload_rejects_non_zip_with_structured_error(tmp_path) -> None:
    client = make_client(tmp_path)

    with client:
        workspace = create_workspace(client)
        response = upload_archive(client, workspace, b"not a zip", workspace["access_token"])

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_zip"


@pytest.mark.parametrize(
    "filename, content",
    [
        ("../escaped.txt", b"outside"),
        ("/absolute.txt", b"outside"),
        ("C:/drive.txt", b"outside"),
        ("bad?.txt", b"invalid"),
        ("CON.txt", b"reserved"),
    ],
)
def test_upload_rejects_unsafe_paths_without_writing_outside_workspace(
    tmp_path,
    filename: str,
    content: bytes,
) -> None:
    client = make_client(tmp_path)

    with client:
        workspace = create_workspace(client)
        response = upload_archive(
            client,
            workspace,
            make_zip([(filename, content)]),
            workspace["access_token"],
        )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "unsafe_archive"
    assert not (tmp_path / "escaped.txt").exists()
    assert list((tmp_path / "stored-workspaces").iterdir()) == []


@pytest.mark.parametrize(
    "file_type",
    [stat.S_IFLNK, stat.S_IFCHR, stat.S_IFBLK, stat.S_IFIFO, stat.S_IFSOCK],
)
def test_upload_rejects_links_and_special_file_entries(tmp_path, file_type: int) -> None:
    special_entry = zipfile.ZipInfo("special")
    special_entry.create_system = 3
    special_entry.external_attr = (file_type | 0o777) << 16
    client = make_client(tmp_path)

    with client:
        workspace = create_workspace(client)
        response = upload_archive(
            client,
            workspace,
            make_zip([(special_entry, b"not a regular file")]),
            workspace["access_token"],
        )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "unsafe_archive"


def test_upload_enforces_compressed_size_limit_before_zip_parsing(tmp_path) -> None:
    client = make_client(tmp_path, max_upload_mb=1)

    with client:
        workspace = create_workspace(client)
        response = upload_archive(
            client,
            workspace,
            b"x" * (1024 * 1024 + 1),
            workspace["access_token"],
        )

    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "compressed_size_limit_exceeded"


def test_upload_enforces_expanded_size_limit(tmp_path) -> None:
    client = make_client(tmp_path, max_expanded_mb=1)
    oversized_content = os.urandom(1024 * 1024 + 1)

    with client:
        workspace = create_workspace(client)
        response = upload_archive(
            client,
            workspace,
            make_zip([("large.bin", oversized_content)], compression=zipfile.ZIP_STORED),
            workspace["access_token"],
        )

    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "expanded_size_limit_exceeded"


def test_upload_enforces_file_count_and_path_depth_limits(tmp_path) -> None:
    client = make_client(tmp_path, max_files=1, max_path_depth=2)

    with client:
        workspace = create_workspace(client)
        too_many_files = upload_archive(
            client,
            workspace,
            make_zip([("one.txt", b"1"), ("two.txt", b"2")]),
            workspace["access_token"],
        )
        too_deep = upload_archive(
            client,
            workspace,
            make_zip([("one/two/three.txt", b"3")]),
            workspace["access_token"],
        )

    assert too_many_files.status_code == 413
    assert too_many_files.json()["detail"]["code"] == "file_count_limit_exceeded"
    assert too_deep.status_code == 413
    assert too_deep.json()["detail"]["code"] == "path_depth_limit_exceeded"


def test_upload_rejects_excessive_compression_ratio(tmp_path) -> None:
    client = make_client(tmp_path, max_compression_ratio=10)

    with client:
        workspace = create_workspace(client)
        response = upload_archive(
            client,
            workspace,
            make_zip([("repetitive.txt", b"a" * 100_000)]),
            workspace["access_token"],
        )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "unsafe_archive"
