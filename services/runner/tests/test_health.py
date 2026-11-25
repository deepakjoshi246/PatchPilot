from fastapi.testclient import TestClient

from runner.main import app


def test_runner_health_does_not_claim_execution_is_enabled() -> None:
    response = TestClient(app).get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "execution_enabled": False,
        "detail": "isolated execution is unavailable; host execution fallback is disabled",
    }
