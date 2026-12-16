import socket
from types import SimpleNamespace
from unittest.mock import Mock, call

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app import mqtt
from app.core import config
from app.db.session import get_engine
from app.main import app
from app.models.tables import Base, Telemetry

REAL_CLIENT = mqtt.mqtt.Client


def test_broker_lifecycle_and_telemetry_ack_subscriptions(monkeypatch):
    monkeypatch.setattr(config, "MQTT_HOST", "127.0.0.1")
    monkeypatch.setattr(config, "MQTT_PORT", 1884)
    monkeypatch.setattr(config, "MQTT_TOPIC_ROOT", "lab/ngapsense")
    calls = Mock()
    client = mqtt.mqtt.Client.return_value
    monkeypatch.setattr(get_engine(), "dispose", calls.dispose)
    calls.attach_mock(client, "mqtt")

    with TestClient(app):
        mqtt.mqtt.Client.assert_called_once()
        client.connect_async.assert_called_once_with("127.0.0.1", 1884)
        client.loop_start.assert_called_once_with()
        client.on_connect(client, None, None, 5, None)
        client.subscribe.assert_not_called()
        topics = [("lab/ngapsense/+/telemetry", 0), ("lab/ngapsense/+/cmd/ack", 0)]
        for _ in range(2):
            client.on_connect(client, None, None, 0, None)
        assert client.subscribe.call_args_list == [call(topics), call(topics)]
    assert [entry[0] for entry in calls.mock_calls[-3:]] == ["mqtt.disconnect", "mqtt.loop_stop", "dispose"]


def test_unavailable_local_broker_does_not_prevent_startup(monkeypatch):
    monkeypatch.setattr(mqtt.mqtt, "Client", REAL_CLIENT)
    monkeypatch.setattr(config, "MQTT_HOST", "127.0.0.1")
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        monkeypatch.setattr(config, "MQTT_PORT", reserved.getsockname()[1])
        with TestClient(app) as client:
            assert "/dashboard" in client.get("/openapi.json").json()["paths"]


def test_callback_recovers_after_invalid_telemetry(caplog):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    client = mqtt.MqttIngestion(engine).client
    message = SimpleNamespace(topic="ngapsense/device-1/telemetry", retain=False, payload=b"{")
    try:
        client.on_message(client, None, message)
        assert "Could not store telemetry" in caplog.text
        message.payload = b'{"water_level":0,"rain_mm":null,"rain_rate":null}'
        client.on_message(client, None, message)
        with Session(engine) as db:
            assert db.scalars(select(Telemetry)).one().water_level == 0
    finally:
        engine.dispose()
