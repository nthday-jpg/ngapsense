import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app import main, mqtt
from app.core import config
from app.db import session
from app.models.tables import Alert, Base, Station, User
from app.services import email_alerts

THRESHOLDS = "/stations/device-1/water-alert"


@pytest.fixture
def live_api(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "BREVO_SENDER_EMAIL", "alerts@example.com")
    monkeypatch.setattr(config, "BREVO_API_KEY", "brevo-test-key")
    engine = create_engine(f"sqlite:///{(tmp_path / 'alerts.sqlite').as_posix()}")
    Base.metadata.create_all(engine)
    monkeypatch.setattr(main, "get_engine", lambda: engine)
    monkeypatch.setattr(session, "get_engine", lambda: engine)
    client = mqtt.mqtt.Client.return_value

    def publish(water, device="device-1", *, boot=False):
        client.on_message(client, None, SimpleNamespace(
            topic=f"ngapsense/{device}/telemetry",
            retain=False,
            payload=json.dumps({"water_level": water, "boot": boot, "rain_delta_mm": 0}).encode(),
        ))

    return engine, publish


def test_level_changes_manual_overrides_and_boot_after_commit(live_api, monkeypatch):
    engine, publish = live_api
    enqueue = Mock()
    monkeypatch.setattr(main.ThreadPoolExecutor, "submit", enqueue)
    published = []
    client = mqtt.mqtt.Client.return_value

    def observe_command(topic, raw):
        assert topic == "ngapsense/device-1/cmd"
        payload = json.loads(raw)
        if payload["action"] == "set_alert_level":
            with Session(engine) as db:
                assert db.get_one(Station, "device-1").current_level == payload["level"]
        published.append(payload.get("level", payload["action"]))
        return client.publish.return_value

    client.publish.side_effect = observe_command
    with TestClient(main.app) as api:
        for water in (5, 10, 20, 30):
            publish(water)
        for action in ("led_off", "buzzer_stop"):
            assert api.post("/stations/device-1/command", json={"action": action}).json() == {"status": "sent"}
        for water in (40, 45, 50, None):
            publish(water)
        publish(50, boot=True)
        for water in (50, 35, 5, 45):
            publish(water)
        assert [alert["level"] for alert in api.get("/dashboard").json()["alerts"]] == [3, 3, 2, 1]

    assert published == [1, 2, "led_off", "buzzer_stop", 3, 3, 2, 0, 3]
    assert [(call.args[2].level, call.args[2].crossed_threshold_cm) for call in enqueue.call_args_list] == [
        (1, 10), (2, 30), (3, 45), (3, 45),
    ]


def test_brevo_worker_sends_committed_alerts_and_continues_after_failure(live_api, monkeypatch, caplog):
    engine, publish = live_api
    deliveries = []
    with Session(engine) as db, db.begin():
        db.add_all([
            User(username=str(index), email=email, password_hash="unused")
            for index, email in enumerate(("first@example.com", "second@example.com", ""))
        ])

    def respond(request):
        with Session(engine) as db:
            assert db.scalars(select(Alert.level)).all() == [2]
        assert request.method == "POST" and str(request.url) == "https://api.brevo.com/v3/smtp/email"
        assert request.headers["api-key"] == "brevo-test-key"
        body = json.loads(request.content)
        assert "Ngưỡng tương ứng: 30 cm" in body["textContent"]
        recipient = body["to"][0]["email"]
        deliveries.append(recipient)
        return httpx.Response(400 if recipient == "first@example.com" else 201)

    monkeypatch.setattr(email_alerts, "Client", lambda **options: httpx.Client(
        transport=httpx.MockTransport(respond), **options,
    ))
    with TestClient(main.app):
        for water in (5, 35, 36, 28, 5):
            publish(water)

    assert sorted(deliveries) == ["first@example.com", "second@example.com"]
    assert "Could not send alert email (HTTPStatusError)" in caplog.text


def test_threshold_edits_and_failed_commit(live_api, monkeypatch):
    engine, publish = live_api
    enqueue = Mock()
    monkeypatch.setattr(main.ThreadPoolExecutor, "submit", enqueue)
    client = mqtt.mqtt.Client.return_value
    settings = {"watch_cm": 20, "warning_cm": 40, "danger_cm": 60}

    def fail_commit(_connection):
        raise OperationalError(None, None, RuntimeError("test commit failure"))

    with TestClient(main.app) as api:
        publish(5)
        assert api.put(THRESHOLDS, json=settings | {"warning_cm": 60}).status_code == 422
        assert api.put(THRESHOLDS, json=settings).json() == settings
        event.listen(engine, "commit", fail_commit)
        try:
            publish(45)
        finally:
            event.remove(engine, "commit", fail_commit)

        enqueue.assert_not_called()
        client.publish.assert_not_called()
        data = api.get("/dashboard").json()
        assert data["alerts"] == [] and data["stations"][0]["current_level"] == 0
        assert data["stations"][0]["reading"]["water_level"] == 5
        now = datetime.now(UTC)
        readings = api.get("/stations/device-1/history", params={
            "start": now - timedelta(minutes=1), "end": now + timedelta(minutes=1),
        }).json()
        assert [reading["water_level"] for reading in readings] == [5]

        publish(30)
        publish(30, device="device-2")
        data = api.get("/dashboard").json()
        assert [station["current_level"] for station in data["stations"]] == [1, 2]
        assert enqueue.call_count == client.publish.call_count == 2
