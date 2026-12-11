import socket
from unittest.mock import Mock

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.orm import Session

from app.db.session import get_db, get_engine
from app.main import app


def test_liveness_does_not_need_a_connection_and_shutdown_disposes_pool(monkeypatch):
    connect = Mock(side_effect=AssertionError("Unexpected network connection"))
    monkeypatch.setattr(psycopg, "connect", connect)
    engine = get_engine()
    dispose = Mock(wraps=engine.dispose)
    monkeypatch.setattr(engine, "dispose", dispose)
    with TestClient(app) as client:
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}
        assert {"/health", "/health/db"} <= client.get("/openapi.json").json()["paths"].keys()
    connect.assert_not_called()
    dispose.assert_called_once()


def test_missing_config_fails_startup_clearly(monkeypatch):
    monkeypatch.delenv("DATABASE_URL")
    with pytest.raises(RuntimeError, match="DATABASE_URL is required"):
        with TestClient(app):
            pass


def test_db_endpoint_success_failure_and_recovery_without_api_restart():
    db = Mock(spec=Session)
    db.execute.return_value.scalars.return_value.all.return_value = []

    def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app) as client:
            assert client.get("/health/db").json() == {"database": "connected"}
            assert client.get("/health/db").status_code == 200
            assert set(db.execute.call_args.args[1]["tables"]) == {
                "stations", "telemetry", "alerts", "water_alert_rules", "users",
            }
            db.execute.side_effect = OperationalError(
                "SELECT 1", {}, psycopg.errors.CannotConnectNow("postgresql://test:unit-test-secret@localhost/test")
            )
            response = client.get("/health/db")
            assert response.status_code == 503
            assert response.json() == {"database": "unavailable"}
            assert "unit-test-secret" not in response.text
            assert client.get("/health").json() == {"status": "ok"}
            db.execute.side_effect = None
            assert client.get("/health/db").status_code == 200
    finally:
        app.dependency_overrides.clear()


def test_database_health_identifies_missing_schema_tables(monkeypatch):
    db = Mock(spec=Session)
    db.execute.return_value.scalars.return_value.all.return_value = ["water_alert_rules"]
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db)
    with TestClient(app) as client:
        response = client.get("/health/db")
        assert response.status_code == 503
        assert response.json() == {
            "database": "schema_incomplete",
            "missing_tables": ["water_alert_rules"],
            "detail": "Run uv run --directory backend python -m app.db.init_db",
        }
        assert client.get("/health").status_code == 200


def test_database_health_returns_safe_500_for_programming_error(monkeypatch, caplog):
    db = Mock(spec=Session)
    db.execute.side_effect = ProgrammingError(
        "SELECT private_query", {"password": "private-param"}, psycopg.errors.SyntaxError("private-message")
    )
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db)
    with TestClient(app) as client:
        response = client.get("/health/db")
        assert response.status_code == 500
        assert response.json() == {"detail": "Internal server error"}
        assert client.get("/health").status_code == 200
    assert "/health/db (ProgrammingError, SQLSTATE 42601)" in caplog.text
    assert "private-" not in caplog.text
    assert "private_query" not in caplog.text


def test_pool_timeout_returns_503():
    db = Mock(spec=Session)
    db.execute.side_effect = PoolTimeoutError("pool timeout")

    def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app) as client:
            response = client.get("/health/db")
            assert response.status_code == 503
            assert response.json() == {"database": "unavailable"}
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("failure", [psycopg.errors.QueryCanceled, psycopg.errors.LockNotAvailable])
def test_query_timeouts_are_safe_503_responses(monkeypatch, caplog, failure):
    db = Mock(spec=Session)
    db.execute.side_effect = OperationalError("private SQL", {"token": "secret"}, failure("private detail"))
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db)
    with TestClient(app) as client:
        response = client.get("/health/db")
        assert (response.status_code, response.json()) == (503, {"database": "unavailable"})
        response = client.get("/stations")
        assert (response.status_code, response.json()) == (503, {"detail": "Database unavailable"})
    assert failure.sqlstate in caplog.text
    assert "private" not in caplog.text and "secret" not in caplog.text


def test_real_driver_connection_refused_keeps_api_alive(monkeypatch, caplog):
    # Reserve a local port without listening so no running database can be contacted.
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]
        monkeypatch.setenv(
            "DATABASE_URL",
            f"postgresql+psycopg://test:unit-test-secret@127.0.0.1:{port}/test",
        )
        with TestClient(app) as client:
            for _ in range(2):
                response = client.get("/health/db")
                assert response.status_code == 503
                assert response.json() == {"database": "unavailable"}
                assert client.get("/health").status_code == 200
            assert get_engine().pool.checkedout() == 0
    assert "unit-test-secret" not in caplog.text
