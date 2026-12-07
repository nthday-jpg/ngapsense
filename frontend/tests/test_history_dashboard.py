import json
from datetime import UTC, date, datetime, time, timedelta
from io import BytesIO
from pathlib import Path
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit

import pytest
from streamlit.testing.v1 import AppTest

FRONTEND = Path(__file__).resolve().parents[1]
WATER = [{"timestamp": "2026-12-07T06:00:06Z", "water_level": 12.0}]
RAIN = [
    {"timestamp": "2026-12-07T06:00:40Z", "rain_mm": 0.0, "rain_rate": 0.0},
    {"timestamp": "2026-12-07T06:00:08Z", "rain_mm": 0.28, "rain_rate": 16.8},
]


@pytest.fixture
def dashboard(monkeypatch):
    monkeypatch.syspath_prepend(str(FRONTEND))
    monkeypatch.setenv("API_BASE_URL", "http://127.0.0.1:18004")
    from services import api

    stations = [
        {"device_id": device, "online": False, "last_heartbeat_at": None}
        for device in ("station-1", "station-2")
    ]
    state = {"history": {"water": WATER, "rain": RAIN}, "unavailable": False}
    requests = []

    def open_url(request, *, timeout):
        url = urlsplit(request.full_url)
        requests.append(url)
        if state["unavailable"]:
            raise URLError("connection refused")
        device, endpoint = url.path.split("/")[-2:]
        if url.path == "/health":
            body = {"status": "ok"}
        elif url.path == "/stations":
            body = {"items": stations}
        elif endpoint == "status":
            body = next(station for station in stations if station["device_id"] == device) | {
                "rssi": None, "sensors": {"water_level": None, "rain": None},
            }
        elif endpoint == "latest":
            body = {"water": WATER[-1], "rain": RAIN[0]}
        elif endpoint == "alerts":
            body = {"items": []}
        elif endpoint == "history":
            body = {"device_id": device} | state["history"]
        else:
            raise AssertionError(url.path)
        return BytesIO(json.dumps(body).encode())

    monkeypatch.setattr(api, "urlopen", open_url)
    return AppTest.from_file(FRONTEND / "app.py"), state, requests


def history_requests(requests):
    return [url for url in requests if url.path.endswith("/history")]


def bounds(url):
    params = parse_qs(url.query)
    return datetime.fromisoformat(params["start"][0]), datetime.fromisoformat(params["end"][0])


def test_history_refresh_is_independent_of_live_dashboard(dashboard):
    app, _, requests = dashboard
    app.run()
    start, end = bounds(history_requests(requests)[0])
    assert start.tzinfo is UTC and end.tzinfo is UTC
    assert end - start == timedelta(hours=1)

    app.button[0].click().run()
    assert len(history_requests(requests)) == 1
    app.selectbox[0].select("station-2").run()
    assert len(history_requests(requests)) == 2
    assert history_requests(requests)[-1].path == "/stations/station-2/history"
    app.selectbox[1].select("24 giờ gần nhất").run()
    start, end = bounds(history_requests(requests)[-1])
    assert end - start == timedelta(hours=24)
    app.button[1].click().run()
    assert len(history_requests(requests)) == 4
    assert app.selectbox[0].value == "station-2"
    assert app.metric[0].value == "12.00 cm"
    assert not app.exception


def test_custom_bounds_use_vietnam_time_and_reject_invalid_ranges(dashboard):
    app, _, requests = dashboard
    app.run().selectbox[1].select("Tùy chỉnh").run()
    for widget in app.date_input:
        widget.set_value(date(2026, 12, 7))
    app.time_input[0].set_value(time(13))
    app.time_input[1].set_value(time(14))
    app.button[2].click().run()
    assert bounds(history_requests(requests)[-1]) == (
        datetime(2026, 12, 7, 6, tzinfo=UTC), datetime(2026, 12, 7, 7, tzinfo=UTC),
    )

    count = len(history_requests(requests))
    app.time_input[1].set_value(time(12))
    app.button[2].click().run()
    assert len(history_requests(requests)) == count
    assert "bắt đầu" in app.warning[-1].value

    app.date_input[1].set_value(date(2026, 12, 9))
    app.button[2].click().run()
    assert len(history_requests(requests)) == count
    assert "24 giờ" in app.warning[-1].value
    assert not app.exception


@pytest.mark.parametrize(("water", "rain", "chart_count", "notice"), [
    (WATER, [], 1, "Chưa có số đo mưa"),
    ([], RAIN, 2, "Chưa có số đo mực nước"),
    ([], [], 0, "Trạm chưa có số đo"),
])
def test_partial_or_empty_history(dashboard, water, rain, chart_count, notice):
    app, state, _ = dashboard
    state["history"] = {"water": water, "rain": rain}
    app.run()
    assert len(app.get("plotly_chart")) == chart_count
    assert any(info.value.startswith(notice) for info in app.info)
    assert not app.exception


def test_chart_uses_independent_local_dates_and_preserves_zero_and_rain_reset(dashboard):
    app, _, _ = dashboard
    charts = [json.loads(chart.proto.spec) for chart in app.run().get("plotly_chart")]
    water, total, rate = [chart["data"][0] for chart in charts]
    assert water["x"] == ["2026-12-07T13:00:06"]
    assert water["mode"] == "lines+markers"
    assert total["x"] == rate["x"] == ["2026-12-07T13:00:08", None, "2026-12-07T13:00:40"]
    assert total["y"] == [0.28, None, 0.0]
    assert rate["y"] == [16.8, None, 0.0]
    assert total["line"]["shape"] == "hv"
    assert len({tuple(chart["layout"]["xaxis"]["range"]) for chart in charts}) == 1


def test_history_connection_failure_can_be_retried(dashboard):
    app, state, _ = dashboard
    app.run()
    state["unavailable"] = True
    app.button[-1].click().run()
    assert "Không kết nối" in app.warning[-1].value
    assert not app.get("plotly_chart")
    state["unavailable"] = False
    app.button[-1].click().run()
    assert len(app.get("plotly_chart")) == 3
    assert not app.exception
