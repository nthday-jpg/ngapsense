import socket
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app import mqtt
from app.db.session import get_engine
from app.main import app


@pytest.fixture
def enabled_mqtt(monkeypatch):
    monkeypatch.setenv("MQTT_ENABLED", "true")
    monkeypatch.setenv("MQTT_HOST", "127.0.0.1")
    monkeypatch.setenv("MQTT_ALLOWED_DEVICE_IDS", "device-2,device-1")


def test_disabled_mqtt_does_not_construct_a_client(monkeypatch):
    constructor = Mock()
    monkeypatch.setattr(mqtt.mqtt, "Client", constructor)
    with TestClient(app) as client:
        response = client.get("/health/mqtt")
        assert response.status_code == 200
        assert response.json() == {"enabled": False, "connected": False}
    constructor.assert_not_called()


def test_invalid_mqtt_config_fails_startup_before_starting_any_client(monkeypatch, enabled_mqtt):
    constructor = Mock()
    monkeypatch.setattr(mqtt.mqtt, "Client", constructor)
    monkeypatch.setenv("MQTT_ALLOWED_DEVICE_IDS", "#")
    with pytest.raises(RuntimeError, match="MQTT_ALLOWED_DEVICE_IDS"), TestClient(app):
        pass
    constructor.assert_not_called()


def test_one_client_subscribes_on_each_connect_and_stops_before_disposing_db(monkeypatch, enabled_mqtt):
    monkeypatch.setenv("MQTT_USERNAME", "test-user")
    monkeypatch.setenv("MQTT_PASSWORD", "test-password")
    monkeypatch.setenv("MQTT_TLS", "true")
    monkeypatch.setenv("MQTT_PORT", "8883")
    calls = Mock()
    client = Mock()
    constructor = Mock(return_value=client)
    client.loop_start.return_value = mqtt.mqtt.MQTT_ERR_SUCCESS
    client.subscribe.return_value = (mqtt.mqtt.MQTT_ERR_SUCCESS, 1)
    client.socket.return_value = None
    monkeypatch.setattr(mqtt.mqtt, "Client", constructor)
    monkeypatch.setattr(get_engine(), "dispose", calls.dispose)
    calls.attach_mock(client, "mqtt")

    with TestClient(app) as api:
        constructor.assert_called_once()
        assert constructor.call_args.kwargs["client_id"].startswith("ngapsense-api-")
        client.username_pw_set.assert_called_once_with("test-user", "test-password")
        client.tls_set.assert_called_once_with()
        client.connect_async.assert_called_once_with("127.0.0.1", 8883, keepalive=60)
        client.loop_start.assert_called_once_with()
        client.connect.assert_not_called()

        client.on_connect_fail(client, None)
        assert api.get("/health").status_code == 200
        disconnected = api.get("/health/mqtt")
        assert disconnected.status_code == 503
        assert disconnected.json() == {"enabled": True, "connected": False}
        client.on_connect(client, None, None, 5, None)
        client.subscribe.assert_not_called()
        assert api.get("/health/mqtt").status_code == 503

        topics = [
            ("ngapsense/device-1/telemetry", 0), ("ngapsense/device-1/status", 1),
            ("ngapsense/device-2/telemetry", 0), ("ngapsense/device-2/status", 1),
        ]
        client.on_connect(client, None, None, 0, None)
        client.subscribe.assert_called_once_with(topics)
        connected = api.get("/health/mqtt")
        assert connected.status_code == 200
        assert connected.json() == {"enabled": True, "connected": True}
        client.on_disconnect(client, None, None, 128, None)
        assert api.get("/health/mqtt").status_code == 503
        client.on_connect(client, None, None, 0, None)
        assert client.subscribe.call_count == 2
        client.subscribe.assert_called_with(topics)

        ingest = Mock()
        monkeypatch.setattr(mqtt, "ingest_message", ingest)
        before = datetime.now(UTC)
        client.on_message(client, None, SimpleNamespace(topic=topics[0][0], payload=b"{}", retain=False))
        receipt = ingest.call_args.kwargs["received_at"]
        assert receipt.tzinfo is UTC and before <= receipt <= datetime.now(UTC)
        ingest.assert_called_once_with(get_engine(), app.state.mqtt.config, topics[0][0], b"{}", retained=False, received_at=receipt)

    assert [call[0] for call in calls.mock_calls[-4:]] == ["mqtt.disconnect", "mqtt.loop_stop", "mqtt.socket", "dispose"]
    assert app.state.mqtt is None


def test_real_client_with_unavailable_local_broker_starts_rest(monkeypatch, enabled_mqtt):
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        monkeypatch.setenv("MQTT_PORT", str(reserved.getsockname()[1]))
        with TestClient(app) as client:
            assert client.get("/health").status_code == 200
            assert client.get("/health/mqtt").status_code == 503
