import json
from threading import Event
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import DateTime, create_engine, event
from sqlalchemy.dialects.sqlite import DATETIME
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import StaticPool

from app import main, mqtt
from app.core.config import get_smtp_config
from app.db import session
from app.models.tables import Base
from app.services import email_alerts

PATH = "/stations/device-1/water-alert"


@pytest.fixture
def live_api(monkeypatch):
    for name, value in {
        "MQTT_ENABLED": "true", "MQTT_HOST": "127.0.0.1", "MQTT_ALLOWED_DEVICE_IDS": "device-1,device-2",
        "SMTP_ENABLED": "true", "SMTP_HOST": "smtp.example.com", "SMTP_USERNAME": "test-user",
        "SMTP_PASSWORD": "test-secret", "SMTP_FROM": "sender@example.com", "SMTP_TO": "recipient@example.com",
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
    monkeypatch.setattr(mqtt.mqtt, "Client", Mock(return_value=client))

    def publish(level, *, device="device-1", retained=False):
        message = SimpleNamespace(
            topic=f"ngapsense/{device}/telemetry", retain=retained,
            payload=json.dumps(dict(device_id=device, water_level=level, rain_mm=0, rain_rate=0)).encode(),
        )
        client.on_message(client, None, message)

    return engine, publish


@pytest.mark.parametrize("security", ["starttls", "ssl"])
def test_email_delivery_follows_committed_crossings(live_api, monkeypatch, security):
    _, publish = live_api
    monkeypatch.setenv("SMTP_SECURITY", security)
    mailer = MagicMock()
    smtp = mailer.return_value.__enter__.return_value
    sent = Event()
    smtp.send_message.side_effect = lambda _message: sent.set()
    monkeypatch.setattr(email_alerts.smtplib, "SMTP" if security == "starttls" else "SMTP_SSL", mailer)

    with TestClient(main.app) as api:
        assert api.get(PATH).status_code == 404
        publish(10)
        assert api.get(PATH).json() == {"threshold_cm": None, "email_enabled": True}
        assert api.put(PATH, json={"threshold_cm": 30}).json() == {"threshold_cm": 30, "email_enabled": True}
        publish(35, retained=True)
        publish(30)
        publish(35, device="device-2")
        assert api.get("/stations/device-1/alerts").json() == {"items": []}

        publish(35)
        assert sent.wait(3)
        msg = smtp.send_message.call_args.args[0]
        assert msg["From"] == "sender@example.com" and msg["To"] == "recipient@example.com"
        assert "35 cm" in msg.get_content() and "30 cm" in msg.get_content()
        assert "device-1" in msg.get_content()
        smtp.login.assert_called_once_with("test-user", "test-secret")
        assert [call[0] for call in smtp.mock_calls] == (
            ["starttls", "login", "send_message"] if security == "starttls" else ["login", "send_message"]
        )
        assert mailer.call_args.args == ("smtp.example.com", 587 if security == "starttls" else 465)
        sent.clear()

        api.put(PATH, json={"threshold_cm": 30})  # Saving the same rule leaves its latch alone.
        publish(None)
        publish(36)
        publish(30)
        publish(40)
        assert sent.wait(3)
        assert smtp.send_message.call_count == 2
        alerts = api.get("/stations/device-1/alerts").json()["items"]
        assert [(item["level"], item["water_level"]) for item in alerts] == [("warning", 40), ("warning", 35)]
        assert api.put(PATH, json={"threshold_cm": None}).json()["threshold_cm"] is None
        publish(45)
        assert len(api.get("/stations/device-1/alerts").json()["items"]) == 2


def test_bad_settings_and_rollback_do_not_send_mail(live_api, monkeypatch):
    engine, publish = live_api
    enqueue = Mock()
    monkeypatch.setattr(email_alerts.EmailAlerts, "enqueue", enqueue)
    with TestClient(main.app) as api:
        publish(10)
        for body in ('{}', '{"threshold_cm": -1}', '{"threshold_cm": true}', '{"threshold_cm": 1e309}'):
            response = api.put(PATH, content=body, headers={"Content-Type": "application/json"})
            assert response.status_code == 422
        api.put(PATH, json={"threshold_cm": 30})

        def fail_insert(_conn, _cursor, sql, _params, _ctx, _many):
            if sql.startswith("INSERT INTO alerts"):
                raise OperationalError(None, None, RuntimeError("test failure"))

        event.listen(engine, "before_cursor_execute", fail_insert)
        publish(35)
        enqueue.assert_not_called()
        assert api.get("/stations/device-1/latest").json()["reading"]["water_level"] == 10
        event.remove(engine, "before_cursor_execute", fail_insert)
        publish(35)
        enqueue.assert_called_once()


def test_smtp_rejects_invalid_addresses_and_requires_tls(live_api, monkeypatch):
    monkeypatch.setenv("SMTP_SECURITY", "plain")
    with pytest.raises(RuntimeError, match="SMTP_SECURITY"):
        get_smtp_config()
    monkeypatch.setenv("SMTP_SECURITY", "starttls")
    monkeypatch.setenv("SMTP_TO", "broken\nCc: someone@example.net")
    with pytest.raises(RuntimeError, match="SMTP_TO"):
        get_smtp_config()
