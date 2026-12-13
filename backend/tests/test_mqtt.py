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
from app.core.enums import AlertLevel
from app.db.session import get_engine
from app.main import app
from app.models.tables import Base, Telemetry
from app.services.water_alerts import WaterAlertTransition

REAL_CLIENT = mqtt.mqtt.Client


@pytest.fixture
def local_mqtt(monkeypatch):
    monkeypatch.setenv("MQTT_HOST", "127.0.0.1")


def test_mqtt_starts_with_default_broker():
    with TestClient(app):
        mqtt.mqtt.Client.return_value.connect_async.assert_called_once_with("broker.emqx.io", 1883, keepalive=60)


def test_one_client_subscribes_on_each_connect_and_stops_before_disposing_db(monkeypatch, local_mqtt):
    monkeypatch.setenv("MQTT_PORT", "1884")
    monkeypatch.setenv("MQTT_TOPIC_ROOT", "lab/ngapsense")
    calls = Mock()
    client = mqtt.mqtt.Client.return_value
    client.subscribe.return_value = (mqtt.mqtt.MQTT_ERR_SUCCESS, 1)
    monkeypatch.setattr(get_engine(), "dispose", calls.dispose)
    calls.attach_mock(client, "mqtt")

    with TestClient(app):
        mqtt.mqtt.Client.assert_called_once()
        client.connect_async.assert_called_once_with("127.0.0.1", 1884, keepalive=60)
        client.loop_start.assert_called_once_with()
        client.connect.assert_not_called()

        client.on_connect(client, None, None, 5, None)
        client.subscribe.assert_not_called()
        topics = [
            ("lab/ngapsense/+/telemetry", 0), ("lab/ngapsense/+/status", 1), ("lab/ngapsense/+/cmd/ack", 0),
        ]
        client.on_connect(client, None, None, 0, None)
        client.on_connect(client, None, None, 0, None)
        assert client.subscribe.call_args_list == [call(topics), call(topics)]

        ingest = Mock(return_value=None)
        monkeypatch.setattr(mqtt, "ingest_message", ingest)
        before = datetime.now(UTC)
        topic = "lab/ngapsense/new-station/telemetry"
        client.on_message(client, None, SimpleNamespace(topic=topic, payload=b"{}", retain=False))
        receipt = ingest.call_args.kwargs["received_at"]
        assert receipt.tzinfo is UTC and before <= receipt <= datetime.now(UTC)
        ingest.assert_called_once_with(
            get_engine(), mqtt.MqttConfig("127.0.0.1", 1884, "lab/ngapsense"),
            topic, b"{}", retained=False, received_at=receipt,
        )

    assert [entry[0] for entry in calls.mock_calls[-4:]] == [
        "mqtt.disconnect", "mqtt.loop_stop", "mqtt.socket", "dispose",
    ]


def test_real_client_with_unavailable_local_broker_starts_rest(monkeypatch, local_mqtt):
    monkeypatch.setattr(mqtt.mqtt, "Client", REAL_CLIENT)
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        monkeypatch.setenv("MQTT_PORT", str(reserved.getsockname()[1]))
        with TestClient(app) as client:
            assert "/dashboard" in client.get("/openapi.json").json()["paths"]


def test_subscription_failures_are_logged(caplog):
    ingestion = mqtt.MqttIngestion(mqtt.MqttConfig(), get_engine())
    client = ingestion.client
    client.subscribe.return_value = (mqtt.mqtt.MQTT_ERR_NO_CONN, None)
    client.on_connect(client, None, None, 0, None)
    client.on_subscribe(client, None, 1, [ReasonCode(PacketTypes.SUBACK, identifier=128)], None)
    assert "Could not send MQTT subscriptions" in caplog.text
    assert "MQTT broker rejected subscriptions" in caplog.text


def test_message_callback_recovers_from_invalid_payload_and_unexpected_failure(monkeypatch, caplog):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    config = mqtt.MqttConfig()
    ingestion = mqtt.MqttIngestion(config, engine)
    message = SimpleNamespace(topic="ngapsense/device-1/telemetry", retain=False, payload=b'{"private":\xff}')
    try:
        ingestion.client.on_message(ingestion.client, None, message)
        assert "Could not process MQTT telemetry" in caplog.text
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
    crossing = WaterAlertTransition("device-1", AlertLevel.WATCH, 20, datetime.now(UTC), 10)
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
