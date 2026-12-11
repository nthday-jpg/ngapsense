import socket
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
from fastapi.testclient import TestClient
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.reasoncodes import ReasonCode
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app import mqtt
from app.db.session import get_engine
from app.main import app
from app.models.tables import Base, Telemetry
from app.services.water_alerts import WaterThresholdCrossing

REAL_CLIENT = mqtt.mqtt.Client


@pytest.fixture
def local_mqtt(monkeypatch):
    monkeypatch.setenv("MQTT_HOST", "127.0.0.1")


def test_mqtt_starts_with_default_broker():
    with TestClient(app) as client:
        mqtt.mqtt.Client.return_value.connect_async.assert_called_once_with("broker.emqx.io", 1883, keepalive=60)
        response = client.get("/health/mqtt")
        assert response.status_code == 503
        assert response.json() == {"connected": False, "subscribed": False}


def test_invalid_mqtt_config_fails_startup_before_starting_any_client(monkeypatch, local_mqtt):
    constructor = Mock()
    monkeypatch.setattr(mqtt.mqtt, "Client", constructor)
    monkeypatch.setenv("MQTT_TOPIC_ROOT", "#")
    with pytest.raises(RuntimeError, match="MQTT_TOPIC_ROOT"), TestClient(app):
        pass
    constructor.assert_not_called()


def test_one_client_subscribes_on_each_connect_and_stops_before_disposing_db(monkeypatch, local_mqtt):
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
        assert disconnected.json() == {"connected": False, "subscribed": False}
        client.on_connect(client, None, None, 5, None)
        client.subscribe.assert_not_called()
        assert api.get("/health/mqtt").status_code == 503

        topics = [("ngapsense/+/telemetry", 0), ("ngapsense/+/status", 1)]
        client.on_connect(client, None, None, 0, None)
        client.subscribe.assert_called_once_with(topics)
        connected = api.get("/health/mqtt")
        assert connected.status_code == 200
        assert connected.json() == {"connected": True, "subscribed": False}
        client.on_subscribe(client, None, 1, suback(0, 128), None)
        assert api.get("/health/mqtt").json() == {"connected": True, "subscribed": False}
        client.subscribe.assert_called_once_with(topics)
        client.on_disconnect(client, None, None, 128, None)
        disconnected = api.get("/health/mqtt")
        assert (disconnected.status_code, disconnected.json()) == (503, {"connected": False, "subscribed": False})
        client.subscribe.return_value = (mqtt.mqtt.MQTT_ERR_SUCCESS, 2)
        client.on_connect(client, None, None, 0, None)
        assert client.subscribe.call_count == 2
        client.subscribe.assert_called_with(topics)
        assert api.get("/health/mqtt").json() == {"connected": True, "subscribed": False}
        client.on_subscribe(client, None, 2, suback(0, 1), None)
        assert api.get("/health/mqtt").json() == {"connected": True, "subscribed": True}

        ingest = Mock(return_value=None)
        monkeypatch.setattr(mqtt, "ingest_message", ingest)
        before = datetime.now(UTC)
        topic = "ngapsense/new-station/telemetry"
        client.on_message(client, None, SimpleNamespace(topic=topic, payload=b"{}", retain=False))
        receipt = ingest.call_args.kwargs["received_at"]
        assert receipt.tzinfo is UTC and before <= receipt <= datetime.now(UTC)
        ingest.assert_called_once_with(get_engine(), app.state.mqtt.config, topic, b"{}", retained=False, received_at=receipt)

    assert [call[0] for call in calls.mock_calls[-4:]] == ["mqtt.disconnect", "mqtt.loop_stop", "mqtt.socket", "dispose"]
    assert app.state.mqtt is None


def test_real_client_with_unavailable_local_broker_starts_rest(monkeypatch, local_mqtt):
    monkeypatch.setattr(mqtt.mqtt, "Client", REAL_CLIENT)
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        monkeypatch.setenv("MQTT_PORT", str(reserved.getsockname()[1]))
        with TestClient(app) as client:
            assert client.get("/health").status_code == 200
            assert client.get("/health/mqtt").status_code == 503


def suback(*codes):
    return [ReasonCode(PacketTypes.SUBACK, identifier=code) for code in codes]


