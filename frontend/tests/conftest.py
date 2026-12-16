import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from streamlit.testing.v1 import AppTest

FRONTEND = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 7, 6, 10, tzinfo=UTC)


def sample(timestamp, water_level=None, rain_mm=None, rain_rate=None):
    return {
        "device_id": "station-1",
        "timestamp": f"2026-12-07T{timestamp}Z",
        "water_level": water_level,
        "rain_mm": rain_mm,
        "rain_rate": rain_rate,
        "rssi": -58,
        "uptime_ms": 100_000,
    }


READINGS = [
    sample("06:00:06", 10.0, 0.28, 16.8),
    sample("06:00:11", rain_mm=0.56, rain_rate=16.8),
    sample("06:00:16", 11.0),
    sample("06:00:31", 12.0, 0.56, 16.8),
    sample("06:00:47", 12.0, 0.56, 16.8),
    sample("06:01:08", rain_mm=0.0, rain_rate=0.0),
]
LATEST = sample("06:05:09", 12.0, 0.0, 0.0)
TEST_USER_ID = 1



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
def dashboard_session(api, monkeypatch):
    from components import dashboard, forecast, history
    from services import monitoring

    snapshots = [
        {"device_id": device, "online": device == "station-1", "last_seen_at": None}
        for device in ("station-1", "station-2")
    ]
    state = {
        "stations": snapshots, "clock": 100, "history": READINGS, "latest": LATEST,
        "latest_by_device": {},
        "alerts": [], "water_alerts": {}, "http_errors": {}, "transport_errors": set(), "unavailable": False,
        "commands": [], "command_result": {"result": "success", "error": ""},
        "chat_requests": [], "emails": {"admin": ""},
    }
    requests = []

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return (NOW + timedelta(seconds=state["clock"] - 100)).astimezone(tz)

    monkeypatch.setattr(history, "datetime", Clock)
    monkeypatch.setattr(dashboard, "datetime", Clock)
    monkeypatch.setattr(forecast, "datetime", Clock)
    monkeypatch.setattr(monitoring, "datetime", Clock)
    monkeypatch.setattr(monitoring, "monotonic", lambda: state["clock"])

    def respond(request):
        url = urlsplit(str(request.url))
        requests.append(url)
        assert "Authorization" not in request.headers
        timeout = request.extensions["timeout"]["read"]
        if state["unavailable"] or url.path in state["transport_errors"]:
            raise httpx.ConnectError("connection refused", request=request)
        if url.path in state["http_errors"]:
            return httpx.Response(state["http_errors"][url.path], json={})

        if url.path == "/auth/register":
            payload = json.loads(request.content)
            assert payload == {
                "username": "admin", "password": "valid-password", "registration_key": "test-key",
                "email": "admin@example.com",
            }
            state["emails"][payload["username"]] = payload["email"]
            body = {"username": payload["username"]}
        elif url.path == "/auth/login":
            payload = json.loads(request.content)
            assert set(payload) == {"username", "password"}
            if payload["password"] != "valid-password":
                return httpx.Response(401, json={})
            username = payload["username"]
            user_id = TEST_USER_ID if username == "admin" else 2
            body = {"user_id": user_id, "username": username, "email": state["emails"].get(username, "")}
        elif url.path == "/auth/email":
            assert request.method == "PUT"
            body = json.loads(request.content)
            assert body.pop("user_id") == TEST_USER_ID
            assert set(body) == {"email"}
            state["emails"]["admin"] = body["email"]
        elif url.path == "/dashboard":
            body = []
            for station in state["stations"]:
                device_id = station["device_id"]
                reading = state["latest_by_device"].get(device_id, state["latest"])
                body.append({"current_level": 0} | station | {
                    "reading": reading | {"device_id": device_id} if reading is not None else None,
                })
        elif url.path == "/alerts":
            body = state["alerts"]
        elif url.path == "/chat":
            assert request.method == "POST" and timeout == 75
            assert request.headers["content-type"] == "application/json"
            state["chat_requests"].append(json.loads(request.content))
            body = {"answer": "Mực nước gần nhất là 12 cm."}
        else:
            device, endpoint = url.path.split("/")[-2:]
            if endpoint == "water-alert":
                if request.method == "PUT":
                    state["water_alerts"][device] = json.loads(request.content)
                defaults = {"watch_cm": 10.0, "warning_cm": 30.0, "danger_cm": 45.0}
                body = state["water_alerts"].get(device, defaults) | {"current_level": 0}
            elif endpoint == "command":
                assert request.method == "POST" and timeout > 3
                assert request.headers["content-type"] == "application/json"
                payload = json.loads(request.content)
                assert set(payload) == {"action"}
                state["commands"].append((device, payload["action"]))
                body = {"command_id": "test-command", **state["command_result"]}
            elif endpoint == "history":
                params = parse_qs(url.query)
                start, end = (datetime.fromisoformat(params[key][0]) for key in ("start", "end"))
                body = [
                    item | {"device_id": device}
                    for item in state["history"] if start <= datetime.fromisoformat(item["timestamp"]) <= end
                ]
            else:
                raise AssertionError(url.path)
        return httpx.Response(200, json=body)

    def request(method, url, **kwargs):
        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            return client.request(method, url, **kwargs)

    monkeypatch.setattr(api.httpx, "request", request)
    return AppTest.from_file(FRONTEND / "app.py"), state, requests


@pytest.fixture
def dashboard(dashboard_session):
    app, _, _ = dashboard_session
    app.session_state["user_id"] = TEST_USER_ID
    app.session_state["username"] = "admin"
    app.session_state["email"] = ""
    return dashboard_session
