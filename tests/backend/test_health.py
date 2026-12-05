"""Tests for the FastAPI health-check endpoint."""

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_check_returns_ok() -> None:
    """GET /api/health returns 200 OK with expected service metadata."""
    response = client.get("/api/health")
    assert response.status_code == 200

    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["service"] == "AgentFlow API"
    assert payload["version"] == "0.1.0"
    assert "environment" in payload
    assert "timestamp" in payload
