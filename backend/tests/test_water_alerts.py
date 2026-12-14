import json
import ssl
from datetime import UTC, datetime, timedelta
from queue import Queue
from threading import Event
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import DateTime, create_engine, event, select
from sqlalchemy.dialects.sqlite import DATETIME
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import main, mqtt
from app.db import session
from app.models.tables import Alert, Base, Station, User, WaterAlertRule
from app.services import email_alerts
from app.services.water_alerts import WaterAlertTransition

PATH = "/stations/device-1/water-alert"
ALERTS = "/alerts"
DEFAULTS = {"watch_cm": 10, "warning_cm": 30, "danger_cm": 45}


@pytest.fixture
def live_api(monkeypatch):
    for name, value in {
        "MQTT_HOST": "127.0.0.1",
        "SMTP_USERNAME": "sender@gmail.com",
        "SMTP_PASSWORD": "test-secret",
    }.items():
        monkeypatch.setenv(name, value)

    class SQLiteTestDateTime(DATETIME):
        _storage_format = DATETIME._storage_format + "+00:00"

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    engine.dialect.colspecs = {**engine.dialect.colspecs, DateTime: SQLiteTestDateTime}
    Base.metadata.create_all(engine)
    monkeypatch.setattr(main, "get_engine", lambda: engine)
    monkeypatch.setattr(session, "get_engine", lambda: engine)

    client = Mock()
    client.loop_start.return_value = mqtt.mqtt.MQTT_ERR_SUCCESS
    client.socket.return_value = None
    client.is_connected.return_value = True
    client.publish.return_value.rc = mqtt.mqtt.MQTT_ERR_SUCCESS
    monkeypatch.setattr(mqtt.mqtt, "Client", Mock(return_value=client))

    def publish(level, *, device="device-1", retained=False, **fields):
        message = SimpleNamespace(
            topic=f"ngapsense/{device}/telemetry", retain=retained,
            payload=json.dumps(dict(water_level=level, rain_mm=0, rain_rate=0, **fields)).encode(),
        )
        client.on_message(client, None, message)

    return engine, publish


def test_email_delivery_follows_committed_crossings(live_api, monkeypatch, admin_headers):
    engine, publish = live_api
    mailer = MagicMock()
    smtp = mailer.return_value.__enter__.return_value
    sent = Event()
    committed = []
    with Session(engine) as db, db.begin():
        db.add_all([
            User(username=str(index), email=email, password_hash="unused")
            for index, email in enumerate(("first@example.com", "second@example.com", "second@example.com", ""))
        ])

    def observe_committed(message, *, to_addrs):
        assert to_addrs == [str(message["To"])]
        with Session(engine) as db:
            committed.append(list(db.scalars(select(Alert.water_level).order_by(Alert.id))))
        if len(committed) % 2 == 0:
            sent.set()

    smtp.send_message.side_effect = observe_committed
    monkeypatch.setattr(email_alerts.smtplib, "SMTP", mailer)

    with TestClient(main.app, headers=admin_headers) as api:
        assert api.get(PATH).status_code == 404
        publish(5)
        assert api.get(PATH).json() == DEFAULTS | {"current_level": 0}
        assert api.put(PATH, json={"watch_cm": 25, "warning_cm": 35, "danger_cm": 45}).status_code == 200
        publish(35, retained=True)
        publish(24)
        assert api.get(ALERTS).json() == []

        publish(35)
        assert sent.wait(3)
        msg = smtp.send_message.call_args.args[0]
        assert msg["From"] == "sender@gmail.com"
        assert {str(call.args[0]["To"]) for call in smtp.send_message.call_args_list} == {
            "first@example.com", "second@example.com",
        }
        assert "Mực nước: 35 cm" in msg.get_content()
        assert "Ngưỡng tương ứng: 35 cm" in msg.get_content()
        assert "Cảnh báo" in msg["Subject"]
        assert "Trạm: device-1" in msg.get_content() and "UTC" in msg.get_content()
        smtp.login.assert_called_once_with("sender@gmail.com", "test-secret")
        assert [call[0] for call in smtp.mock_calls] == ["starttls", "login", "send_message", "send_message"]
        tls = smtp.starttls.call_args.kwargs["context"]
        assert tls.verify_mode == ssl.CERT_REQUIRED and tls.check_hostname
        mailer.assert_called_once_with("smtp.gmail.com", 587, timeout=5)
        sent.clear()
        assert api.put("/auth/email", json={"email": "new@example.com"}).status_code == 200

        publish(None)
        publish(36)
        publish(34)
        publish(45)
        assert sent.wait(3)
        assert smtp.send_message.call_count == 4
        assert {str(call.args[0]["To"]) for call in smtp.send_message.call_args_list[2:]} == {
            "new@example.com", "second@example.com",
        }
        assert committed == [[35], [35], [35, 45], [35, 45]]
        alerts = api.get(ALERTS).json()
        assert [(item["level"], item["water_level"]) for item in alerts] == [("danger", 45), ("warning", 35)]
    assert mailer.return_value.__exit__.call_count == 2


