import json
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import pytest
from streamlit.testing.v1 import AppTest

FRONTEND = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 7, 6, 10, tzinfo=UTC)


def sample(timestamp, water_level=None, rain_mm=None, rain_rate=None):
    return {
        "timestamp": f"2026-12-07T{timestamp}Z",
        "water_level": water_level,
        "rain_mm": rain_mm,
        "rain_rate": rain_rate,
        "rssi": -58,
        "uptime_ms": 100_000,
    }


READINGS = [
    sample("06:01:08", rain_mm=0.0, rain_rate=0.0),
    sample("06:00:06", 10.0, 0.28, 16.8),
    sample("06:00:11", rain_mm=0.56, rain_rate=16.8),
    sample("06:00:16", 11.0),
    sample("06:00:31", 12.0, 0.56, 16.8),
    sample("06:00:47", 12.0, 0.56, 16.8),
]
LATEST = sample("06:05:09", 12.0, 0.0, 0.0)



@pytest.fixture
def sample_reading():
    return sample


@pytest.fixture
def api(monkeypatch):
    monkeypatch.syspath_prepend(str(FRONTEND))
    monkeypatch.setenv("API_BASE_URL", "http://127.0.0.1:8000")
    from services import api

    return api


@pytest.fixture
def dashboard(api, monkeypatch):
    from components import dashboard, history
    from services import monitoring

    snapshots = [
        {"device_id": device, "online": device == "station-1", "last_heartbeat_at": None}
        for device in ("station-1", "station-2")
    ]
    state = {
        "stations": snapshots, "clock": 100, "history": READINGS, "latest": LATEST,
        "latest_by_device": {}, "sensors": {"water_level": None, "rain": None}, "status_timestamp": None,
        "mqtt": {"connected": False, "subscribed": False}, "database": "connected",
        "alerts": [], "water_alerts": {}, "http_errors": {}, "transport_errors": set(), "unavailable": False,
    }
    requests = []

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return (NOW + timedelta(seconds=state["clock"] - 100)).astimezone(tz)

    monkeypatch.setattr(history, "datetime", Clock)
    monkeypatch.setattr(dashboard, "datetime", Clock)
    monkeypatch.setattr(monitoring, "datetime", Clock)
    monkeypatch.setattr(monitoring, "monotonic", lambda: state["clock"])

    def open_url(request, *, timeout):
        url = urlsplit(request.full_url)
        requests.append(url)
        if state["unavailable"] or url.path in state["transport_errors"]:
            raise URLError("connection refused")
        if url.path in state["http_errors"]:
            raise HTTPError(request.full_url, state["http_errors"][url.path], "", {}, BytesIO())

        if url.path == "/dashboard":
            body = {"items": [
                station | {
                    "reading": state["latest_by_device"].get(station["device_id"], state["latest"]),
                    "fw": "test", "rssi": None, "uptime_ms": None,
                    "sensors": state["sensors"], "timestamp": state["status_timestamp"],
                }
                for station in state["stations"]
            ]}
        elif url.path == "/alerts":
            body = {"items": state["alerts"]}
        elif url.path == "/health/db":
            body = {"database": state["database"]}
            if state["database"] != "connected":
                raise HTTPError(request.full_url, 503, "", {}, BytesIO(json.dumps(body).encode()))
        elif url.path == "/health/mqtt":
            body = state["mqtt"]
            if not body["connected"]:
                raise HTTPError(request.full_url, 503, "", {}, BytesIO(json.dumps(body).encode()))
        else:
            device, endpoint = url.path.split("/")[-2:]
            if endpoint == "water-alert":
                if request.get_method() == "PUT":
                    state["water_alerts"][device] = json.loads(request.data)["threshold_cm"]
                body = {"threshold_cm": state["water_alerts"].get(device), "email_configured": True}
            elif endpoint == "history":
                params = parse_qs(url.query)
                start, end = (datetime.fromisoformat(params[key][0]) for key in ("start", "end"))
                body = {"device_id": device, "items": [
                    item for item in state["history"] if start <= datetime.fromisoformat(item["timestamp"]) <= end
                ]}
            else:
                raise AssertionError(url.path)
        return BytesIO(json.dumps(body).encode())

    monkeypatch.setattr(api, "urlopen", open_url)
    return AppTest.from_file(FRONTEND / "app.py"), state, requests
