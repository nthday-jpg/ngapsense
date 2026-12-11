import smtplib
import socket
from unittest.mock import Mock

import pytest

from app import mqtt
from app.core import config
from app.db import session


@pytest.fixture(autouse=True)
def isolated_database_config(monkeypatch, tmp_path):
    engine_getter = session.get_engine
    # Tests never use a developer's real .env or database credentials.
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / ".env")
    for name in tuple(config.os.environ):
        if name.startswith(("MQTT_", "SMTP_")):
            monkeypatch.delenv(name)
    client = Mock()
    client.loop_start.return_value = mqtt.mqtt.MQTT_ERR_SUCCESS
    client.socket.return_value = None
    monkeypatch.setattr(mqtt.mqtt, "Client", Mock(return_value=client))
    for name in ("SMTP", "SMTP_SSL"):
        monkeypatch.setattr(smtplib, name, Mock(side_effect=AssertionError("Unexpected SMTP connection")))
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
