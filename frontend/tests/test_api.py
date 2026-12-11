import json
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 7, 6, tzinfo=UTC)
READING = {
    "timestamp": NOW.isoformat(), "water_level": 0, "rain_mm": 0, "rain_rate": 0,
    "rssi": -55, "uptime_ms": 120_000,
}
ALERT = {"timestamp": NOW.isoformat(), "water_level": 0, "device_id": "station-1"}
STATION = {"device_id": "station-1", "online": True, "last_heartbeat_at": NOW.isoformat()}


@pytest.fixture
def api(monkeypatch):
    monkeypatch.syspath_prepend(str(FRONTEND))
    from services import api

    return api


@pytest.mark.parametrize(("function", "payload"), [
    ("get_stations", []),
    ("get_stations", {"items": {}}),
    ("get_stations", {"items": [{"device_id": "station-1", "online": True}]}),
    ("get_stations", {"items": [STATION | {"device_id": 1}]}),
    ("get_stations", {"items": [STATION | {"device_id": "\ud800"}]}),
    ("get_stations", {"items": [STATION | {"online": 1}]}),
    ("get_stations", {"items": [STATION | {"last_heartbeat_at": "2026-12-07T06:00:00"}]}),
    ("get_mqtt_health", {"connected": True}),
    ("get_mqtt_health", {"connected": True, "subscribed": 1}),
    ("get_mqtt_health", {"connected": False, "subscribed": True}),
    ("get_database_health", {"database": "unknown"}),
    ("get_database_health", {"database": "schema_incomplete", "missing_tables": "telemetry", "detail": "init_db"}),
    ("get_database_health", {"database": "schema_incomplete", "missing_tables": ["telemetry"]}),
    ("get_status", STATION | {"rssi": None, "sensors": []}),
    ("get_status", STATION | {"rssi": None, "sensors": {"water_level": "HEALTHY"}}),
    ("get_status", STATION | {"rssi": None, "sensors": {"water_level": [], "rain": None}}),
    ("get_status", STATION | {"rssi": True, "sensors": {"water_level": None, "rain": None}}),
    ("get_latest", {"device_id": "station-1"}),
    ("get_latest", {"device_id": "station-2", "reading": READING}),
    ("get_latest", {"device_id": "station-1", "reading": []}),
    ("get_latest", {"device_id": "station-1", "reading": READING | {"rain_rate": None}}),
    ("get_history", {"device_id": "station-1", "items": None}),
    ("get_history", {"device_id": "station-2", "items": []}),
    ("get_history", {"device_id": "station-1", "items": [None]}),
    ("get_history", {"device_id": "station-1", "items": [READING | {"rain_mm": None}]}),
    ("get_history", {"device_id": "station-1", "items": [READING | {"timestamp": "2026-12-07T06:00:00"}]}),
    ("get_history", {"device_id": "station-1", "items": [READING | {"timestamp": "invalid"}]}),
    ("get_history", {"device_id": "station-1", "items": [READING | {"water_level": None, "rain_mm": None, "rain_rate": None}]}),
    ("get_latest", {"device_id": "station-1", "reading": READING | {"rssi": True}}),
    ("get_latest", {"device_id": "station-1", "reading": READING | {"uptime_ms": -1}}),
    ("get_latest", {"device_id": "station-1", "reading": {k: v for k, v in READING.items() if k != "rain_rate"}}),
    ("get_alerts", {"items": [ALERT]}),
    ("get_alerts", {"items": [ALERT | {"level": {}}]}),
    ("get_alerts", {"items": [{"device_id": "station-1", "level": "watch", "water_level": 0}]}),
])
def test_malformed_api_response_returns_api_error(api, monkeypatch, function, payload):
    monkeypatch.setattr(api, "urlopen", lambda *args, **kwargs: BytesIO(json.dumps(payload).encode()))
    args = () if function in {"get_stations", "get_mqtt_health", "get_database_health"} else ("station-1",)
    if function == "get_history":
        args += (NOW - timedelta(hours=1), NOW)

    with pytest.raises(api.ApiError) as exc:
        getattr(api, function)(*args)
    assert exc.value.code == "response"


@pytest.mark.parametrize("field", ["water_level", "rain_mm", "rain_rate"])
@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf"), False, "0", -1, 10**400])
def test_invalid_measurement_values_are_rejected(api, monkeypatch, field, value):
    payload = {"device_id": "station-1", "reading": READING | {field: value}}
    monkeypatch.setattr(api, "urlopen", lambda *args, **kwargs: BytesIO(json.dumps(payload).encode()))
    with pytest.raises(api.ApiError) as exc:
        api.get_latest("station-1")
    assert exc.value.code == "response"


def test_latest_and_history_accept_unified_readings_without_changing_null_or_zero(api, monkeypatch):
    water_only = READING | {"rain_mm": None, "rain_rate": None}
    rain_only = READING | {"water_level": None, "rssi": None, "uptime_ms": None}
    latest = {"device_id": "station-1", "reading": rain_only}
    history = {"device_id": "station-1", "items": [READING, water_only, rain_only]}
    empty = {"device_id": "station-1", "reading": None}
    payloads = iter((latest, history, empty))
    monkeypatch.setattr(api, "urlopen", lambda *args, **kwargs: BytesIO(json.dumps(next(payloads)).encode()))
    assert api.get_latest("station-1") == latest
    assert api.get_history("station-1", NOW - timedelta(hours=1), NOW) == history
    assert api.get_latest("station-1") == empty


def test_base_url_precedence(api, monkeypatch, tmp_path):
    monkeypatch.delenv("API_BASE_URL", raising=False)
    env_file = tmp_path / ".env"
    monkeypatch.setattr(api, "ENV_FILE", env_file)
    assert api.load_base_url() == "http://127.0.0.1:8000"
    env_file.write_text("API_BASE_URL=http://localhost:8010/\n", encoding="utf-8")
    assert api.load_base_url() == "http://localhost:8010"
    monkeypatch.setenv("API_BASE_URL", "http://localhost:8020/")
    assert api.load_base_url() == "http://localhost:8020"


def test_requests_use_initialized_base_url(api, monkeypatch):
    monkeypatch.setattr(api, "API_BASE_URL", "http://localhost:8030")
    urls = []

    def open_url(request, *, timeout):
        urls.append(request.full_url)
        return BytesIO(b'{"items": []}')

    monkeypatch.setattr(api, "urlopen", open_url)
    api.get_stations()
    monkeypatch.setenv("API_BASE_URL", "http://localhost:8040")
    api.get_stations()
    assert urls == ["http://localhost:8030/stations"] * 2
