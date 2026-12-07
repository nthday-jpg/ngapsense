import json
from datetime import UTC, date, datetime, time, timedelta
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import pytest
from streamlit.testing.v1 import AppTest

FRONTEND = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 7, 6, 10, tzinfo=UTC)
WATER = [
    {"timestamp": "2026-12-07T06:00:06Z", "water_level": 10.0},
    {"timestamp": "2026-12-07T06:00:11Z", "water_level": 11.0},
    {"timestamp": "2026-12-07T06:00:27Z", "water_level": 12.0},
]
RAIN = [
    {"timestamp": "2026-12-07T06:04:09Z", "rain_mm": 0.56, "rain_rate": 0.0},
    {"timestamp": "2026-12-07T06:01:08Z", "rain_mm": 0.0, "rain_rate": 0.0},
    {"timestamp": "2026-12-07T06:00:08Z", "rain_mm": 0.28, "rain_rate": 16.8},
]


class FixedClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz)


@pytest.fixture
def dashboard(monkeypatch):
    monkeypatch.syspath_prepend(str(FRONTEND.parent))
    monkeypatch.syspath_prepend(str(FRONTEND))
    from components import history
    from services import api

    monkeypatch.setattr(api, "API_BASE_URL", "http://127.0.0.1:18004")
    monkeypatch.setattr(history, "datetime", FixedClock)
    stations = [
        {"device_id": device, "online": False, "last_heartbeat_at": None}
        for device in ("station-1", "station-2")
    ]
    state = {
        "stations": stations,
        "history": {"water": WATER, "rain": RAIN},
        "latest": {"water": WATER[-1], "rain": RAIN[1]},
        "sensors": {"water_level": None, "rain": None},
        "alerts": [],
        "http_errors": {},
        "unavailable": False,
    }
    requests = []

    def open_url(request, *, timeout):
        url = urlsplit(request.full_url)
        requests.append(url)
        if state["unavailable"]:
            raise URLError("connection refused")
        device, endpoint = url.path.split("/")[-2:]
        if endpoint in state["http_errors"]:
            raise HTTPError(request.full_url, state["http_errors"][endpoint], "", {}, BytesIO())
        if url.path == "/stations":
            body = {"items": state["stations"]}
        elif endpoint == "status":
            body = next(station for station in state["stations"] if station["device_id"] == device) | {
                "rssi": None, "sensors": state["sensors"],
            }
        elif endpoint == "latest":
            body = {"device_id": device} | state["latest"]
        elif endpoint == "alerts":
            body = {"items": state["alerts"]}
        elif endpoint == "history":
            start, end = bounds(url)
            body = {"device_id": device} | {
                sensor: [
                    reading for reading in readings if start <= datetime.fromisoformat(reading["timestamp"]) <= end
                ]
                for sensor, readings in state["history"].items()
            }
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
    assert app.session_state["history_snapshot"]["bounds"] == (start, end)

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


def test_dashboard_polling_and_manual_refresh_preserve_selection(dashboard):
    app, _, requests = dashboard
    app.run().selectbox[0].select("station-2").run()
    assert len([url for url in requests if url.path == "/stations"]) == 1
    live_paths = [f"/stations/station-2/{endpoint}" for endpoint in ("status", "latest", "alerts")]

    requests.clear()
    app.run()
    assert [url.path for url in requests] == live_paths

    requests.clear()
    app.session_state["stations_next_poll"] = 0
    app.run()
    assert [url.path for url in requests] == ["/stations", *live_paths]

    requests.clear()
    app.button[0].click().run()
    assert [url.path for url in requests] == ["/stations", *live_paths]
    assert app.selectbox[0].value == "station-2"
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


def test_history_respects_custom_window(dashboard):
    app, _, _ = dashboard
    app.run().selectbox[1].select("Tùy chỉnh").run()
    for widget in app.date_input:
        widget.set_value(NOW.date())
    app.time_input[0].set_value(time(13, 1))
    app.time_input[1].set_value(time(13, 2))
    app.button[2].click().run()
    data = app.session_state["history_snapshot"]["data"]
    assert data["water"] == []
    assert data["rain"] == [RAIN[1]]
    assert len(app.get("plotly_chart")) == 2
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
    assert water["x"] == ["2026-12-07T13:00:06", "2026-12-07T13:00:11", None, "2026-12-07T13:00:27"]
    assert water["y"] == [10.0, 11.0, None, 12.0]
    assert water["mode"] == "lines+markers"
    assert total["x"] == rate["x"] == [
        "2026-12-07T13:00:08", "2026-12-07T13:01:08", None, "2026-12-07T13:04:09",
    ]
    assert total["y"] == [0.28, 0.0, None, 0.56]
    assert rate["y"] == [16.8, 0.0, None, 0.0]
    assert total["line"]["shape"] == "hv"
    assert len({tuple(chart["layout"]["xaxis"]["range"]) for chart in charts}) == 1
    assert any("Giá trị có thể giảm khi thiết bị khởi động lại." in caption.value for caption in app.caption)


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


