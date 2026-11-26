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
        "patchproposal",
        "reviewevent",
        "testexecution",
        "proofreport",
    } <= table_names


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