def test_email_skips_bad_recipients_and_does_not_connect_for_empty_list(live_api, monkeypatch, caplog):
    engine, _ = live_api
    alert = WaterAlertTransition("device-1", "danger", 46, datetime.now(UTC), 45)
    config = email_alerts.SmtpConfig("sender@gmail.com", "test-secret")
    mailer = MagicMock()
    smtp = mailer.return_value.__enter__.return_value
    monkeypatch.setattr(email_alerts.smtplib, "SMTP", mailer)

    email_alerts.send_alert(config, engine, alert)
    mailer.assert_not_called()

    with Session(engine) as db, db.begin():
        db.add_all([
            User(username=str(index), email=email, password_hash="unused")
            for index, email in enumerate(("bad\nheader@example.com", "first@example.com", "second@example.com"))
        ])
    smtp.send_message.side_effect = [email_alerts.smtplib.SMTPRecipientsRefused({"private-address@example.com": (550, "")}), None]
    email_alerts.send_alert(config, engine, alert)
    mailer.assert_called_once()
    smtp.login.assert_called_once()
    assert {str(call.args[0]["To"]) for call in smtp.send_message.call_args_list} == {
        "first@example.com", "second@example.com",
    }
    assert "Could not send alert to a recipient" in caplog.text
    assert "private-address@example.com" not in caplog.text


def test_brevo_sends_once_per_recipient_for_each_upward_level(live_api, monkeypatch, caplog, admin_headers):
    engine, publish = live_api
    monkeypatch.setenv("BREVO_API_KEY", "brevo-test-key")
    monkeypatch.setenv("BREVO_SENDER_EMAIL", "alerts@example.com")
    smtp = Mock(side_effect=AssertionError("Brevo should not use SMTP"))
    monkeypatch.setattr(email_alerts.smtplib, "SMTP", smtp)
    delivered: Queue[httpx.Request] = Queue()
    with Session(engine) as db, db.begin():
        db.add_all([
            User(username=f"user{index}", email=email, password_hash="unused")
            for index, email in enumerate(("first@example.com", "second@example.com", "first@example.com", ""))
        ])

    def respond(request: httpx.Request) -> httpx.Response:
        delivered.put(request)
        recipient = json.loads(request.content)["to"][0]["email"]
        if recipient == "first@example.com":
            return httpx.Response(400, json={"message": "private provider response"})
        return httpx.Response(201, json={"messageId": "test-id"})

    def make_client(**options):
        return httpx.Client(transport=httpx.MockTransport(respond), **options)

    monkeypatch.setattr(email_alerts, "Client", make_client)
    with TestClient(main.app, headers=admin_headers) as api:
        publish(5)
        for water, label in ((10, "Theo dõi"), (30, "Cảnh báo"), (45, "Nguy hiểm")):
            publish(water)
            requests = [delivered.get(timeout=3) for _ in range(2)]
            recipients = set()
            for request in requests:
                assert request.method == "POST" and str(request.url) == "https://api.brevo.com/v3/smtp/email"
                assert request.headers["api-key"] == "brevo-test-key"
                body = json.loads(request.content)
                assert body["sender"] == {"email": "alerts@example.com", "name": "NgậpSense"}
                assert body["subject"] == f"NgậpSense: {label}"
                assert f"Mực nước: {water} cm" in body["textContent"]
                assert len(body["to"]) == 1
                recipients.add(body["to"][0]["email"])
            assert recipients == {"first@example.com", "second@example.com"}
            publish(water, boot=True)
        assert [alert["level"] for alert in api.get(ALERTS).json()] == ["danger", "warning", "watch"]

    smtp.assert_not_called()
    assert delivered.empty()
    assert "Brevo rejected an alert email (HTTP 400)" in caplog.text
    assert "private provider response" not in caplog.text


def test_bad_settings_and_rollback_do_not_publish_or_send_mail(live_api, monkeypatch, admin_headers):
    engine, publish = live_api
    now = datetime.now(UTC)
    bounds = {"start": now - timedelta(minutes=1), "end": now + timedelta(minutes=1)}
    enqueue = Mock()
    monkeypatch.setattr(email_alerts.EmailAlerts, "enqueue", enqueue)
    with TestClient(main.app, headers=admin_headers) as api:
        publish(5)
        for body in (
            "{}", '{"watch_cm":0,"warning_cm":30,"danger_cm":45}',
            '{"watch_cm":30,"warning_cm":30,"danger_cm":45}',
            '{"watch_cm":10,"warning_cm":40,"danger_cm":35}',
            '{"watch_cm":10,"warning_cm":30,"danger_cm":1e309}',
        ):
            response = api.put(PATH, content=body, headers={"Content-Type": "application/json"})
            assert response.status_code == 422

        def fail_commit(_connection):
            raise OperationalError(None, None, RuntimeError("test commit failure"))

        event.listen(engine, "commit", fail_commit)
        try:
            publish(35)
        finally:
            event.remove(engine, "commit", fail_commit)
        enqueue.assert_not_called()
        client = mqtt.mqtt.Client.return_value
        client.publish.assert_not_called()
        assert api.get(ALERTS).json() == []
        assert api.get(PATH).json()["current_level"] == 0
        assert api.get("/stations/device-1/history", params=bounds).json()[-1]["water_level"] == 5
        publish(35)
        enqueue.assert_called_once()
        client.publish.assert_called_once()


