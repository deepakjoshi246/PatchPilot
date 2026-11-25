from fastapi.testclient import TestClient
from sqlalchemy import inspect

from patchpilot_api.config import Settings
from patchpilot_api.main import create_app


def test_health_reports_database_readiness(tmp_path) -> None:
    database_path = (tmp_path / "health.db").as_posix()
    app = create_app(Settings(database_url=f"sqlite:///{database_path}"))

    with TestClient(app) as client:
        response = client.get("/api/health")
        table_names = set(inspect(app.state.database_engine).get_table_names())

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}
    assert {"workspace", "repairrun", "workspacecredential", "sourcesnapshot"} <= table_names
