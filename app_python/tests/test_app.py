"""Tests for the DevOps Info Service (Lab 3)."""
import pytest

from app import app


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as client:
        yield client


def test_index_returns_full_info(client):
    response = client.get("/")

    assert response.status_code == 200
    assert response.is_json
    body = response.get_json()
    for key in ("service", "system", "runtime", "request", "endpoints"):
        assert key in body
    assert body["service"]["framework"] == "Flask"
    assert isinstance(body["runtime"]["uptime_seconds"], int)
    paths = {endpoint["path"] for endpoint in body["endpoints"]}
    assert {"/", "/health"} <= paths


def test_health_reports_healthy(client):
    response = client.get("/health")

    assert response.status_code == 200
    body = response.get_json()
    assert body["status"] == "healthy"
    assert isinstance(body["uptime_seconds"], int)
    assert "timestamp" in body


def test_unknown_route_returns_json_404(client):
    response = client.get("/definitely-not-a-route")

    assert response.status_code == 404
    assert response.is_json
    assert response.get_json()["error"] == "Not Found"