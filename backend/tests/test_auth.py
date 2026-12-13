from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.core.config import get_auth_config
from app.db.session import get_db
from app.main import app
from app.models.tables import Base, User

CREDENTIALS = {"username": "admin", "password": "example-password"}


@pytest.fixture
def auth_db(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'auth.db'}")
    Base.metadata.create_all(engine)

    def override_db():
        with Session(engine) as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, override_db)
    try:
        with TestClient(app) as client:
            yield client, engine
    finally:
        engine.dispose()


def test_registration_hashes_password_and_rejects_wrong_key_and_duplicate(auth_db, registration_key, caplog):
    client, engine = auth_db
    rejected = client.post("/auth/register", json=CREDENTIALS | {"registration_key": "wrong-key"})
    assert rejected.status_code == 403
    with Session(engine) as db:
        assert db.scalars(select(User)).all() == []

    payload = CREDENTIALS | {"registration_key": registration_key, "username": "  admin  ", "email": "admin@example.com"}
    registered = client.post("/auth/register", json=payload)
    assert registered.status_code == 201
    assert registered.json() == {"username": "admin"}
    duplicate = client.post("/auth/register", json=payload | {"password": "other-password"})
    assert duplicate.status_code == 409
    with Session(engine) as db:
        user = db.scalars(select(User)).one()
        assert user.username == "admin"
        assert user.email == "admin@example.com"
        assert user.password_hash != CREDENTIALS["password"]
        assert user.password_hash.startswith("$argon2id$")
    assert registration_key not in caplog.text and CREDENTIALS["password"] not in caplog.text


def test_login_issues_60_minute_jwt_that_grants_rest_access(auth_db, registration_key):
    client, _ = auth_db
    assert client.post("/auth/register", json=CREDENTIALS | {"registration_key": registration_key}).status_code == 201
    for changes in ({"username": "unknown"}, {"password": "wrong-password"}):
        denied = client.post("/auth/login", json=CREDENTIALS | changes)
        assert denied.status_code == 401
        assert denied.json() == {"detail": "Invalid username or password"}

    before = datetime.now(UTC)
    response = client.post("/auth/login", json=CREDENTIALS)
    assert response.status_code == 200
    token = response.json()["access_token"]
    assert response.json() == {"access_token": token, "token_type": "bearer", "email": ""}
    after = datetime.now(UTC)
    claims = jwt.decode(token, get_auth_config().jwt_secret, algorithms=["HS256"])
    assert set(claims) == {"sub", "exp"} and claims["sub"] == "1"
    lifetime = timedelta(minutes=60)
    assert int((before + lifetime).timestamp()) <= claims["exp"] <= int((after + lifetime).timestamp())
    alerts = client.get("/alerts", headers={"Authorization": f"Bearer {token}"})
    assert alerts.status_code == 200 and alerts.json() == []


def test_email_update_uses_token_subject_and_allows_empty_value(auth_db, registration_key):
    client, _ = auth_db
    shared = {"registration_key": registration_key, "email": "shared@example.com"}
    other = CREDENTIALS | {"username": "other"}
    for credentials in (CREDENTIALS, other):
        assert client.post("/auth/register", json=credentials | shared).status_code == 201
    login = client.post("/auth/login", json=CREDENTIALS).json()
    assert login["email"] == shared["email"]
    headers = {"Authorization": f"Bearer {login['access_token']}"}

    for email in ("unchanged input", ""):
        response = client.put("/auth/email", headers=headers, json={"email": email, "username": "other", "id": 2})
        assert response.status_code == 200 and response.json() == {"email": email}
        assert client.post("/auth/login", json=CREDENTIALS).json()["email"] == email
        assert client.post("/auth/login", json=other).json()["email"] == shared["email"]


def test_every_business_route_requires_a_token():
    with TestClient(app) as client:
        for method, path, kwargs in (
            ("GET", "/dashboard", {}),
            ("GET", "/alerts", {}),
            ("PUT", "/auth/email", {"json": {"email": ""}}),
            ("GET", "/stations/esp32/history", {"params": {
                "start": "2026-01-01T00:00:00Z", "end": "2026-01-01T00:00:00Z",
            }}),
            ("GET", "/stations/esp32/water-alert", {}),
            ("PUT", "/stations/esp32/water-alert", {"json": {"watch_cm": 10, "warning_cm": 30, "danger_cm": 45}}),
            ("POST", "/stations/esp32/command", {"json": {"action": "led_on"}}),
        ):
            response = client.request(method, path, **kwargs)
            assert response.status_code == 401
            assert response.headers["WWW-Authenticate"] == "Bearer"


def test_rest_rejects_invalid_token_signatures_algorithms_and_claims():
    secret = get_auth_config().jwt_secret
    future = datetime.now(UTC) + timedelta(minutes=5)
    claims = {"sub": "1", "exp": future}
    tokens = (
        "not-a-jwt",
        jwt.encode(claims, secret + "wrong", algorithm="HS256"),
        jwt.encode(claims, secret, algorithm="HS512"),
        jwt.encode(claims | {"exp": future - timedelta(minutes=10)}, secret, algorithm="HS256"),
        jwt.encode({"sub": "1"}, secret, algorithm="HS256"),
        jwt.encode({"exp": future}, secret, algorithm="HS256"),
        jwt.encode(claims | {"sub": 1}, secret, algorithm="HS256"),
    )
    with TestClient(app) as client:
        for token in tokens:
            response = client.get("/dashboard", headers={"Authorization": f"Bearer {token}"})
            assert response.status_code == 401
            assert response.headers["WWW-Authenticate"] == "Bearer"


def test_registration_validates_inputs_without_echoing_credentials(auth_db, registration_key):
    client, _ = auth_db
    payload = CREDENTIALS | {"registration_key": registration_key}
    for invalid in ({"username": " "}, {"username": "a" * 65}, {"password": "short"}):
        assert client.post("/auth/register", json=payload | invalid).status_code == 422
    invalid = client.post("/auth/register", json=payload | {"username": payload})
    assert invalid.status_code == 422
    assert invalid.json() == {"detail": "Invalid authentication request"}


@pytest.mark.parametrize("missing", ["REGISTRATION_KEY", "JWT_SECRET"])
def test_missing_auth_config_fails_closed(monkeypatch, missing, admin_headers, registration_key):
    monkeypatch.delenv(missing)
    with TestClient(app) as client:
        for response in (
            client.post("/auth/register", json=CREDENTIALS | {"registration_key": registration_key}),
            client.post("/auth/login", json=CREDENTIALS),
            client.get("/dashboard", headers=admin_headers),
        ):
            assert response.status_code == 503
            assert missing in response.json()["detail"]
