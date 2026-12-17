import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from ipaddress import ip_network
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, func, select
from sqlalchemy.schema import CreateSchema, DropSchema
from sqlalchemy.orm import sessionmaker

from app import demo_sessions
from app.config import settings
from app.db import Base, get_db
from app.demo_models import DemoCheckIn, DemoIP, DemoMember, DemoSession
from app.main import app
from conftest import TestingSession

ORIGIN = "https://demo.example.org"
BASE = "/api/demo"
HEADERS = {"Origin": ORIGIN}
MEMBER = {"full_name": "Fictional Guest", "plan_id": 1}


@pytest.fixture
def enable_demo(monkeypatch):
    monkeypatch.setattr(settings, "demo_enabled", True)
    monkeypatch.setattr(settings, "demo_origin", ORIGIN)
    monkeypatch.setattr(settings, "demo_ip_secret", SecretStr("test-secret-of-sufficient-length-1234"))
    monkeypatch.setattr(settings, "staff_password", SecretStr("staff-test-password"))


@pytest.fixture
def guest(client, enable_demo):
    # Enable after the SQLite fixture's lifespan starts so its periodic cleanup
    # does not target the application's separate development database.
    isolated = TestClient(app, base_url=ORIGIN, client=("192.0.2.10", 1234))
    try:
        yield isolated
    finally:
        isolated.close()


def open_demo(client):
    result = client.post(BASE + "/session", headers=HEADERS)
    assert result.status_code == 200, result.text
    return result


def create_member(client, data=MEMBER):
    return client.post(BASE + "/members", json=data, headers=HEADERS)


def test_session_cookie_persists_and_is_secure(guest):
    assert not guest.get(BASE + "/session").json()["active"]
    response = open_demo(guest)
    cookie = response.headers["Set-Cookie"]
    for attribute in ("__Host-ironpulse-demo=", "HttpOnly", "Secure", "SameSite=strict", "Path=/"):
        assert attribute in cookie
    assert "Domain=" not in cookie
    assert response.headers["Cache-Control"] == "no-store"
    initial = response.json()
    assert initial["remaining"] == 3 and initial["expires_at"]
    assert guest.get(BASE + "/session").json() == initial
    assert open_demo(guest).json() == initial
    assert len(guest.get(BASE + "/members").json()) == 1
    assert guest.get("/api/members").status_code == 401


def test_three_combined_actions_and_unlimited_browsing(guest):
    open_demo(guest)
    created = create_member(guest)
    assert created.status_code == 201 and created.json()["session"]["remaining"] == 2
    member_id = created.json()["record"]["id"]
    edited = guest.put(f"{BASE}/members/{member_id}", json=MEMBER | {"full_name": "Sample Edit"}, headers=HEADERS)
    assert edited.status_code == 200 and edited.json()["session"]["remaining"] == 1
    checkin = guest.post(BASE + "/checkins", json={"member_id": member_id}, headers=HEADERS)
    assert checkin.status_code == 201 and checkin.json()["session"]["remaining"] == 0
    denied = create_member(guest)
    assert denied.status_code == 429 and int(denied.headers["Retry-After"]) > 0
    for path in ("members", "plans", "trainers", "dashboard/stats", "checkins"):
        assert guest.get(f"{BASE}/{path}").status_code == 200


def test_failed_mutations_and_cross_origin_do_not_consume_quota(guest):
    open_demo(guest)
    assert create_member(guest, MEMBER | {"plan_id": 987}).status_code == 422
    assert create_member(guest, MEMBER | {"email": "private@example.org"}).status_code == 422
    assert guest.post(BASE + "/members", json=MEMBER).status_code == 403
    assert guest.post(BASE + "/members", json=MEMBER, headers={"Origin": "https://other.example.org"}).status_code == 403
    assert guest.post(BASE + "/checkins", json={"member_id": 999}, headers=HEADERS).status_code == 404
    assert guest.get(BASE + "/session").json()["remaining"] == 3
    assert create_member(guest).status_code == 201


def test_cookie_removal_and_forged_forwarded_headers_cannot_reset_ip_quota(guest):
    open_demo(guest)
    for _ in range(3):
        assert create_member(guest).status_code == 201
    guest.cookies.clear()
    guest.headers.update({"X-Forwarded-For": "203.0.113.77", "X-IronPulse-Client-IP": "203.0.113.77"})
    assert open_demo(guest).json()["remaining"] == 0
    assert create_member(guest).status_code == 429


def test_session_creation_and_browsing_rate_limits(guest, monkeypatch):
    for _ in range(demo_sessions.START_LIMIT):
        open_demo(guest)
        guest.cookies.clear()
    denied = guest.post(BASE + "/session", headers=HEADERS)
    assert denied.status_code == 429 and denied.headers["Retry-After"]
    monkeypatch.setattr(demo_sessions, "REQUESTS_PER_MINUTE", 10)
    for _ in range(15):
        response = guest.get(BASE + "/session")
        if response.status_code == 429:
            break
    assert response.status_code == 429 and response.headers["Retry-After"]


def test_trusted_proxy_accepts_only_single_sanitized_address(guest, monkeypatch):
    monkeypatch.setattr(settings, "demo_trusted_proxies", [ip_network("192.0.2.10/32")])
    assert guest.get(BASE + "/session").status_code == 403
    assert guest.get(BASE + "/session", headers={"X-IronPulse-Client-IP": "203.0.113.1, 203.0.113.2"}).status_code == 403
    guest.headers["X-IronPulse-Client-IP"] = "203.0.113.1"
    assert open_demo(guest).json()["active"]
    guest.headers["X-IronPulse-Client-IP"] = "203.0.113.2"
    assert guest.get(BASE + "/members").status_code == 401
    with closing(TestClient(app, base_url=ORIGIN, client=("192.0.2.99", 1234))) as stranger:
        assert stranger.get(BASE + "/session", headers={"X-IronPulse-Client-IP": "203.0.113.1"}).status_code == 403


