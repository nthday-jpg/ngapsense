import json
from datetime import UTC, datetime, timedelta, timezone
from io import BytesIO
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import pytest


def test_snapshot_endpoints_return_contract_values(api, monkeypatch):
    requests = []
    reading = {
        "timestamp": "2026-12-07T06:00:00Z", "water_level": None, "rain_mm": 0, "rain_rate": 0,
        "rssi": None, "uptime_ms": 0,
    }
    station = {
        "device_id": "station-1", "online": True, "last_heartbeat_at": None, "fw": None,
        "rssi": None, "uptime_ms": 0, "sensors": {"water_level": None, "rain": None},
        "timestamp": None, "reading": reading,
    }
    items = [station, station | {"device_id": "empty", "online": False, "reading": None}]
    alerts = [{
        "device_id": "station-1", "level": "warning", "water_level": 0, "timestamp": reading["timestamp"],
    }]

    def open_url(request, *, timeout):
        assert timeout == 7 and request.get_method() == "GET"
        requests.append(request.full_url)
        return BytesIO(json.dumps({"items": items if request.full_url.endswith("/dashboard") else alerts}).encode())

    monkeypatch.setattr(api, "API_BASE_URL", "http://127.0.0.1:8030")
    monkeypatch.setattr(api, "urlopen", open_url)
    assert api.get_dashboard() == items
    assert api.get_alerts() == alerts
    assert requests == ["http://127.0.0.1:8030/dashboard", "http://127.0.0.1:8030/alerts"]


def test_history_url_encodes_station_and_sends_utc_bounds(api, monkeypatch):
    zone = timezone(timedelta(hours=7))
    start = datetime(2026, 12, 7, 13, tzinfo=zone)
    end = start + timedelta(hours=1)

    def open_url(request, *, timeout):
        url = urlsplit(request.full_url)
        assert url.path == "/stations/station%2Ftest%20%23/history"
        assert parse_qs(url.query) == {
            "start": ["2026-12-07T06:00:00+00:00"], "end": ["2026-12-07T07:00:00+00:00"],
        }
        return BytesIO(b'{"device_id":"station/test #","items":[]}')

    monkeypatch.setattr(api, "urlopen", open_url)
    assert api.get_history("station/test #", start, end)["items"] == []


@pytest.mark.parametrize("threshold", [0, None])
def test_save_water_alert_uses_put_with_json(api, monkeypatch, threshold):
    def open_url(request, *, timeout):
        assert request.full_url.endswith("/stations/station-1/water-alert")
        assert request.get_method() == "PUT"
        assert request.get_header("Content-type") == "application/json"
        assert json.loads(request.data) == {"threshold_cm": threshold}
        return BytesIO(json.dumps({"threshold_cm": threshold, "email_configured": False}).encode())

    monkeypatch.setattr(api, "urlopen", open_url)
    assert api.save_water_alert("station-1", threshold) == {"threshold_cm": threshold, "email_configured": False}


@pytest.mark.parametrize(("failure", "code"), [
    (TimeoutError(), "timeout"),
    (URLError(TimeoutError()), "timeout"),
    (URLError("connection refused"), "connection"),
    (ConnectionResetError(), "interrupted"),
    (HTTPError("http://localhost", 503, "", {}, BytesIO(b'{"detail":"Database unavailable"}')), 503),
    (HTTPError("http://localhost", 404, "", {}, BytesIO()), 404),
])
def test_http_and_transport_errors(api, monkeypatch, failure, code):
    def open_url(*args, **kwargs):
        raise failure

    monkeypatch.setattr(api, "urlopen", open_url)
    with pytest.raises(api.ApiError) as error:
        api.get_dashboard()
    assert error.value.code == code


@pytest.mark.parametrize("raw", [b"{", b"\xff", b"[]"])
def test_invalid_json_response(api, monkeypatch, raw):
    monkeypatch.setattr(api, "urlopen", lambda *args, **kwargs: BytesIO(raw))
    with pytest.raises(api.ApiError) as error:
        api.get_dashboard()
    assert error.value.code == "response"


@pytest.mark.parametrize(("endpoint", "path", "payload"), [
    ("get_database_health", "/health/db", {"database": "unavailable"}),
    ("get_mqtt_health", "/health/mqtt", {"connected": False, "subscribed": False}),
])
def test_health_endpoints_read_503_response(api, monkeypatch, endpoint, path, payload):
    def open_url(request, *, timeout):
        assert request.full_url.endswith(path)
        raise HTTPError(request.full_url, 503, "", {}, BytesIO(json.dumps(payload).encode()))

    monkeypatch.setattr(api, "urlopen", open_url)
    assert getattr(api, endpoint)() == payload
