from datetime import datetime, timedelta, timezone

import httpx
import pytest


@pytest.fixture
def respond(api, monkeypatch):
    def install(handler):
        def request(method, url, **kwargs):
            with httpx.Client(transport=httpx.MockTransport(handler)) as client:
                return client.request(method, url, **kwargs)
        monkeypatch.setattr(api.httpx, "request", request)
    return install


def test_dashboard_returns_stations_and_alerts(api, respond):
    reading = {"timestamp": "2026-12-07T06:00:00Z", "water_level": None, "rain_mm": 0, "rain_rate": 0}
    station = {"device_id": "station-1", "online": True, "reading": reading}
    alerts = [{"device_id": "station-1", "level": 2, "water_level": 10}]
    payload = {"stations": [station], "alerts": alerts}

    def handler(request):
        assert request.url.path == "/dashboard" and request.method == "GET" and "Authorization" not in request.headers
        return httpx.Response(200, json=payload)

    respond(handler)
    assert api.get_dashboard() == payload


def test_history_url_encodes_station_and_utc_bounds(api, respond):
    zone = timezone(timedelta(hours=7))
    start = datetime(2026, 12, 7, 13, tzinfo=zone)
    end = start + timedelta(days=30)

    def handler(request):
        assert request.url.raw_path.startswith(b"/stations/station%20%23/history?")
        assert dict(request.url.params) == {
            "start": "2026-12-07T06:00:00+00:00", "end": "2027-01-06T06:00:00+00:00",
        }
        return httpx.Response(200, json=[])

    respond(handler)
    assert api.get_history("station #", start, end) == []


@pytest.mark.parametrize(("status", "body", "code"), [
    (503, b"{}", 503), (404, b"{}", 404), (200, b"{", "response"),
])
def test_http_and_json_errors(api, respond, status, body, code):
    respond(lambda request: httpx.Response(status, content=body))
    with pytest.raises(api.ApiError) as error:
        api.get_dashboard()
    assert error.value.code == code


def test_transport_errors(api, respond):
    def handler(request):
        raise httpx.ConnectError("connection refused", request=request)

    respond(handler)
    with pytest.raises(api.ApiError) as error:
        api.get_dashboard()
    assert error.value.code == "connection"
