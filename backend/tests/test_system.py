from pydantic import SecretStr

from app.config import settings


def test_staff_access(client, monkeypatch):
    monkeypatch.setattr(settings, "staff_password", SecretStr("test-only"))
    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 200
    for path in ("members", "plans", "trainers", "checkins", "dashboard/stats"):
        response = client.get(f"/api/{path}")
        assert response.status_code == 401
        assert response.headers["www-authenticate"].startswith("Basic")
    assert client.delete("/api/members/1", auth=("staff", "wrong")).status_code == 401
    client.auth = ("staff", "test-only")
    assert client.get("/api/members").status_code == 200
    assert client.delete("/api/members/1", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post("/api/plans", json={"name": "Test", "duration_months": 1, "price": 1}).status_code == 201


def test_health_returns_up(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "UP"}


def test_ready_checks_database(client):
    response = client.get("/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "READY"}


def test_root_describes_service(client):
    body = client.get("/").json()
    assert body["service"] == "IronPulse Gym API"
    assert body["docs"] == "/docs"


def test_metrics_exposes_prometheus_format(client):
    client.get("/api/plans")
    response = client.get("/metrics")
    assert response.status_code == 200
    assert "http_requests_total" in response.text
    assert "gym_checkins_total" in response.text
