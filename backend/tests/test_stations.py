import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import psycopg
import pytest
from fastapi.testclient import TestClient
from paho.mqtt.client import MQTT_ERR_NO_CONN, MQTT_ERR_SUCCESS
from sqlalchemy import DateTime, create_engine
from sqlalchemy.dialects.sqlite import DATETIME
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app import mqtt
from app.core.config import DEMO_PREFIX
from app.core.enums import AlertLevel
from app.db.session import get_db
from app.main import app
from app.models.tables import Alert, Base, Station, Telemetry

NOW = datetime(2026, 12, 6, 1, tzinfo=UTC)
START = "2026-12-06T00:58:00Z"
END = "2026-12-06T00:59:00Z"
BOUNDS = {"start": START, "end": END}


def telemetry(device_id, seconds_ago, *, water_level=None, rain_mm=None):
    return Telemetry(
        device_id=device_id,
        water_level=water_level,
        rain_mm=rain_mm,
        rain_rate=None if rain_mm is None else (16.76 if rain_mm else 0.0),
        rssi=-55,
        uptime_ms=4_294_967_295,
        timestamp=NOW - timedelta(seconds=seconds_ago),
    )


@pytest.fixture
def station_db():
    class SQLiteTestDateTime(DATETIME):
        # SQLite drops offsets by default. All fixture times are UTC.
        _storage_format = DATETIME._storage_format + "+00:00"

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    engine.dialect.colspecs = {**engine.dialect.colspecs, DateTime: SQLiteTestDateTime}
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    with factory.begin() as db:
        db.add_all([
            Station(device_id="empty"),
            Station(device_id="live"),
            Station(device_id="last-will"),
            Station(device_id="telemetry-only"),
            Station(device_id="rain-only"),
        ])
        db.flush()
        db.add_all([
            telemetry("last-will", 60, water_level=42.5),
            telemetry("last-will", 15, water_level=50.0, rain_mm=1.68),
            telemetry("last-will", 121, water_level=27.0, rain_mm=0.0),
            telemetry("last-will", 120, water_level=32.0, rain_mm=0.0),
            telemetry("last-will", 90, water_level=38.0),
            telemetry("last-will", 75, rain_mm=0.56),
            telemetry("last-will", 60, water_level=43.0),
            telemetry("last-will", 15, rain_mm=1.96),
            telemetry("live", 80, water_level=99.0, rain_mm=2.24),
            telemetry("telemetry-only", 0, water_level=21.0),
            telemetry("rain-only", 0, rain_mm=0.0),
            Alert(device_id="last-will", level=AlertLevel.WATCH, water_level=32.0, timestamp=NOW - timedelta(minutes=2)),
            Alert(device_id="last-will", level=AlertLevel.WARNING, water_level=51.0, timestamp=NOW - timedelta(seconds=30)),
            Alert(device_id="live", level=AlertLevel.DANGER, water_level=80.0, timestamp=NOW),
        ])

    try:
        yield factory
    finally:
        engine.dispose()


@pytest.fixture
def client(monkeypatch, station_db, admin_headers):
    def override_db():
        with station_db() as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, override_db)
    with TestClient(app, headers=admin_headers) as http:
        yield http


@pytest.fixture
def command_station(station_db, client):
    now = datetime.now(UTC)
    with station_db.begin() as db:
        live = db.get_one(Station, "live")
        live.mqtt_online = True
        live.last_heartbeat_at = now
        db.add_all([
            Station(device_id="expired", mqtt_online=True, last_heartbeat_at=now - timedelta(seconds=90)),
            Station(device_id="disconnected", mqtt_online=False, last_heartbeat_at=now),
            Station(device_id=f"{DEMO_PREFIX}1", mqtt_online=True, last_heartbeat_at=now),
        ])
    return app.state.mqtt_ingestion


def deliver_ack(client, device_id, payload, *, retain=False):
    client.on_message(client, None, SimpleNamespace(
        topic=f"ngapsense/{device_id}/cmd/ack", payload=json.dumps(payload).encode(), retain=retain,
    ))


