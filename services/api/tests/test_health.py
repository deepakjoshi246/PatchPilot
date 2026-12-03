import io
import zipfile

from fastapi.testclient import TestClient
from sqlalchemy import inspect

from patchpilot_api.config import Settings
from patchpilot_api.db import create_database_engine, create_database_tables
from patchpilot_api.main import create_app


def test_health_reports_database_readiness(tmp_path) -> None:
    database_path = (tmp_path / "health.db").as_posix()
    app = create_app(Settings(database_url=f"sqlite:///{database_path}"))

    with TestClient(app) as client:
        response = client.get("/api/health")
        table_names = set(inspect(app.state.database_engine).get_table_names())

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}
    assert {
        "workspace",
        "repairrun",
        "workspacecredential",
        "sourcesnapshot",
        "pipelinestage",
        "aiusagerecord",
        "patchproposal",
        "reviewevent",
        "testexecution",
        "proofreport",
    } <= table_names


def test_ai_settings_load_provider_and_limits_from_environment(monkeypatch) -> None:
    monkeypatch.setenv("AI_PROVIDER", "nebius")
    monkeypatch.setenv("NEBIUS_API_KEY", "test-provider-key")
    monkeypatch.setenv("NEBIUS_MODEL", "model-from-catalog")
    monkeypatch.setenv("AI_TIMEOUT_SECONDS", "90")
    monkeypatch.setenv("AI_MAX_RETRIES", "2")
    monkeypatch.setenv("AI_MAX_OUTPUT_TOKENS", "4096")
    monkeypatch.setenv("AI_MAX_REPAIR_ATTEMPTS", "3")
    monkeypatch.setenv("AI_ENABLE_REVIEW", "true")
    monkeypatch.setenv("AI_MOCK_MODE", "false")

    settings = Settings(_env_file=None)

    assert settings.provider_mode == "nebius"
    assert settings.nebius_api_key.get_secret_value() == "test-provider-key"
    assert settings.nebius_model == "model-from-catalog"
    assert settings.ai_timeout_seconds == 90
    assert settings.ai_max_retries == 2
    assert settings.ai_max_output_tokens == 4096
    assert settings.ai_max_repair_attempts == 3
    assert settings.ai_enable_review is True
    assert settings.provider_stage_timeout_seconds == 2 * (90 * 3 + 0.75) + 1


def test_ai_mock_mode_overrides_configured_provider(monkeypatch) -> None:
    monkeypatch.setenv("AI_PROVIDER", "nebius")
    monkeypatch.setenv("AI_MOCK_MODE", "true")

    assert Settings(_env_file=None).provider_mode == "mock"


def test_demo_fixture_download_is_a_valid_zip(tmp_path) -> None:
    database_path = (tmp_path / "demo.db").as_posix()
    app = create_app(Settings(database_url=f"sqlite:///{database_path}"))

    with TestClient(app) as client:
        response = client.get("/api/demo/fixture.zip")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        names = set(archive.namelist())
    assert {"app.py", "test_app.py", "patch.diff", "repair.py"} <= names


def test_mutating_api_requests_are_rate_limited(tmp_path) -> None:
    database_path = (tmp_path / "rate-limit.db").as_posix()
    app = create_app(
        Settings(
            database_url=f"sqlite:///{database_path}",
            api_rate_limit_per_minute=1,
        )
    )

    with TestClient(app) as client:
        first = client.post("/api/workspaces", json={"name": "first"})
        second = client.post("/api/workspaces", json={"name": "second"})

    assert first.status_code == 201
    assert second.status_code == 429
    assert second.json()["detail"]["code"] == "api_rate_limit_exceeded"
    assert second.headers["retry-after"] == "60"


def test_existing_database_gets_phase_3b_columns(tmp_path) -> None:
    database_path = (tmp_path / "existing.db").as_posix()
    engine = create_database_engine(Settings(database_url=f"sqlite:///{database_path}"))
    with engine.begin() as connection:
        connection.exec_driver_sql(
            """
            CREATE TABLE workspace (
                id CHAR(32) PRIMARY KEY,
                name VARCHAR NOT NULL,
                source_type VARCHAR NOT NULL,
                created_at DATETIME NOT NULL,
                status VARCHAR NOT NULL
            )
            """
        )
        connection.exec_driver_sql(
            """
            CREATE TABLE repairrun (
                id CHAR(32) PRIMARY KEY,
                workspace_id CHAR(32) NOT NULL REFERENCES workspace(id),
                issue_text VARCHAR NOT NULL,
                created_at DATETIME NOT NULL,
                status VARCHAR NOT NULL
            )
            """
        )

    create_database_tables(engine)
    workspace_columns = {column["name"] for column in inspect(engine).get_columns("workspace")}
    repair_run_columns = {column["name"] for column in inspect(engine).get_columns("repairrun")}
    engine.dispose()

    assert "project_metadata" in workspace_columns
    assert {
        "stack_trace",
        "test_name",
        "test_command",
        "test_command_evidence",
        "test_command_confirmed",
        "reproduction_steps",
        "context_bundle",
        "provider_mode",
        "retry_of_run_id",
        "attempt_number",
    } <= repair_run_columns
