from fastapi.testclient import TestClient

from app.main import create_app
from tests.helpers import make_settings


def test_health_reports_ok_when_database_is_reachable(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_health_reports_503_when_database_is_down() -> None:
    # Nothing listens on port 1: the connection is refused immediately.
    settings = make_settings(
        database_url="postgresql+psycopg://user:pass@127.0.0.1:1/none",
        database_connect_timeout_seconds=1,
    )
    with TestClient(create_app(settings)) as client:
        response = client.get("/health")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"
