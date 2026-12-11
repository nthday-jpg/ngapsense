from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import DateTime, create_engine
from sqlalchemy.dialects.sqlite import DATETIME
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.enums import AlertLevel, RainSensorHealth, WaterSensorHealth
from app.db.session import get_db
from app.main import app
from app.models.tables import Alert, Base, Station, Telemetry
from app.services import stations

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
            Station(device_id="live", mqtt_online=True, last_heartbeat_at=NOW - timedelta(seconds=89)),
            Station(
                device_id="timed-out",
                mqtt_online=True,
                last_heartbeat_at=NOW - timedelta(seconds=90),
                status_at=NOW - timedelta(seconds=90),
            ),
            Station(
                device_id="last-will",
                mqtt_online=False,
                last_heartbeat_at=NOW - timedelta(seconds=30),
                status_at=NOW,
                fw="0.1.0",
                rssi=-72,
                uptime_ms=180_000,
                water_sensor_status=WaterSensorHealth.DEGRADED,
                rain_sensor_status=RainSensorHealth.ERROR,
            ),
            Station(device_id="telemetry-only"),
            Station(device_id="rain-only"),
            Station(device_id="retained-only", fw="0.1.0", rain_sensor_status=RainSensorHealth.HEALTHY),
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
def client(monkeypatch, station_db):
    monkeypatch.setattr(stations, "datetime", Mock(now=Mock(return_value=NOW)))

    def override_db():
        with station_db() as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, override_db)
    with TestClient(app) as http:
        yield http


def test_station_list_reports_current_connectivity(client):
    response = client.get("/stations")
    assert response.status_code == 200
    items = response.json()["items"]
    assert {item["device_id"]: item["online"] for item in items} == {
        "empty": False, "live": True, "timed-out": False, "last-will": False,
        "telemetry-only": False, "rain-only": False, "retained-only": False,
    }
    assert next(item for item in items if item["device_id"] == "live") == {
        "device_id": "live", "online": True, "last_heartbeat_at": "2026-12-06T00:58:31Z",
    }


def test_latest_returns_one_row_offline_and_preserves_null_at_timestamp_tie(client):
    response = client.get("/stations/last-will/latest")
    assert response.status_code == 200
    assert response.json() == {
        "device_id": "last-will",
        "reading": {
            "timestamp": "2026-12-06T00:59:45Z", "water_level": None, "rain_mm": 1.96,
            "rain_rate": 16.76, "rssi": -55, "uptime_ms": 4_294_967_295,
        },
    }


def test_recent_alerts_are_global_limited_and_ordered(client, station_db):
    with station_db.begin() as db:
        db.add_all([
            Alert(device_id="live" if i % 2 else "last-will", level=AlertLevel.WARNING, water_level=i, timestamp=NOW)
            for i in range(105)
        ])
    response = client.get("/alerts")
    assert response.status_code == 200
    alerts = response.json()["items"]
    assert {alert["device_id"] for alert in alerts} == {"live", "last-will"}
    assert [alert["water_level"] for alert in alerts] == list(range(104, 4, -1))


@pytest.mark.parametrize(("device_id", "measurements"), [
    ("live", (99.0, 2.24, 16.76)),
    ("telemetry-only", (21.0, None, None)),
    ("rain-only", (None, 0.0, 0.0)),
])
def test_latest_and_history_preserve_reading_fields(client, device_id, measurements):
    response = client.get(f"/stations/{device_id}/latest")
    assert response.status_code == 200
    latest = response.json()
    assert latest["device_id"] == device_id
    reading = latest["reading"]
    assert (reading["water_level"], reading["rain_mm"], reading["rain_rate"]) == measurements

    history = client.get(f"/stations/{device_id}/history", params={"start": START, "end": NOW.isoformat()})
    assert history.status_code == 200
    assert history.json() == {"device_id": device_id, "items": [reading]}


def test_history_filters_station_and_includes_bounds_in_timestamp_and_id_order(client):
    response = client.get("/stations/last-will/history", params=BOUNDS)
    assert response.status_code == 200
    data = response.json()
    assert data["device_id"] == "last-will"
    assert [(item["timestamp"], item["water_level"], item["rain_mm"], item["rain_rate"])
            for item in data["items"]] == [
        (START, 32.0, 0.0, 0.0),
        ("2026-12-06T00:58:30Z", 38.0, None, None),
        ("2026-12-06T00:58:45Z", None, 0.56, 16.76),
        (END, 42.5, None, None),
        (END, 43.0, None, None),
    ]


def test_history_allows_equal_bounds_and_utc_offset(client):
    response = client.get(
        "/stations/last-will/history",
        params={"start": "2026-12-06T07:59:00+07:00", "end": "2026-12-05T19:59:00-05:00"},
    )
    assert response.status_code == 200
    assert [item["timestamp"] for item in response.json()["items"]] == [END, END]


def test_history_accepts_exactly_24_hours(client):
    response = client.get(
        "/stations/last-will/history",
        params={"start": "2026-12-05T07:59:00+07:00", "end": END},
    )
    assert response.status_code == 200
    assert response.json()["items"][-1]["timestamp"] == END