def test_defaults_and_threshold_edits_apply_per_station_on_next_reading(live_api, monkeypatch, admin_headers):
    engine, publish = live_api
    for key in ("SMTP_USERNAME", "SMTP_PASSWORD"):
        monkeypatch.delenv(key)
    worker = Mock()
    monkeypatch.setattr(main, "EmailAlerts", worker)
    with Session(engine) as db, db.begin():
        db.add_all([Station(device_id="device-1"), Station(device_id="device-2")])
    with TestClient(main.app, headers=admin_headers) as api:
        client = mqtt.mqtt.Client.return_value
        assert api.get(PATH).json() == DEFAULTS | {"current_level": 0}
        custom = {"watch_cm": 20, "warning_cm": 40, "danger_cm": 60}
        assert api.put(PATH, json=custom).json() == custom | {"current_level": 0}
        publish(30)
        publish(30, device="device-2")
        assert api.get(PATH).json() == custom | {"current_level": 1}
        assert api.get("/stations/device-2/water-alert").json() == DEFAULTS | {"current_level": 2}

        client.publish.reset_mock()
        assert api.put(PATH, json=DEFAULTS).json() == DEFAULTS | {"current_level": 1}
        publish(None)
        client.publish.assert_not_called()
        publish(30)
        client.publish.assert_called_once()
        assert api.get(PATH).json()["current_level"] == 2
        assert [item["level"] for item in api.get(ALERTS).json()] == ["warning", "warning", "watch"]
    worker.assert_not_called()


def test_level_changes_and_manual_overrides_share_the_command_topic(live_api, monkeypatch, admin_headers):
    engine, publish = live_api
    enqueue = Mock()
    monkeypatch.setattr(email_alerts.EmailAlerts, "enqueue", enqueue)

    with TestClient(main.app, headers=admin_headers) as api:
        client = mqtt.mqtt.Client.return_value
        ingestion = main.app.state.mqtt_ingestion
        published = []

        def observe_command(topic, raw, *, qos, retain):
            payload = json.loads(raw)
            assert (topic, qos, retain) == ("ngapsense/device-1/cmd", 0, False)
            if payload["action"] == "set_alert_level":
                assert not ingestion._pending
                with Session(engine) as db:
                    rule = db.get_one(WaterAlertRule, "device-1")
                    assert rule.current_level == ("normal", "watch", "warning", "danger").index(payload["level"])
            else:
                ack = json.dumps({"command_id": payload["command_id"], "result": "success"}).encode()
                client.on_message(client, None, SimpleNamespace(topic=f"{topic}/ack", retain=False, payload=ack))
            published.append(payload.get("level", payload["action"]))
            return client.publish.return_value

        client.publish.side_effect = observe_command
        publish(5)
        with Session(engine) as db, db.begin():
            station = db.get_one(Station, "device-1")
            station.mqtt_online = True
            station.last_heartbeat_at = datetime.now(UTC)
        for water in (10, 20, 30):
            publish(water)
        assert api.post("/stations/device-1/command", json={"action": "led_off"}).json()["result"] == "success"
        publish(40)
        publish(45, boot=True)
        assert api.post("/stations/device-1/command", json={"action": "buzzer_stop"}).json()["result"] == "success"
        publish(50)
        publish(None, boot=True)
        publish(50, boot=True)
        for water in (50, 35, 5, 45):
            publish(water)
        publish(45, device="demo-esp32-test")

        assert published == ["watch", "warning", "led_off", "danger", "buzzer_stop", "danger", "warning", "normal", "danger"]
        assert [(call.args[0].level, call.args[0].crossed_threshold_cm) for call in enqueue.call_args_list] == [
            ("watch", 10), ("warning", 30), ("danger", 45), ("danger", 45),
        ]
        assert [item["level"] for item in api.get(ALERTS).json()] == ["danger", "danger", "warning", "watch"]


def test_smtp_failure_keeps_committed_alerts_and_worker_continues(live_api, monkeypatch, caplog, admin_headers):
    _, publish = live_api
    sent = Event()
    delivery = Mock(side_effect=[OSError("private SMTP reply"), None])

    def deliver(config, engine, alert):
        delivery(config, engine, alert)
        sent.set()

    monkeypatch.setattr(email_alerts, "send_alert", deliver)
    with TestClient(main.app, headers=admin_headers) as api:
        publish(5)
        publish(35)
        publish(45)
        assert sent.wait(3)
        assert delivery.call_count == 2
        history = api.get(ALERTS).json()
        assert [item["water_level"] for item in history] == [45, 35]
        assert "Could not email alert for device-1 (OSError)" in caplog.text
        assert "private SMTP reply" not in caplog.text