@pytest.mark.parametrize("failed_result", [mqtt.mqtt.MQTT_ERR_NO_CONN, ValueError("bad request")])
def test_failed_subscribe_send_leaves_broker_connected(monkeypatch, local_mqtt, caplog, failed_result):
    client = Mock()
    client.loop_start.return_value = mqtt.mqtt.MQTT_ERR_SUCCESS
    client.socket.return_value = None
    monkeypatch.setattr(mqtt.mqtt, "Client", Mock(return_value=client))
    with TestClient(app) as api:
        ingestion = app.state.mqtt
        if isinstance(failed_result, ValueError):
            client.subscribe.side_effect = failed_result
        else:
            client.subscribe.return_value = (failed_result, None)
        ingestion._on_connect(client, None, None, 0, None)
        ingestion._on_subscribe(client, None, 42, suback(0, 1), None)
        assert not ingestion.subscribed
        assert api.get("/health/mqtt").json() == {"connected": True, "subscribed": False}
        client.subscribe.assert_called_once()
        assert "Could not send MQTT subscriptions" in caplog.text


@pytest.mark.parametrize("codes", [(0, 1), (0, 128), (0,), (0, 1, 0), (128, 128)])
def test_suback_tracks_the_full_topic_batch(caplog, codes):
    config = mqtt.MqttConfig(topic_root="lab/ngapsense")
    ingestion = mqtt.MqttIngestion(config, get_engine())
    client = Mock()
    client.subscribe.side_effect = [(mqtt.mqtt.MQTT_ERR_SUCCESS, 12), (mqtt.mqtt.MQTT_ERR_SUCCESS, 13)]
    ingestion._on_connect(client, None, None, 0, None)
    assert ingestion.connected and not ingestion.subscribed
    ingestion._on_subscribe(client, None, 11, suback(0, 1), None)
    assert not ingestion.subscribed
    ingestion._on_subscribe(client, None, 12, suback(*codes), None)
    assert ingestion.subscribed is (codes == (0, 1))
    if 128 in codes:
        assert "MQTT SUBACK rejected lab/ngapsense/+/status" in caplog.text
    if len(codes) != 2:
        assert f"returned {len(codes)} codes for 2 topics" in caplog.text
    ingestion._on_subscribe(client, None, 12, suback(0, 1), None)
    assert ingestion.subscribed is (codes == (0, 1))  # The matching MID was consumed.
    assert ingestion.connected
    ingestion._on_disconnect(client, None, None, 128, None)
    assert not ingestion.connected and not ingestion.subscribed
    ingestion._on_connect(client, None, None, 0, None)
    assert ingestion.connected and not ingestion.subscribed
    ingestion._on_subscribe(client, None, 12, suback(0, 1), None)
    assert not ingestion.subscribed
    ingestion._on_subscribe(client, None, 13, suback(0, 0), None)
    assert ingestion.subscribed
    topics = [("lab/ngapsense/+/telemetry", 0), ("lab/ngapsense/+/status", 1)]
    assert client.subscribe.call_args_list == [call(topics), call(topics)]


def test_message_callback_recovers_from_invalid_payload_and_unexpected_failure(monkeypatch, caplog):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    config = mqtt.MqttConfig()
    ingestion = mqtt.MqttIngestion(config, engine)
    message = SimpleNamespace(topic="ngapsense/device-1/telemetry", retain=False, payload=b'{"private":\xff}')
    try:
        ingestion.client.on_message(ingestion.client, None, message)
        assert "Rejected invalid MQTT" in caplog.text
        message.payload = b'{"device_id":"device-1","water_level":0,"rain_mm":null,"rain_rate":null}'
        with monkeypatch.context() as patch:
            patch.setattr(mqtt, "ingest_message", Mock(side_effect=RuntimeError("private payload")))
            ingestion.client.on_message(ingestion.client, None, message)
        ingestion.client.on_message(ingestion.client, None, message)
        with Session(engine) as db:
            assert db.scalars(select(Telemetry)).one().water_level == 0
        assert "Unexpected MQTT ingestion failure (RuntimeError)" in caplog.text
        assert "private" not in caplog.text
    finally:
        engine.dispose()


def test_notification_failure_leaves_next_message_able_to_dispatch(monkeypatch, caplog):
    crossing = WaterThresholdCrossing("device-1", 20, 10, datetime.now(UTC))
    ingest = Mock(side_effect=[crossing, None, crossing])
    dispatch = Mock(side_effect=[RuntimeError("private notification"), None])
    monkeypatch.setattr(mqtt, "ingest_message", ingest)
    ingestion = mqtt.MqttIngestion(mqtt.MqttConfig(), get_engine(), dispatch)
    message = SimpleNamespace(topic="ngapsense/device-1/telemetry", payload=b"{}", retain=False)

    for _ in range(3):
        ingestion.client.on_message(ingestion.client, None, message)

    assert ingest.call_count == 3
    assert dispatch.call_args_list == [call(crossing), call(crossing)]
    assert "Could not dispatch water alert (RuntimeError)" in caplog.text
    assert "private notification" not in caplog.text