def test_no_stations(dashboard):
    app, state, requests = dashboard
    state["stations"] = []
    app.run().run()
    assert [url.path for url in requests] == ["/stations"]
    assert any("Chưa có trạm quan trắc" in notice.value for notice in app.info)
    assert not app.selectbox and not app.metric and not app.exception


@pytest.mark.parametrize(("water", "rain", "expected", "missing"), [
    (None, None, ["—", "—", "—"], 2),
    (None, RAIN[1], ["—", "0.00 mm", "0.00 mm/h"], 1),
    (WATER[-1] | {"water_level": 0}, None, ["0 cm", "—", "—"], 1),
])
def test_latest_missing_readings_and_valid_zero(dashboard, water, rain, expected, missing):
    app, state, _ = dashboard
    state["latest"] = {"water": water, "rain": rain}
    app.run()
    assert [metric.value for metric in app.metric[:3]] == expected
    assert sum(caption.value.endswith("Chưa có số đo") for caption in app.caption) == missing
    assert not app.exception


def test_status_503_preserves_latest_and_shows_unknown_sensor_health(dashboard):
    app, state, _ = dashboard
    state["http_errors"]["status"] = 503
    app.run()
    assert app.metric[0].value == "12.00 cm"
    assert app.metric[3].value == "—"
    assert any("Đã kết nối backend" in node.value for node in app.markdown)
    assert any("Trạm offline" in node.value for node in app.markdown)
    assert any("Theo danh sách trạm vừa tải" in node.value for node in app.caption)
    assert any("Trạng thái chi tiết chưa khả dụng. Cơ sở dữ liệu" in node.value for node in app.warning)
    assert any("Tình trạng cảm biến" in node.value for node in app.markdown)
    assert sum(node.value.endswith("Chưa có thông tin") for node in app.markdown) == 2
    assert not app.exception


def test_latest_response_error_keeps_other_sections(dashboard):
    app, state, _ = dashboard
    state["latest"] = {"water": {"water_level": "0"}, "rain": None}
    state["sensors"] = {"water_level": "ERROR", "rain": "SELF_TEST"}
    state["alerts"] = [WATER[-1] | {"level": "future_level", "device_id": "station-1"}]
    app.run()
    assert [metric.value for metric in app.metric] == ["—"] * 4
    assert any("Phản hồi từ backend không đúng định dạng" in node.value for node in app.warning)
    assert any("Lỗi cảm biến" in node.value for node in app.markdown)
    assert any("Lượng mưa · Không xác định" in node.value for node in app.markdown)
    assert app.dataframe[0].value.iloc[0]["Mức cảnh báo"] == "Không xác định"
    assert len(app.get("plotly_chart")) == 3
    assert not app.exception


def test_backend_connection_failure_stops_live_calls_and_recovers(dashboard):
    app, state, requests = dashboard
    app.run()
    state["unavailable"] = True
    requests.clear()
    app.button[0].click().run()
    assert [url.path for url in requests] == ["/stations"]
    assert any("Không kết nối được với backend" in node.value for node in app.warning)
    assert [metric.value for metric in app.metric] == ["—"] * 4
    assert len(app.get("plotly_chart")) == 3

    requests.clear()
    app.run()
    assert [url.path for url in requests] == ["/stations/station-1/status"]

    state["unavailable"] = False
    requests.clear()
    app.run()
    assert [url.path for url in requests] == [
        "/stations/station-1/status", "/stations/station-1/latest", "/stations/station-1/alerts",
    ]
    assert any("Đã kết nối backend" in node.value for node in app.markdown)
    assert app.metric[0].value == "12.00 cm"
    assert not app.exception


@pytest.mark.parametrize(("water_age", "rain_age", "freshness"), [
    (10, 60, "Dữ liệu mới"),
    (15, 180, "Dữ liệu mới"),
    (16, 181, "Dữ liệu đã cũ"),
])
def test_water_and_rain_freshness(dashboard, monkeypatch, water_age, rain_age, freshness):
    from frontend import app as live

    monkeypatch.setattr(live, "datetime", FixedClock)
    water = WATER[-1] | {"timestamp": (NOW - timedelta(seconds=water_age)).isoformat()}
    rain = RAIN[0] | {"timestamp": (NOW - timedelta(seconds=rain_age)).isoformat()}

    def show_latest(readings):
        from frontend.app import render_station

        render_station(None, None, None, readings, None)

    app = AppTest.from_function(show_latest, args=({"water": water, "rain": rain},)).run()
    captions = [node.value for node in app.caption if "Dữ liệu" in node.value]
    assert len(captions) == 2 and all(caption.endswith(freshness) for caption in captions)
    assert not app.exception