@pytest.mark.parametrize(("action", "ack"), [
    ("led_on", {"result": "success"}),
    ("led_off", {"result": "success"}),
    ("buzzer_beep", {"result": "error", "error": "buzzer_busy"}),
])
def test_command_publishes_and_returns_matching_ack(client, command_station, monkeypatch, action, ack):
    mqtt_client = command_station.client
    mqtt_client.is_connected.return_value = True
    ingest = Mock()
    monkeypatch.setattr(mqtt, "ingest_message", ingest)

    def publish(topic, payload, *, qos, retain):
        assert topic == "ngapsense/live/cmd" and qos == 0 and retain is False
        command = json.loads(payload)
        assert command == {"command_id": command["command_id"], "action": action}
        assert UUID(command["command_id"]).version == 4
        deliver_ack(mqtt_client, "live", {"command_id": command["command_id"], **ack})
        return SimpleNamespace(rc=MQTT_ERR_SUCCESS)

    mqtt_client.publish.side_effect = publish
    response = client.post("/stations/live/command", json={"action": action})
    assert response.status_code == 200
    command_id = json.loads(mqtt_client.publish.call_args.args[1])["command_id"]
    assert response.json() == {"command_id": command_id, **ack}
    assert not command_station._pending
    ingest.assert_not_called()


def test_command_times_out_with_only_unmatched_acks(client, command_station, monkeypatch):
    mqtt_client = command_station.client
    mqtt_client.is_connected.return_value = True
    monkeypatch.setattr(mqtt, "COMMAND_TIMEOUT_SECONDS", 0.01)

    def publish(topic, payload, *, qos, retain):
        ack = {"command_id": json.loads(payload)["command_id"], "result": "success"}
        deliver_ack(mqtt_client, "other", ack)
        deliver_ack(mqtt_client, "live", ack | {"command_id": "other"})
        deliver_ack(mqtt_client, "live", ack, retain=True)
        return SimpleNamespace(rc=MQTT_ERR_SUCCESS)

    mqtt_client.publish.side_effect = publish
    response = client.post("/stations/live/command", json={"action": "led_on"})
    assert response.status_code == 200
    command_id = json.loads(mqtt_client.publish.call_args.args[1])["command_id"]
    assert response.json() == {"command_id": command_id, "result": "timeout"}
    deliver_ack(mqtt_client, "live", {"command_id": command_id, "result": "success"})
    assert not command_station._pending


@pytest.mark.parametrize("connected", [False, True])
def test_command_handles_mqtt_unavailable(client, command_station, connected):
    mqtt_client = command_station.client
    mqtt_client.is_connected.return_value = connected
    mqtt_client.publish.return_value = SimpleNamespace(rc=MQTT_ERR_NO_CONN)

    response = client.post("/stations/live/command", json={"action": "buzzer_beep"})
    assert (response.status_code, response.json()) == (503, {"detail": "MQTT unavailable"})
    assert mqtt_client.publish.call_count == int(connected)
    assert not command_station._pending


@pytest.mark.parametrize(("device", "payload", "status"), [
    ("unknown", {"action": "led_on"}, 404),
    ("empty", {"action": "led_on"}, 409),
    ("expired", {"action": "led_on"}, 409),
    ("disconnected", {"action": "led_on"}, 409),
    (f"{DEMO_PREFIX}1", {"action": "led_on"}, 409),
    ("live", {"action": "servo_open"}, 422),
    ("live", {"action": "led_on", "command_id": "custom"}, 422),
])
def test_invalid_or_ineligible_commands_are_not_published(client, command_station, device, payload, status):
    response = client.post(f"/stations/{device}/command", json=payload)
    assert response.status_code == status
    command_station.client.publish.assert_not_called()


def test_recent_alerts_are_global_limited_and_ordered(client, station_db):
    with station_db.begin() as db:
        db.add_all([
            Alert(device_id="live" if i % 2 else "last-will", level=AlertLevel.WARNING, water_level=i, timestamp=NOW)
            for i in range(105)
        ])
    response = client.get("/alerts")
    assert response.status_code == 200
    alerts = response.json()
    assert {alert["device_id"] for alert in alerts} == {"live", "last-will"}
    assert [alert["water_level"] for alert in alerts] == list(range(104, 4, -1))


