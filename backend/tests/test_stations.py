import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import main, mqtt
from app.db import session
from app.models.tables import Alert, Base, Station, Telemetry


@pytest.fixture
def station_api(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    monkeypatch.setattr(main, "get_engine", lambda: engine)
    monkeypatch.setattr(session, "get_engine", lambda: engine)
    now = datetime.now(UTC)
    with Session(engine) as db, db.begin():
        db.add_all([Station(device_id=name) for name in ("live", "offline", "demo-esp32-01", "empty")])
        db.add_all([
            Telemetry(device_id="live", timestamp=now - timedelta(seconds=5), water_level=16),
            Telemetry(device_id="live", timestamp=now, rain_mm=0, rain_delta_mm=0),
            Telemetry(device_id="live", timestamp=now, water_level=0, rain_delta_mm=0.2794),
            Telemetry(device_id="offline", timestamp=now - timedelta(seconds=16), water_level=50),
            Telemetry(device_id="demo-esp32-01", timestamp=now, water_level=35),
        ])
        db.add_all(
            Alert(device_id="offline", timestamp=now, water_level=i, level=2) for i in range(102)
        )
    with TestClient(main.app) as api:
        yield api, now


def test_dashboard_combines_latest_readings_thresholds_and_recent_alerts(station_api):
    api, _ = station_api
    data = api.get("/dashboard").json()
    stations = {station["device_id"]: station for station in data["stations"]}
    assert stations["live"]["online"] and stations["live"]["reading"]["water_level"] == 0
    assert not stations["offline"]["online"] and stations["offline"]["reading"]["water_level"] == 50
    assert not stations["empty"]["online"] and stations["empty"]["reading"] is None
    assert [stations["live"][key] for key in ("watch_cm", "warning_cm", "danger_cm", "current_level")] == [10, 30, 45, 0]
    assert [alert["water_level"] for alert in data["alerts"]] == list(range(101, 1, -1))
    assert all(alert["level"] == 2 for alert in data["alerts"])


def test_history_filters_station_bounds_and_preserves_zero_and_null(station_api):
    api, now = station_api
    params = {"start": now.isoformat(), "end": now.replace(tzinfo=None).isoformat()}
    rows = api.get("/stations/live/history", params=params).json()
    assert [row["water_level"] for row in rows] == [None, 0]
    assert [row["rain_delta_mm"] for row in rows] == [0, 0.2794]
    assert api.get("/stations/empty/history", params=params).json() == []
    assert api.get("/stations/missing/history", params=params).status_code == 404
    params["end"] = (now - timedelta(seconds=1)).isoformat()
    assert api.get("/stations/live/history", params=params).status_code == 422


def test_commands_publish_directly_and_report_broker_unavailable(station_api):
    api, _ = station_api
    client = mqtt.mqtt.Client.return_value
    for action in ("led_on", "led_off", "led_blink", "buzzer_beep", "buzzer_stop"):
        response = api.post("/stations/live/command", json={"action": action})
        assert response.json() == {"status": "sent"}
        topic, payload = client.publish.call_args.args
        assert topic == "ngapsense/live/cmd" and json.loads(payload) == {"action": action}
    client.publish.return_value.rc = mqtt.mqtt.MQTT_ERR_NO_CONN
    assert api.post("/stations/live/command", json={"action": "led_on"}).status_code == 503


@pytest.mark.parametrize(("device", "action", "status"), [
    ("live", "invalid", 422),
    ("missing", "led_on", 404),
    ("empty", "led_on", 409),
    ("offline", "led_on", 409),
    ("demo-esp32-01", "led_on", 409),
])
def test_commands_reject_ineligible_station_or_action(station_api, device, action, status):
    api, _ = station_api
    assert api.post(f"/stations/{device}/command", json={"action": action}).status_code == status
    mqtt.mqtt.Client.return_value.publish.assert_not_called()