def test_status_preserves_metadata_after_offline_status(client):
    response = client.get("/stations/last-will/status")
    assert response.status_code == 200
    assert response.json() == {
        "device_id": "last-will", "online": False, "last_heartbeat_at": "2026-12-06T00:59:30Z",
        "fw": "0.1.0", "uptime_ms": 180_000, "rssi": -72,
        "sensors": {"water_level": "DEGRADED", "rain": "ERROR"}, "timestamp": "2026-12-06T01:00:00Z",
    }


def test_heartbeat_expiry_and_retained_status(client):
    assert client.get("/stations/live/status").json()["online"] is True
    timed_out = client.get("/stations/timed-out/status").json()
    assert timed_out["online"] is False
    assert timed_out["last_heartbeat_at"] == "2026-12-06T00:58:30Z"
    assert timed_out["timestamp"] == "2026-12-06T00:58:30Z"
    retained_only = client.get("/stations/retained-only/status").json()
    assert retained_only["online"] is False
    assert retained_only["last_heartbeat_at"] is None
    assert retained_only["timestamp"] is None
    assert retained_only["sensors"] == {"water_level": None, "rain": "HEALTHY"}


def test_telemetry_alone_never_supplies_status(client):
    response = client.get("/stations/telemetry-only/status")
    assert response.status_code == 200
    assert response.json() == {
        "device_id": "telemetry-only", "online": False, "last_heartbeat_at": None,
        "fw": None, "uptime_ms": None, "rssi": None,
        "sensors": {"water_level": None, "rain": None}, "timestamp": None,
    }


def test_alerts_are_station_specific_and_newest_first(client):
    response = client.get("/stations/last-will/alerts")
    assert response.status_code == 200
    assert response.json() == {"items": [
        {"device_id": "last-will", "level": "warning", "water_level": 51.0, "timestamp": "2026-12-06T00:59:30Z"},
        {"device_id": "last-will", "level": "watch", "water_level": 32.0, "timestamp": START},
    ]}


def test_alerts_return_only_100_latest_with_timestamp_ties(client, station_db):
    with station_db.begin() as db:
        db.add_all(
            Alert(
                device_id="live", level=AlertLevel.DANGER, water_level=80 + number,
                timestamp=NOW + timedelta(seconds=number // 2),
            )
            for number in range(105)
        )

    response = client.get("/stations/live/alerts")
    assert response.status_code == 200
    assert [item["water_level"] for item in response.json()["items"]] == list(range(184, 84, -1))


@pytest.mark.parametrize("resource", ["latest", "status", "history", "alerts"])
def test_unknown_station_returns_404(client, resource):
    params = BOUNDS if resource == "history" else None
    response = client.get(f"/stations/unknown/{resource}", params=params)
    assert response.status_code == 404
    assert response.json() == {"detail": "Station not found"}


def test_station_without_readings_or_alerts(client):
    latest = client.get("/stations/empty/latest")
    assert latest.status_code == 200
    assert latest.json() == {"device_id": "empty", "reading": None}
    history = client.get("/stations/empty/history", params=BOUNDS)
    assert history.status_code == 200
    assert history.json() == {"device_id": "empty", "items": []}
    alerts = client.get("/stations/empty/alerts")
    assert alerts.status_code == 200
    assert alerts.json() == {"items": []}


@pytest.mark.parametrize("params", [
    {"start": START},
    {"end": END},
    {"start": END, "end": START},
    {"start": "2026-02-30T01:00:00Z", "end": END},
    {"start": "2026-12-06T00:58:00", "end": END},
    {"start": START, "end": "2026-12-06T00:59:00"},
    {"start": "0001-01-01T00:00:00+07:00", "end": END},
    {"start": "2026-12-05T07:58:59+07:00", "end": END},
    {"start": "invalid", "end": END},
])
def test_invalid_history_range_returns_validation_details(client, params):
    response = client.get("/stations/last-will/history", params=params)
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list)


@pytest.mark.parametrize(("error_type", "driver_error", "expected", "detail"), [
    (OperationalError, psycopg.errors.AdminShutdown, 503, "Database unavailable"),
    (OperationalError, psycopg.errors.QueryCanceled, 503, "Database unavailable"),
    (OperationalError, psycopg.errors.LockNotAvailable, 503, "Database unavailable"),
    (ProgrammingError, psycopg.errors.UndefinedTable, 500, "Internal server error"),
])
def test_station_database_errors_have_safe_responses_and_logs(
    monkeypatch, caplog, error_type, driver_error, expected, detail,
):
    db = Mock(spec=Session)
    secret = "postgresql://test:unit-test-secret@localhost/test"
    error = error_type("SELECT sensitive_sql", {"password": "private-param"}, driver_error(secret))
    db.execute.side_effect = db.scalar.side_effect = db.get.side_effect = error
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db)

    with TestClient(app) as client:
        for path in ("", "/demo/latest", "/demo/status", "/demo/history", "/demo/alerts"):
            params = BOUNDS if path.endswith("/history") else None
            response = client.get(f"/stations{path}", params=params)
            assert response.status_code == expected
            assert response.json() == {"detail": detail}
        assert client.get("/health").status_code == 200
    assert f"/stations/{{device_id}}/latest ({error_type.__name__}, SQLSTATE {driver_error.sqlstate})" in caplog.text
    assert not any(value in caplog.text for value in (secret, "sensitive_sql", "private-param"))
