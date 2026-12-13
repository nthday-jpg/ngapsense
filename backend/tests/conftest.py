import smtplib
import socket
from unittest.mock import Mock

import pytest

from app import mqtt
from app.core import config
from app.core.auth import create_access_token
from app.db import session

JWT_SECRET = "test-jwt-secret-for-ngapsense-automated-local-tests-and-fixtures-only"
REGISTRATION_KEY = "test-registration-key-for-ngapsense"


@pytest.fixture(autouse=True)
def isolated_database_config(monkeypatch, tmp_path):
    engine_getter = session.get_engine
    # Tests never use a developer's real .env or database credentials.
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setenv("JWT_SECRET", JWT_SECRET)
    monkeypatch.setenv("REGISTRATION_KEY", REGISTRATION_KEY)
    for name in tuple(config.os.environ):
        if name.startswith(("MQTT_", "SMTP_")):
            monkeypatch.delenv(name)
    client = Mock()
    client.loop_start.return_value = mqtt.mqtt.MQTT_ERR_SUCCESS
    client.socket.return_value = None
    monkeypatch.setattr(mqtt.mqtt, "Client", Mock(return_value=client))
    monkeypatch.setattr(smtplib, "SMTP", Mock(side_effect=AssertionError("Unexpected SMTP connection")))
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]
        monkeypatch.setenv("DATABASE_URL", f"postgresql+psycopg://test:unit-test-secret@127.0.0.1:{port}/test")
        try:
            yield
        finally:
            if engine_getter.cache_info().currsize:
                engine_getter().dispose()
            engine_getter.cache_clear()


@pytest.fixture
def admin_headers():
    return {"Authorization": f"Bearer {create_access_token(1, JWT_SECRET)}"}


@pytest.fixture
def registration_key():
    return REGISTRATION_KEY
