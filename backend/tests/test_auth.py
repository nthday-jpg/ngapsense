import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.auth import password_hasher
from app.core import config
from app.db.session import get_db
from app.main import app
from app.models.tables import Base, User


@pytest.fixture
def accounts(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)

    def override_db():
        with Session(engine) as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, override_db)
    with TestClient(app) as client:
        yield client, engine
    engine.dispose()


def test_registration_login_email_and_public_access(accounts, registration_key):
    client, engine = accounts
    credentials = {"username": "  học sinh #1 ", "password": "x"}
    registration = credentials | {"registration_key": registration_key, "email": ""}
    assert client.post("/auth/register", json=registration | {"registration_key": "wrong"}).status_code == 403
    registered = client.post("/auth/register", json=registration)
    assert registered.status_code == 201 and registered.json() == {"username": credentials["username"]}
    assert client.post("/auth/register", json=registration).status_code == 409

    with Session(engine) as db:
        user = db.scalars(select(User)).one()
        assert password_hasher.verify("x", user.password_hash)
        assert user.password_hash != "x"
        user_id = user.id

    assert client.post("/auth/login", json=credentials | {"password": "wrong"}).status_code == 401
    response = client.post("/auth/login", json=credentials)
    assert response.json() == {"user_id": user_id, "username": credentials["username"], "email": ""}
    for email in ("unvalidated address", ""):
        saved = client.put("/auth/email", json={"user_id": user_id, "email": email})
        assert saved.json() == {"email": email}
        assert client.post("/auth/login", json=credentials).json()["email"] == email
    assert client.put("/auth/email", json={"user_id": user_id + 1, "email": ""}).status_code == 404
    assert client.get("/dashboard").json() == []
    assert client.get("/alerts").json() == []


def test_empty_username_is_a_valid_account(accounts, registration_key):
    client, _ = accounts
    credentials = {"username": "", "password": ""}
    assert client.post("/auth/register", json=credentials | {"registration_key": registration_key}).status_code == 201
    assert client.post("/auth/login", json=credentials).json()["user_id"] > 0


def test_registration_requires_a_configured_key(accounts, monkeypatch):
    client, _ = accounts
    monkeypatch.setattr(config, "REGISTRATION_KEY", "")
    assert client.post("/auth/register", json={"username": "a", "password": "b", "registration_key": ""}).status_code == 403