def test_isolation_from_other_guests_and_staff(guest):
    open_demo(guest)
    first = create_member(guest).json()["record"]
    auth = ("staff", "staff-test-password")
    staff_plan = guest.post("/api/plans", auth=auth, json={"name": "Private Plan", "duration_months": 1, "price": 1})
    assert staff_plan.status_code == 201
    staff_member = guest.post("/api/members", auth=auth, json={
        "full_name": "Private Staff Record", "email": "staff-private@example.com", "plan_id": staff_plan.json()["id"],
    })
    assert staff_member.status_code == 201
    # The staff ID can collide numerically with a guest ID. Its data must never appear.
    private_id = staff_member.json()["id"]
    assert "Private" not in guest.get(BASE + "/members").text
    assert "Private" not in guest.get(BASE + "/plans").text
    assert "Fictional Guest" not in guest.get("/api/members", auth=auth).text
    with closing(TestClient(app, base_url=ORIGIN, client=("192.0.2.20", 1234))) as other:
        open_demo(other)
        for member_id in [first["id"], private_id]:
            assert other.get(f"{BASE}/members/{member_id}").status_code == 404
            assert other.put(f"{BASE}/members/{member_id}", json=MEMBER, headers=HEADERS).status_code == 404
            assert other.post(BASE + "/checkins", json={"member_id": member_id}, headers=HEADERS).status_code == 404
        assert other.get(BASE + "/checkins").json() == []
        assert other.get(BASE + "/session").json()["remaining"] == 3


@pytest.mark.parametrize("method,path", [
    ("DELETE", "/members/1"), ("POST", "/members/1/renew"),
    ("POST", "/plans"), ("PUT", "/plans/1"), ("DELETE", "/plans/1"),
    ("POST", "/trainers"), ("PUT", "/trainers/1"), ("DELETE", "/trainers/1"),
    ("DELETE", "/checkins/1"),
])
def test_restricted_guest_actions_are_rejected(guest, method, path):
    open_demo(guest)
    assert guest.request(method, BASE + path, headers=HEADERS, json={}).status_code in (404, 405)
    assert guest.get(BASE + "/session").json()["remaining"] == 3


def test_expiration_cascades_and_preserves_rolling_quota(guest, monkeypatch):
    now = demo_sessions.now_seconds()
    monkeypatch.setattr(demo_sessions, "now_seconds", lambda: now)
    monkeypatch.setattr(settings, "demo_session_ttl_seconds", 30)
    open_demo(guest)
    member = create_member(guest).json()["record"]
    assert guest.post(BASE + "/checkins", headers=HEADERS, json={"member_id": member["id"]}).status_code == 201
    now += 31
    assert guest.get(BASE + "/members").status_code == 401
    with TestingSession() as db:
        demo_sessions.cleanup_expired(db)
        for model in (DemoSession, DemoMember, DemoCheckIn):
            assert db.scalar(select(func.count()).select_from(model)) == 0
        assert db.scalar(select(func.count()).select_from(DemoIP)) == 1
    assert open_demo(guest).json()["remaining"] == 1
    now += 3601
    with TestingSession() as db:
        demo_sessions.cleanup_expired(db)
        assert db.scalar(select(func.count()).select_from(DemoIP)) == 0


def test_demo_disabled_preserves_staff_paths(client):
    assert client.get(BASE + "/session").status_code == 404
    assert client.get("/api/members").status_code == 200


@pytest.fixture
def postgres_guest_db(enable_demo):
    dsn = os.getenv("DEMO_TEST_POSTGRES_URL")
    if not dsn:
        pytest.skip("Set DEMO_TEST_POSTGRES_URL to a disposable PostgreSQL database.")
    engine = create_engine(dsn)
    assert engine.dialect.name == "postgresql"
    schema = "guest_test_" + uuid4().hex
    with engine.begin() as connection:
        connection.execute(CreateSchema(schema))
    guest_engine = engine.execution_options(schema_translate_map={None: schema})
    Base.metadata.create_all(guest_engine)
    sessions = sessionmaker(guest_engine)

    def override_db():
        with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    try:
        yield sessions
    finally:
        app.dependency_overrides.pop(get_db, None)
        with engine.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        engine.dispose()


def test_concurrent_postgresql_transactions_share_ip_quota(postgres_guest_db):
    count = 8
    barrier = Barrier(count)
    first = TestClient(app, base_url=ORIGIN, client=("192.0.2.44", 1234))
    second = TestClient(app, base_url=ORIGIN, client=("192.0.2.44", 1235))
    clients = [first, second]
    try:
        for client in clients:
            open_demo(client)

        def attempt(index):
            barrier.wait(timeout=15)
            return create_member(clients[index % 2], MEMBER | {"full_name": f"Concurrent Sample {index}"}).status_code

        with ThreadPoolExecutor(max_workers=count) as executor:
            results = list(executor.map(attempt, range(count)))
        assert results.count(201) == 3 and results.count(429) == 5, results
        with postgres_guest_db() as db:
            assert db.scalar(select(func.count()).select_from(DemoMember)) == 5  # 2 seeds + 3 successful writes
            assert len(db.scalars(select(DemoIP)).one().actions) == 3
    finally:
        for client in clients:
            client.close()
