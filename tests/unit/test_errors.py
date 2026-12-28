"""The API reports every kind of error in one format: {"error": {code, message, details}}."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.errors import AppError, register_exception_handlers
from app.main import create_app
from tests.helpers import make_settings


class _ConflictError(AppError):
    status_code = 409
    code = "conflict"


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/app-error")
    def app_error() -> None:
        raise _ConflictError("Already sent", details=[{"line": 502}])

    @app.get("/crash")
    def crash() -> None:
        raise RuntimeError("secret internals: token=abc")

    @app.get("/items/{item_id}")
    def item(item_id: int) -> dict[str, int]:
        return {"id": item_id}

    # raise_server_exceptions=False: get the 500 response instead of the exception in the test.
    return TestClient(app, raise_server_exceptions=False)


def test_app_error_uses_its_status_code_and_details(client: TestClient) -> None:
    response = client.get("/app-error")

    assert response.status_code == 409
    assert response.json() == {
        "error": {"code": "conflict", "message": "Already sent", "details": [{"line": 502}]}
    }


def test_unexpected_error_hides_internals(client: TestClient) -> None:
    response = client.get("/crash")

    assert response.status_code == 500
    assert response.json() == {
        "error": {"code": "internal_error", "message": "Internal server error", "details": []}
    }
    assert "token" not in response.text


def test_unknown_route_returns_not_found(client: TestClient) -> None:
    response = client.get("/missing")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_validation_error_lists_locations_without_echoing_input(client: TestClient) -> None:
    response = client.get("/items/not-a-number")

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert error["details"][0]["location"] == ["path", "item_id"]
    assert "not-a-number" not in response.text


def test_openapi_documents_our_error_format_instead_of_fastapis() -> None:
    schema = create_app(make_settings()).openapi()

    assert "HTTPValidationError" not in schema["components"]["schemas"]
    errors = {
        status: response
        for status, response in schema["paths"]["/invoices/send"]["post"]["responses"].items()
        if status != "200"
    }
    assert set(errors) == {"400", "409", "422", "500", "502", "503"}
    for response in errors.values():
        ref = response["content"]["application/json"]["schema"]["$ref"]
        assert ref == "#/components/schemas/ErrorResponse"
    assert "missing_mappings" in errors["422"]["description"]
