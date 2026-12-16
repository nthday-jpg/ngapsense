from unittest.mock import Mock

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.core import config
from app.db.session import get_engine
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
    monkeypatch.setattr(config, "DATABASE_URL", "")
    with pytest.raises(RuntimeError, match="Set DATABASE_URL"), TestClient(app):
        pass


def test_real_driver_connection_refused_keeps_api_alive():
    with TestClient(app) as client:
        for _ in range(2):
            response = client.get("/dashboard")
            assert response.status_code == 503
            assert response.json() == {"detail": "Database unavailable"}
        assert get_engine().pool.checkedout() == 0