@pytest.mark.parametrize(("device_id", "measurements"), [
    ("live", (99.0, 2.24, 16.76)),
    ("telemetry-only", (21.0, None, None)),
    ("rain-only", (None, 0.0, 0.0)),
])
def test_history_preserves_nullable_measurements(client, device_id, measurements):
    response = client.get(f"/stations/{device_id}/history", params={"start": START, "end": NOW.isoformat()})
    assert response.status_code == 200
    reading, = response.json()
    assert reading["device_id"] == device_id
    assert (reading["water_level"], reading["rain_mm"], reading["rain_rate"]) == measurements
    assert reading["rssi"] == -55 and reading["uptime_ms"] == 4_294_967_295


def test_history_filters_station_and_includes_bounds_in_timestamp_and_id_order(client):
    response = client.get("/stations/last-will/history", params=BOUNDS)
    assert response.status_code == 200
    data = response.json()
    assert {reading["device_id"] for reading in data} == {"last-will"}
    assert [(item["timestamp"], item["water_level"], item["rain_mm"], item["rain_rate"])
            for item in data] == [
        (START, 32.0, 0.0, 0.0),
        ("2026-12-06T00:58:30Z", 38.0, None, None),
        ("2026-12-06T00:58:45Z", None, 0.56, 16.76),
        (END, 42.5, None, None),
        (END, 43.0, None, None),
    ]


def test_history_allows_equal_bounds(client):
    response = client.get("/stations/last-will/history", params={"start": END, "end": END})
    assert response.status_code == 200
    assert [item["timestamp"] for item in response.json()] == [END, END]


def test_history_accepts_exactly_24_hours(client):
    response = client.get(
        "/stations/last-will/history",
        params={"start": "2026-12-05T00:59:00Z", "end": END},
    )
    assert response.status_code == 200
    assert response.json()[-1]["timestamp"] == END


def test_unknown_station_history_returns_404(client):
    response = client.get("/stations/unknown/history", params=BOUNDS)
    assert (response.status_code, response.json()) == (404, {"detail": "Station not found"})


def test_station_without_readings_returns_empty_history(client):
    response = client.get("/stations/empty/history", params=BOUNDS)
    assert (response.status_code, response.json()) == (200, [])


@pytest.mark.parametrize("params", [
    {"start": START},
    {"end": END},
    {"start": END, "end": START},
    {"start": "2026-02-30T01:00:00Z", "end": END},
    {"start": "2026-12-06T00:58:00", "end": END},
    {"start": START, "end": "2026-12-06T00:59:00"},
    {"start": "2026-12-05T07:58:59+07:00", "end": END},
    {"start": "invalid", "end": END},
])
def test_invalid_history_range_returns_validation_details(client, params):
    response = client.get("/stations/last-will/history", params=params)
    assert response.status_code == 422
    assert response.json()["detail"]


@pytest.mark.parametrize(("error_type", "driver_error", "expected", "detail"), [
    (OperationalError, psycopg.errors.AdminShutdown, 503, "Database unavailable"),
    (OperationalError, psycopg.errors.QueryCanceled, 503, "Database unavailable"),
    (OperationalError, psycopg.errors.LockNotAvailable, 503, "Database unavailable"),
    (ProgrammingError, psycopg.errors.UndefinedTable, 500, "Internal server error"),
])
def test_station_database_errors_have_safe_responses_and_logs(
    monkeypatch, caplog, error_type, driver_error, expected, detail, admin_headers,
):
    db = Mock(spec=Session)
    secret = "postgresql://test:unit-test-secret@localhost/test"
    error = error_type("SELECT sensitive_sql", {"password": "private-param"}, driver_error(secret))
    db.execute.side_effect = db.scalar.side_effect = db.get.side_effect = error
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db)

    with TestClient(app, headers=admin_headers) as client:
        for path in ("/dashboard", "/stations/demo/history"):
            response = client.get(path, params=BOUNDS if path.endswith("/history") else None)
            assert response.status_code == expected
            assert response.json() == {"detail": detail}
    assert f"/dashboard ({error_type.__name__}, SQLSTATE {driver_error.sqlstate})" in caplog.text
    assert not any(value in caplog.text for value in (secret, "sensitive_sql", "private-param"))
