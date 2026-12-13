import socket
from unittest.mock import Mock

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.orm import Session

from app.db.session import get_db, get_engine
from app.main import app


def test_startup_does_not_need_a_connection_and_shutdown_disposes_pool(monkeypatch):
    connect = Mock(side_effect=AssertionError("Unexpected network connection"))
    monkeypatch.setattr(psycopg, "connect", connect)
    engine = get_engine()
    dispose = Mock(wraps=engine.dispose)
    monkeypatch.setattr(engine, "dispose", dispose)
    with TestClient(app):
        connect.assert_not_called()
    dispose.assert_called_once()


def test_missing_config_fails_startup_clearly(monkeypatch):
    monkeypatch.delenv("DATABASE_URL")
    with pytest.raises(RuntimeError, match="DATABASE_URL is required"):
        with TestClient(app):
            pass


def test_pool_timeout_returns_503(admin_headers):
    db = Mock(spec=Session)
    db.execute.side_effect = PoolTimeoutError("pool timeout")

    def override_db():
        yield db

    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app, headers=admin_headers) as client:
            response = client.get("/dashboard")
            assert response.status_code == 503
            assert response.json() == {"detail": "Database unavailable"}
    finally:
        app.dependency_overrides.clear()


def test_real_driver_connection_refused_keeps_api_alive(monkeypatch, caplog, admin_headers):
    # Reserve a local port without listening so no running database can be contacted.
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]
        monkeypatch.setenv(
            "DATABASE_URL",
            f"postgresql+psycopg://test:unit-test-secret@127.0.0.1:{port}/test",
        )
        with TestClient(app, headers=admin_headers) as client:
            for _ in range(2):
                response = client.get("/dashboard")
                assert response.status_code == 503
                assert response.json() == {"detail": "Database unavailable"}
            assert get_engine().pool.checkedout() == 0
    assert "unit-test-secret" not in caplog.text
