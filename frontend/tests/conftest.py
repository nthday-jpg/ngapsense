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
TEST_TOKEN = "test-access-token"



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
        {"device_id": device, "online": device == "station-1", "last_heartbeat_at": None}
        for device in ("station-1", "station-2")
    ]
    state = {
        "stations": snapshots, "clock": 100, "history": READINGS, "latest": LATEST,
        "latest_by_device": {},
        "alerts": [], "water_alerts": {}, "http_errors": {}, "transport_errors": set(), "unavailable": False,
        "commands": [], "command_result": {"result": "success"},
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

    def open_url(request, *, timeout):
        url = urlsplit(request.full_url)
        requests.append(url)
        authorization = request.get_header("Authorization")
        if url.path in {"/auth/login", "/auth/register"}:
            assert authorization is None and request.get_method() == "POST"
        else:
            assert authorization in {f"Bearer {TEST_TOKEN}", "Bearer other-test-token"}
        if state["unavailable"] or url.path in state["transport_errors"]:
            raise URLError("connection refused")
        if url.path in state["http_errors"]:
            raise HTTPError(request.full_url, state["http_errors"][url.path], "", {}, BytesIO())

        if url.path == "/auth/register":
            payload = json.loads(request.data)
            assert payload == {
                "username": "admin", "password": "valid-password", "registration_key": "test-key",
                "email": "admin@example.com",
            }
            state["emails"][payload["username"]] = payload["email"]
            body = {"username": payload["username"]}
        elif url.path == "/auth/login":
            payload = json.loads(request.data)
            assert set(payload) == {"username", "password"}
            if payload["password"] != "valid-password":
                raise HTTPError(request.full_url, 401, "", {}, BytesIO())
            token = TEST_TOKEN if payload["username"] == "admin" else "other-test-token"
            body = {"access_token": token, "token_type": "bearer", "email": state["emails"].get(payload["username"], "")}
        elif url.path == "/auth/email":
            assert request.get_method() == "PUT"
            body = json.loads(request.data)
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
            assert request.get_method() == "POST" and 25 < timeout <= 30
            assert request.get_header("Content-type") == "application/json"
            state["chat_requests"].append(json.loads(request.data))
            body = {"answer": "Mực nước gần nhất là 12 cm.", "sql": "SELECT water_level FROM public.telemetry LIMIT 1"}
        else:
            device, endpoint = url.path.split("/")[-2:]
            if endpoint == "water-alert":
                if request.get_method() == "PUT":
                    state["water_alerts"][device] = json.loads(request.data)
                defaults = {"watch_cm": 10.0, "warning_cm": 30.0, "danger_cm": 45.0}
                body = state["water_alerts"].get(device, defaults) | {"current_level": 0}
            elif endpoint == "command":
                assert request.get_method() == "POST" and timeout > 3
                assert request.get_header("Content-type") == "application/json"
                payload = json.loads(request.data)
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
        return BytesIO(json.dumps(body).encode())

    monkeypatch.setattr(api, "urlopen", open_url)
    return AppTest.from_file(FRONTEND / "app.py"), state, requests


@pytest.fixture
def dashboard(dashboard_session):
    app, _, _ = dashboard_session
    app.session_state["access_token"] = TEST_TOKEN
    app.session_state["username"] = "admin"
    app.session_state["email"] = ""
    return dashboard_session
