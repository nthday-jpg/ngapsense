import json
from datetime import UTC, date, datetime, time, timedelta
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree

import pytest
from streamlit.testing.v1 import AppTest

FRONTEND = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 7, 6, 10, tzinfo=UTC)

def reading(timestamp, water_level=None, rain_mm=None, rain_rate=None):
    return {
        "timestamp": f"2026-12-07T{timestamp}Z",
        "water_level": water_level,
        "rain_mm": rain_mm,
        "rain_rate": rain_rate,
        "rssi": -58,
        "uptime_ms": 100_000,
    }


READINGS = [
    reading("06:01:08", rain_mm=0.0, rain_rate=0.0),
    reading("06:00:06", 10.0, 0.28, 16.8),
    reading("06:00:11", rain_mm=0.56, rain_rate=16.8),
    reading("06:00:16", 11.0),
    reading("06:00:31", 12.0, 0.56, 16.8),
    reading("06:00:47", 12.0, 0.56, 16.8),
]
LATEST = reading("06:05:09", 12.0, 0.0, 0.0)


class FixedClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz)


@pytest.fixture
def dashboard(monkeypatch):
    monkeypatch.syspath_prepend(str(FRONTEND.parent))
    monkeypatch.syspath_prepend(str(FRONTEND))
    from components import history
    from services import api, monitoring

    monkeypatch.setattr(api, "API_BASE_URL", "http://127.0.0.1:18004")
    monkeypatch.setattr(history, "datetime", FixedClock)
    stations = [
        {"device_id": device, "online": device == "station-1", "last_heartbeat_at": None}
        for device in ("station-1", "station-2")
    ]
    state = {
        "stations": stations,
        "clock": 100,
        "latest_by_device": {},
        "history": READINGS,
        "latest": LATEST,
        "sensors": {"water_level": None, "rain": None},
        "status_online": {},
        "status_timestamp": None,
        "mqtt": {"connected": False, "subscribed": False},
        "database": "connected",
        "missing_tables": ["water_alert_rules"],
        "alerts": [],
        "water_alerts": {},
        "http_errors": {},
        "transport_errors": set(),
        "interrupted": set(),
        "unavailable": False,
    }
    monkeypatch.setattr(monitoring, "monotonic", lambda: state["clock"])
    requests = []
    response_index = 0

    class ResponseClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return (NOW + timedelta(seconds=state["clock"] - 100, microseconds=response_index)).astimezone(tz)

    monkeypatch.setattr(monitoring, "datetime", ResponseClock)

    def open_url(request, *, timeout):
        nonlocal response_index
        response_index += 1
        url = urlsplit(request.full_url)
        requests.append(url)
        if state["unavailable"] or url.path in state["transport_errors"]:
            raise URLError("connection refused")
        if url.path in state["interrupted"]:
            raise ConnectionResetError
        if url.path == "/health/mqtt":
            if "mqtt" in state["http_errors"]:
                raise HTTPError(request.full_url, state["http_errors"]["mqtt"], "", {}, BytesIO(b'{"detail":"failed"}'))
            body = BytesIO(json.dumps(state["mqtt"]).encode())
            if not state["mqtt"]["connected"]:
                raise HTTPError(request.full_url, 503, "", {}, body)
            return body
        if url.path == "/health/db":
            if "database" in state["http_errors"]:
                raise HTTPError(request.full_url, state["http_errors"]["database"], "", {}, BytesIO())
            health = state["database"]
            payload = {"database": health}
            if health == "schema_incomplete":
                payload.update(
                    missing_tables=state["missing_tables"],
                    detail="Run uv run --directory backend python -m app.db.init_db",
                )
            body = BytesIO(json.dumps(payload).encode())
            if health != "connected":
                raise HTTPError(request.full_url, 503, "", {}, body)
            return body
        device, endpoint = url.path.split("/")[-2:]
        if endpoint in state["http_errors"]:
            raise HTTPError(request.full_url, state["http_errors"][endpoint], "", {}, BytesIO())
        if url.path == "/stations":
            body = {"items": state["stations"]}
        elif endpoint == "status":
            station = next(station for station in state["stations"] if station["device_id"] == device)
            body = station | {
                "online": state["status_online"].get(device, station["online"]),
                "rssi": None, "sensors": state["sensors"], "timestamp": state["status_timestamp"],
            }
        elif endpoint == "latest":
            body = {"device_id": device, "reading": state["latest_by_device"].get(device, state["latest"])}
        elif endpoint == "alerts":
            body = {"items": [alert for alert in state["alerts"] if alert["device_id"] == device]}
        elif endpoint == "water-alert":
            if request.get_method() == "PUT":
                assert request.get_header("Content-type") == "application/json"
                state["water_alerts"][device] = json.loads(request.data)["threshold_cm"]
            body = {"threshold_cm": state["water_alerts"].get(device), "email_configured": True}
        elif endpoint == "history":
            start, end = bounds(url)
            body = {
                "device_id": device,
                "items": [
                    item for item in state["history"] if start <= datetime.fromisoformat(item["timestamp"]) <= end
                ],
            }
        else:
            raise AssertionError(url.path)
        return BytesIO(json.dumps(body).encode())

    monkeypatch.setattr(api, "urlopen", open_url)
    return AppTest.from_file(FRONTEND / "app.py"), state, requests


def history_requests(requests):
    return [url for url in requests if url.path.endswith("/history")]


def test_water_alert_form_saves_per_station_and_can_disable(dashboard):
    app, state, _ = dashboard
    app.run()
    app.checkbox[0].check()
    next(widget for widget in app.number_input if widget.label == "Ngưỡng mực nước (cm)").set_value(42.5)
    next(button for button in app.button if button.label == "Lưu ngưỡng").click().run()
    assert state["water_alerts"] == {"station-1": 42.5}
    assert any("42.5 cm" in node.value for node in app.caption)

    app.selectbox(key="water_alert_station").select("station-2").run()
    assert not app.checkbox[0].value
    app.selectbox(key="water_alert_station").select("station-1").run()
    assert app.checkbox[0].value
    app.checkbox[0].uncheck()
    next(button for button in app.button if button.label == "Lưu ngưỡng").click().run()
    assert state["water_alerts"] == {"station-1": None}
    assert not app.exception


def overview(app, element):
    grid = next(node.proto.body for node in app.get("html") if node.proto.body.startswith('<dl class="dashboard-kpis">'))
    return [node.text for node in ElementTree.fromstring(grid).findall(f"./div/dd/{element}")]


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

    app.button(key="refresh_live").click().run()
    assert len(history_requests(requests)) == 1
    app.selectbox(key="history_station").select("station-2").run()
    assert len(history_requests(requests)) == 2
    assert history_requests(requests)[-1].path == "/stations/station-2/history"
    app.selectbox(key="history_range").select("24 giờ gần nhất").run()
    start, end = bounds(history_requests(requests)[-1])
    assert end - start == timedelta(hours=24)
    app.button(key="refresh_history").click().run()
    assert len(history_requests(requests)) == 4
    assert app.selectbox(key="history_station").value == "station-2"
    assert overview(app, "strong")[0] == "12.00 cm"
    assert not app.exception


def test_dashboard_polling_and_manual_refresh_preserve_selection(dashboard):
    app, state, requests = dashboard
    app.run()
    requests.clear()
    app.selectbox(key="history_station").select("station-2").run()
    assert [url.path for url in requests] == ["/stations/station-2/status", "/stations/station-2/history"]

    live_paths = [
        "/stations/station-2/status",
        "/stations/station-2/latest", "/stations/station-1/latest",
    ]
    alert_paths = [
        "/stations/station-2/alerts", "/stations/station-1/alerts",
    ]
    requests.clear()
    app.run()
    assert not requests

    state["clock"] += 5
    app.run()
    assert [url.path for url in requests] == live_paths

    requests.clear()
    state["clock"] += 25
    app.run()
    assert [url.path for url in requests] == ["/stations", "/health/db", "/health/mqtt", *live_paths, *alert_paths]

    requests.clear()
    app.button(key="refresh_live").click().run()
    assert [url.path for url in requests] == ["/stations", "/health/db", "/health/mqtt", *live_paths, *alert_paths]
    assert app.selectbox(key="history_station").value == "station-2"
    assert not app.exception


def test_custom_bounds_use_vietnam_time_and_reject_invalid_ranges(dashboard):
    app, _, requests = dashboard
    app.run().selectbox(key="history_range").select("Tùy chỉnh").run()
    for widget in app.date_input:
        widget.set_value(date(2026, 12, 7))
    app.time_input[0].set_value(time(13))
    app.time_input[1].set_value(time(14))
    next(button for button in app.button if button.label == "Áp dụng khoảng thời gian").click().run()
    assert bounds(history_requests(requests)[-1]) == (
        datetime(2026, 12, 7, 6, tzinfo=UTC), datetime(2026, 12, 7, 7, tzinfo=UTC),
    )

    count = len(history_requests(requests))
    app.time_input[1].set_value(time(12))
    next(button for button in app.button if button.label == "Áp dụng khoảng thời gian").click().run()
    assert len(history_requests(requests)) == count
    assert "bắt đầu" in app.warning[-1].value

    app.date_input[1].set_value(date(2026, 12, 9))
    next(button for button in app.button if button.label == "Áp dụng khoảng thời gian").click().run()
    assert len(history_requests(requests)) == count
    assert "24 giờ" in app.warning[-1].value
    assert not app.exception


def test_history_respects_custom_window(dashboard):
    app, _, _ = dashboard
    app.run().selectbox(key="history_range").select("Tùy chỉnh").run()
    for widget in app.date_input:
        widget.set_value(NOW.date())
    app.time_input[0].set_value(time(13, 1))
    app.time_input[1].set_value(time(13, 2))
    next(button for button in app.button if button.label == "Áp dụng khoảng thời gian").click().run()
    data = app.session_state["history_snapshot"]["data"]
    assert data["items"] == [READINGS[0]]
    assert not app.get("plotly_chart")
    assert any("Chưa đủ số đo liên tiếp" in info.value for info in app.info)
    assert not app.exception


@pytest.mark.parametrize(("items", "chart_count", "notice"), [
    ([reading("06:00:06", 10.0)], 1, "Chưa có số đo mưa"),
    ([READINGS[0]], 0, "Chưa có số đo mực nước"),
    ([READINGS[0], reading("06:01:13", rain_mm=0.0, rain_rate=0.0)], 1, "Chưa có số đo mực nước"),
    ([], 0, "Trạm chưa có số đo"),
])
def test_partial_or_empty_history(dashboard, items, chart_count, notice):
    app, state, _ = dashboard
    state["history"] = items
    app.run()
    assert len(app.get("plotly_chart")) == chart_count
    assert any(info.value.startswith(notice) for info in app.info)
    assert not app.exception


def test_history_plots_water_and_rain_in_separate_panels_on_a_shared_time_axis(dashboard):
    app, _, _ = dashboard
    chart, = [json.loads(chart.proto.spec) for chart in app.run().get("plotly_chart")]
    water, rain, rain_markers = chart["data"]
    layout = chart["layout"]
    assert water["type"] == "scatter" and rain["type"] == "bar"
    assert layout["yaxis"]["title"]["text"] == "cm"
    assert layout["yaxis2"]["title"]["text"] == "mm"
    for axis in (layout["yaxis"], layout["yaxis2"]):
        assert axis["autorange"] is True and axis["fixedrange"] is False
        assert "range" not in axis
    assert "autorangeoptions" not in layout["yaxis"]
    assert layout["yaxis2"]["autorangeoptions"]["minallowed"] == 0
    assert layout["yaxis"]["domain"][0] > layout["yaxis2"]["domain"][1]
    assert layout["xaxis"]["matches"] == "x2"
    assert layout["xaxis"]["range"] == layout["xaxis2"]["range"]
    assert water["x"] == [
        "2026-12-07T13:00:06", "2026-12-07T13:00:11", "2026-12-07T13:00:16",
        "2026-12-07T13:00:31", None, "2026-12-07T13:00:47", None, "2026-12-07T13:01:08",
    ]
    assert water["y"] == [10.0, None, 11.0, 12.0, None, 12.0, None, None]
    assert water["connectgaps"] is False
    assert water["mode"] == "lines+markers"
    assert rain["y"][50] == pytest.approx(0.28)
    assert sum(value is not None for value in rain["y"]) == 1
    assert rain["x"][50] == "2026-12-07T13:00:30"
    assert set(rain_markers["marker"]["symbol"]) == {"x"}
    assert any("Tổng mưa ghi nhận trong khoảng đang xem: 0.28 mm" in node.value for node in app.markdown)


def test_rain_buckets_exclude_unobserved_deltas_and_keep_known_zero(dashboard):
    app, state, _ = dashboard
    state["history"] = [
        reading("06:00:50", rain_mm=10.0, rain_rate=0.0),
        reading("06:01:00", rain_mm=10.5, rain_rate=3.0),
        reading("06:01:05", rain_mm=11.0, rain_rate=3.0) | {"uptime_ms": 5000},  # Restart.
        reading("06:01:10", rain_mm=11.0, rain_rate=0.0) | {"uptime_ms": 10000},
        reading("06:01:40", rain_mm=14.0, rain_rate=3.0),  # Telemetry gap.
        reading("06:01:45", 10.0),  # Rain sensor unavailable.
        reading("06:01:50", rain_mm=15.0, rain_rate=3.0),
        reading("06:01:55", rain_mm=0.0, rain_rate=0.0),  # Counter reset.
    ]
    chart, = [json.loads(chart.proto.spec) for chart in app.run().get("plotly_chart")]
    rain = chart["data"][1]
    assert rain["x"][50:52] == ["2026-12-07T13:00:30", "2026-12-07T13:01:30"]
    assert rain["y"][50:52] == [0.5, 0.0]
    assert sum(value is not None for value in rain["y"]) == 2
    assert any("Tổng mưa ghi nhận trong khoảng đang xem: 0.50 mm" in node.value for node in app.markdown)
    assert any("0.42%" in node.value and "chỉ phản ánh" in node.value for node in app.caption)


def test_rain_bucket_coverages_and_plotly_distinguish_zero_partial_and_missing(dashboard):
    from components.history import rain_intervals, rain_trace, readings_frame
    from constants import LOCAL_TIME

    start = datetime(2026, 12, 7, 13, tzinfo=LOCAL_TIME)
    frame = readings_frame([
        reading(f"06:{second // 60:02}:{second % 60:02}", rain_mm=total, rain_rate=0)
        for second, total in (
            (0, 10), (15, 10), (30, 10), (45, 10), (60, 10),  # Complete, dry.
            (120, 10), (125, 10),  # Partial, no increase.
            (180, 20), (185, 22),  # Partial, positive.
        )
    ], LOCAL_TIME)
    minutes, buckets = rain_intervals(frame, (start, start + timedelta(seconds=270)))
    assert minutes == 1
    assert [bucket.recorded_mm for bucket in buckets] == [0, None, 0, 2, None]
    assert [bucket.coverage for bucket in buckets] == pytest.approx([1, 0, 1 / 12, 1 / 12, 0])
    assert [bucket.status for bucket in buckets] == ["Đầy đủ", "Thiếu dữ liệu", "Một phần", "Một phần", "Thiếu dữ liệu"]
    bars, markers = rain_trace(buckets)
    assert list(bars.y) == [0, None, 0, 2, None]
    assert list(bars.marker.pattern.shape) == ["", "", "/", "/", ""]
    assert list(markers.marker.symbol) == ["circle", "x", "circle-open", "x"]
    assert "13:02:00 – 07/12 13:03:00" in bars.customdata[2]
    assert "0.00 mm ghi nhận trong phần thời gian được quan sát" in bars.customdata[2]
    assert "8.33%" in bars.customdata[2] and "Một phần" in bars.customdata[2]
    assert "2.00 mm" in bars.customdata[3]
    assert "Không có dữ liệu" in markers.customdata[1]
    assert "%{customdata}" in markers.hovertemplate


def test_rain_buckets_split_coverage_at_boundary_and_clip_final_bucket(dashboard):
    from components.history import rain_intervals, readings_frame
    from constants import LOCAL_TIME

    start = datetime(2026, 12, 7, 13, tzinfo=LOCAL_TIME)
    frame = readings_frame([
        reading("06:00:55", rain_mm=10, rain_rate=0),
        reading("06:01:05", rain_mm=15, rain_rate=0),
        reading("06:01:10", rain_mm=16, rain_rate=0),
    ], LOCAL_TIME)
    _, (first, last) = rain_intervals(frame, (start, start + timedelta(seconds=70)))
    assert first.recorded_mm == 0 and last.recorded_mm == 6
    assert first.covered == timedelta(seconds=5) and last.covered == timedelta(seconds=10)
    assert first.coverage == pytest.approx(1 / 12) and last.coverage == 1
    assert sum(bucket.recorded_mm for bucket in (first, last)) == 6
    assert (first.covered + last.covered) / (last.end - first.start) == pytest.approx(15 / 70)


@pytest.mark.parametrize(("seconds", "last"), [
    (16, {"rain_mm": 11}),
    (5, {"rain_mm": None, "rain_rate": None}),
    (5, {"rain_mm": 9}),
    (5, {"rain_mm": 11, "uptime_ms": 0}),
    (0, {"rain_mm": 11}),
    (-1, {"rain_mm": 11}),
])
def test_invalid_rain_pairs_contribute_neither_coverage_nor_increment(dashboard, seconds, last):
    from components.history import rain_intervals, readings_frame
    from constants import LOCAL_TIME

    start = datetime(2026, 12, 7, 13, tzinfo=LOCAL_TIME)
    frame = readings_frame([
        reading("06:00:10", 1, 10, 0),
        reading(f"06:00:{10 + seconds:02}", 1, 10, 0) | last,
    ], LOCAL_TIME)
    _, (bucket,) = rain_intervals(frame, (start, start + timedelta(minutes=1)))
    assert bucket.coverage == 0 and bucket.recorded_mm is None


def test_malformed_history_is_reported_without_breaking_live_dashboard(dashboard):
    app, state, _ = dashboard
    state["history"] = [READINGS[0] | {"rain_rate": None}]
    app.run()
    assert "Phản hồi từ backend không đúng định dạng" in app.warning[-1].value
    assert not app.get("plotly_chart")
    assert overview(app, "strong")[:2] == ["12.00 cm", "0.00 mm"]
    assert not app.exception


def test_history_connection_failure_can_be_retried(dashboard):
    app, state, _ = dashboard
    app.run()
    state["unavailable"] = True
    app.button(key="refresh_history").click().run()
    assert "Không kết nối" in app.warning[-1].value
    assert not app.get("plotly_chart")
    state["unavailable"] = False
    app.button(key="refresh_history").click().run()
    assert len(app.get("plotly_chart")) == 1
    assert not app.exception


def test_no_stations(dashboard):
    app, state, requests = dashboard
    state["stations"] = []
    app.run().run()
    assert [url.path for url in requests] == ["/stations", "/health/db", "/health/mqtt"]
    assert any("Chưa có trạm quan trắc" in notice.value for notice in app.info)
    assert overview(app, "strong") == ["—", "—", "0", "0 / 0", "0"]
    assert not app.exception


def test_backend_recovery_with_empty_station_list_clears_outage(dashboard):
    app, state, requests = dashboard
    state["stations"] = []
    state["unavailable"] = True
    app.run()
    assert [url.path for url in requests] == ["/stations"]
    assert any("Không kết nối được với backend" in node.value for node in app.warning)
    assert any("PostgreSQL · Chưa kiểm tra được" in node.value for node in app.caption)

    state["unavailable"] = False
    state["clock"] += 30
    requests.clear()
    app.run()
    assert [url.path for url in requests] == ["/stations", "/health/db", "/health/mqtt"]
    assert any("Đã kết nối backend" in node.value for node in app.markdown)
    assert any("đủ bảng yêu cầu" in node.value for node in app.caption)
    assert not app.exception


def test_station_list_changes_update_history_options(dashboard):
    app, state, requests = dashboard
    station = state["stations"][1]
    app.run()
    state["stations"] = []
    app.button(key="refresh_live").click().run()
    assert "history_snapshot" not in app.session_state
    assert app.session_state["status_summaries"] == {}

    state["stations"] = [station]
    state["clock"] += 30
    requests.clear()
    app.run()
    assert app.selectbox(key="history_station").options == ["station-2"]
    assert app.selectbox(key="history_station").value == "station-2"
    assert [url.path for url in requests] == [
        "/stations", "/health/db", "/health/mqtt", "/stations/station-2/status", "/stations/station-2/latest",
        "/stations/station-2/alerts", "/stations/station-2/history",
        "/stations/station-2/water-alert",
    ]
    assert not app.exception


@pytest.mark.parametrize(("latest", "expected", "notice", "missing"), [
    (None, ["—", "—"], "Chưa có số đo", 2),
    (READINGS[0], ["—", "0.00 mm"], "Số đo không khả dụng", 1),
    (reading("06:05:09", 0), ["0.00 cm", "—"], "Số đo không khả dụng", 1),
])
def test_latest_missing_readings_and_valid_zero(dashboard, latest, expected, notice, missing):
    app, state, _ = dashboard
    state["latest"] = latest
    app.run()
    assert overview(app, "strong")[:2] == expected
    notes = overview(app, "small")[:2]
    assert sum(note.endswith(notice) for note in notes) == missing
    update = app.dataframe[0].value.iloc[0]["Cập nhật telemetry"]
    if latest is not None:
        assert all(update in note for note in notes)
    else:
        assert update == "Chưa có số đo"
    assert sum(node.value.endswith("Chưa có thông tin") for node in app.markdown) == 2
    assert not app.exception


def test_status_503_preserves_latest_and_shows_unknown_sensor_health(dashboard):
    app, state, _ = dashboard
    state["http_errors"]["status"] = 503
    app.run()
    assert overview(app, "strong")[0] == "12.00 cm"
    assert overview(app, "strong")[3] == "1 / 2"
    assert any("Backend phản hồi" in node.value for node in app.warning)
    assert any("Theo danh sách trạm · Online" in node.value for node in app.markdown)
    assert not any("Trạm đang kết nối" in node.value for node in app.markdown)
    assert any(
        "Theo danh sách trạm tải gần nhất" in node.value and "07/12/2026 13:10:00" in node.value
        for node in app.caption
    )
    assert any("Trạng thái chi tiết chưa khả dụng. Cơ sở dữ liệu" in node.value for node in app.warning)
    assert any("Tình trạng cảm biến" in node.value for node in app.markdown)
    assert sum(node.value.endswith("Không khả dụng") for node in app.markdown) == 2
    assert not app.exception


def test_latest_response_error_keeps_other_sections(dashboard):
    app, state, _ = dashboard
    state["latest"] = LATEST | {"water_level": "0"}
    state["sensors"] = {"water_level": "ERROR", "rain": "SELF_TEST"}
    state["alerts"] = [LATEST | {"level": "future_level", "device_id": "station-1"}]
    app.run()
    assert overview(app, "strong") == ["—", "—", "2", "1 / 2", "1"]
    assert any("Phản hồi từ backend không đúng định dạng" in node.value for node in app.caption)
    assert any("Lỗi cảm biến" in node.value for node in app.markdown)
    assert any("Lượng mưa · Không xác định" in node.value for node in app.markdown)
    assert app.dataframe[1].value.iloc[0]["Mức cảnh báo"] == "Không xác định"
    assert len(app.get("plotly_chart")) == 1
    assert not app.exception


def test_backend_connection_failure_stops_live_calls_and_recovers(dashboard):
    app, state, requests = dashboard
    app.run()
    state["unavailable"] = True
    requests.clear()
    app.button(key="refresh_live").click().run()
    assert [url.path for url in requests] == ["/stations"]
    assert any("Không kết nối được với backend" in node.value for node in app.warning)
    assert overview(app, "strong") == ["—", "—", "2", "1 / 2", "—"]
    assert overview(app, "small")[3] == "Có trạng thái từ cache"
    assert list(app.dataframe[0].value["Kết nối"]) == ["Lần cuối: Online", "Lần cuối: Offline"]
    assert any("Trạng thái lần cuối · Online" in node.value for node in app.markdown)
    assert all("Trạm đang kết nối" not in node.value for node in app.markdown)
    assert any("Lần tải thông tin kết nối" in node.value and "07/12/2026 13:10:00" in node.value for node in app.caption)
    assert any("MQTT · Chưa kết nối broker · Kết quả lần kiểm tra gần nhất" in node.value for node in app.caption)
    assert len(app.get("plotly_chart")) == 1

    requests.clear()
    state["clock"] += 5
    app.run()
    assert not requests

    state["unavailable"] = False
    state["clock"] += 25
    requests.clear()
    app.run()
    assert [url.path for url in requests] == [
        "/stations", "/health/db", "/health/mqtt", "/stations/station-1/status", "/stations/station-1/latest",
        "/stations/station-2/latest", "/stations/station-1/alerts", "/stations/station-2/alerts",
    ]
    assert any("Đã kết nối backend" in node.value for node in app.markdown)
    assert overview(app, "strong")[0] == "12.00 cm"
    assert overview(app, "small")[3] == "Theo trạng thái mới nhất của từng trạm"
    assert list(app.dataframe[0].value["Kết nối"]) == ["🟢 Online", "🟠 Offline"]
    assert not app.exception


@pytest.mark.parametrize("timestamp", [None, "2026-12-07T06:09:00Z"])
def test_sensor_health_uses_last_live_status_timestamp_if_present(dashboard, timestamp):
    app, state, _ = dashboard
    state["sensors"] = {"water_level": "HEALTHY", "rain": "HEALTHY"}
    state["status_timestamp"] = timestamp
    app.run()
    assert sum("Chưa phát hiện lỗi" in node.value for node in app.markdown) == 2
    status_time = [node.value for node in app.caption if "Backend nhận status trực tiếp" in node.value]
    assert status_time == ([] if timestamp is None else [
        "Backend nhận status trực tiếp gần nhất (UTC+7) · 07/12/2026 13:09:00",
    ])
    assert not app.exception


def test_mqtt_health_distinguishes_disconnected_and_db_outage(dashboard):
    app, state, requests = dashboard
    app.run()
    assert sum(url.path == "/health/mqtt" for url in requests) == 1
    assert any("MQTT · Chưa kết nối broker" in node.value for node in app.caption)
    assert any("Đã kết nối backend" in node.value for node in app.markdown)
    assert all("Cơ sở dữ liệu" not in node.value for node in app.warning)
    assert overview(app, "strong")[3] == "1 / 2"

    state["mqtt"]["connected"] = True
    state["database"] = "unavailable"
    app.button(key="refresh_live").click().run()
    assert any("MQTT · Đã kết nối broker" in node.value and
               "Subscription đang chờ xác nhận hoặc chưa thành công" in node.value for node in app.caption)
    assert any("Cơ sở dữ liệu" in node.value for node in app.warning)
    assert overview(app, "small")[3] == "Có trạng thái từ cache"
    state["database"] = "connected"
    state["mqtt"]["subscribed"] = True
    app.button(key="refresh_live").click().run()
    assert any("Broker đã chấp nhận hai subscription" in node.value for node in app.caption)
    assert not any("Cơ sở dữ liệu" in node.value for node in app.warning)
    assert not app.exception


def test_confirmed_database_outage_avoids_station_batch_and_recovers(dashboard):
    app, state, requests = dashboard
    app.run()
    state["http_errors"]["stations"] = 503
    state["database"] = "unavailable"
    state["mqtt"]["connected"] = True
    requests.clear()
    app.button(key="refresh_live").click().run()

    assert {url.path for url in requests} == {"/stations", "/health/db", "/health/mqtt"}
    assert list(app.dataframe[0].value["Kết nối"]) == ["Lần cuối: Online", "Lần cuối: Offline"]
    assert any("Cơ sở dữ liệu" in node.value for node in app.warning)
    assert any("MQTT · Đã kết nối broker" in node.value and "Kiểm tra lúc" in node.value for node in app.caption)
    assert len(app.get("plotly_chart")) == 1

    state["database"] = "connected"
    del state["http_errors"]["stations"]
    state["clock"] += 31
    app.run()
    assert overview(app, "strong")[0] == "12.00 cm"
    assert any("Đã kết nối backend" in node.value for node in app.markdown)
    assert not app.exception


def test_mqtt_health_failure_is_independent_and_recovers_on_list_poll(dashboard):
    app, state, requests = dashboard
    state["mqtt"] = {"connected": True, "subscribed": True}
    app.run()
    state["http_errors"]["mqtt"] = 503
    app.button(key="refresh_live").click().run()
    assert any("MQTT · Đã kết nối broker" in node.value and "Kết quả lần kiểm tra gần nhất" in node.value for node in app.caption)
    assert any("Đã kết nối backend" in node.value for node in app.markdown)
    assert overview(app, "strong")[0] == "12.00 cm"
    assert not any("Cơ sở dữ liệu" in node.value for node in app.warning)

    requests.clear()
    state["clock"] += 5
    app.run()
    assert all(url.path != "/health/mqtt" for url in requests)
    del state["http_errors"]["mqtt"]
    state["mqtt"] = {"connected": False, "subscribed": False}
    state["clock"] += 25
    app.run()
    assert any("MQTT · Chưa kết nối broker · Kiểm tra lúc" in node.value for node in app.caption)
    assert not app.exception


def test_single_status_transport_failure_preserves_other_responses(dashboard):
    app, state, _ = dashboard
    state["transport_errors"].add("/stations/station-1/status")
    app.run()
    assert overview(app, "strong")[:4] == ["12.00 cm", "0.00 mm", "2", "1 / 2"]
    assert any("Backend phản hồi · Một số dữ liệu" in node.value for node in app.warning)
    assert any("Theo danh sách trạm · Online" in node.value for node in app.markdown)
    assert len(app.get("plotly_chart")) == 1
    assert not app.exception


def test_interrupted_station_list_preserves_other_endpoint_responses(dashboard):
    app, state, requests = dashboard
    app.run()
    state["interrupted"].add("/stations")
    requests.clear()
    app.button(key="refresh_live").click().run()
    assert any(url.path == "/health/mqtt" for url in requests)
    assert any("Xác nhận qua API trạng thái" in node.value for node in app.caption)
    assert overview(app, "strong")[0] == "12.00 cm"
    assert overview(app, "small")[3] == "Có trạng thái từ cache"
    assert not app.exception


@pytest.mark.parametrize("table", ["water_alert_rules", "telemetry"])
def test_schema_incomplete_with_successful_station_list_preserves_available_data(dashboard, table):
    app, state, requests = dashboard
    state["database"] = "schema_incomplete"
    state["missing_tables"] = [table]
    if table == "telemetry":
        state["http_errors"]["latest"] = 500
    app.run()

    assert app.session_state["database_health"]["missing_tables"] == [table]
    assert any("Đã kết nối PostgreSQL, thiếu bảng ứng dụng" in node.value for node in app.warning)
    assert any(table in node.value for node in app.caption)
    assert any("uv run --directory backend python -m app.db.init_db" in node.value for node in app.caption)
    assert not any("tạm thời chưa khả dụng" in node.value for node in app.warning)
    assert overview(app, "strong")[3] == "1 / 2"
    assert overview(app, "strong")[0] == ("—" if table == "telemetry" else "12.00 cm")
    assert any(url.path.endswith("/alerts") for url in requests)
    assert not app.exception


def test_database_health_failed_check_shows_unchecked_then_cache_then_recovery(dashboard):
    app, state, requests = dashboard
    state["http_errors"]["database"] = 500
    app.run()
    assert any("PostgreSQL · Chưa kiểm tra được" in node.value for node in app.caption)
    assert overview(app, "strong")[0] == "12.00 cm"

    del state["http_errors"]["database"]
    state["clock"] += 5
    requests.clear()
    app.button(key="refresh_live").click().run()
    assert sum(url.path == "/health/db" for url in requests) == 1
    assert any("đủ bảng yêu cầu · Kiểm tra lúc 07/12/2026 13:10:05" in node.value for node in app.caption)

    state["http_errors"]["database"] = 500
    state["clock"] += 5
    app.button(key="refresh_live").click().run()
    assert any("Cache từ lần kiểm tra lúc 07/12/2026 13:10:05" in node.value and
               "Lần thử gần nhất 07/12/2026 13:10:10" in node.value for node in app.caption)
    assert overview(app, "strong")[0] == "12.00 cm"
    assert not app.exception


@pytest.mark.parametrize("online", [False, True])
def test_status_updates_all_connectivity_surfaces_in_one_live_render(dashboard, online):
    app, state, requests = dashboard
    state["stations"][0]["online"] = not online
    app.run()
    state["status_online"]["station-1"] = online
    state["clock"] += 5
    requests.clear()
    app.run()
    assert overview(app, "strong")[3] == ("1 / 2" if online else "0 / 2")
    row = app.dataframe[0].value.iloc[0]
    assert row["Kết nối"] == ("🟢 Online" if online else "🟠 Offline")
    assert "Xác nhận qua API trạng thái" in row["Nguồn kết nối (UTC+7)"]
    assert any(("Trạm đang kết nối" if online else "Trạm offline") in node.value for node in app.markdown)
    app.selectbox(key="station_filter").select("Online").run()
    assert any(f"Hiển thị {int(online)} / 2" in node.value for node in app.caption)
    assert [url.path for url in requests] == [
        "/stations/station-1/status", "/stations/station-1/latest", "/stations/station-2/latest",
    ]


def test_failed_status_uses_cached_summary_until_newer_station_list(dashboard):
    app, state, _ = dashboard
    state["status_online"]["station-1"] = False
    app.run()
    state["http_errors"]["status"] = 500
    state["clock"] += 5
    app.run()
    assert overview(app, "strong")[3] == "0 / 2"
    row = app.dataframe[0].value.iloc[0]
    assert row["Kết nối"] == "Lần cuối: Offline"
    assert "Cache từ API trạng thái" in row["Nguồn kết nối (UTC+7)"]
    assert any("Trạng thái lần cuối · Offline" in node.value for node in app.markdown)

    state["clock"] += 25
    app.run()
    assert overview(app, "strong")[3] == "1 / 2"
    assert "station-1" not in app.session_state["status_summaries"]
    assert "Theo danh sách trạm tải gần nhất" in app.dataframe[0].value.iloc[0]["Nguồn kết nối (UTC+7)"]
    assert any("Theo danh sách trạm · Online" in node.value for node in app.markdown)


def test_alert_cadence_and_partial_batch_failure_keep_successful_data(dashboard):
    app, state, requests = dashboard
    alert = LATEST | {"level": "warning", "device_id": "station-1"}
    state["alerts"] = [alert]
    app.run()
    state["transport_errors"].update(("/stations/station-1/latest", "/stations/station-1/alerts"))
    state["latest_by_device"]["station-2"] = LATEST | {"water_level": 99}
    state["clock"] += 5
    requests.clear()
    app.run()
    assert not any(url.path.endswith("/alerts") or url.path.startswith("/health/") for url in requests)
    assert list(app.dataframe[0].value["Mực nước (cm)"]) == [12, 99]
    assert app.dataframe[0].value.iloc[0]["Cập nhật telemetry"].endswith("Cache")
    assert list(app.dataframe[1].value["Mã trạm"]) == ["station-1"]

    state["alerts"] = [alert | {"device_id": "station-2"}]
    state["clock"] += 25
    app.run()
    assert set(app.dataframe[1].value["Mã trạm"]) == {"station-1", "station-2"}
    assert any("cảnh báo từ lần tải gần nhất" in node.value for node in app.caption)
    assert not app.exception


@pytest.mark.parametrize(("age", "freshness"), [(10, "Dữ liệu mới"), (15, "Dữ liệu mới"), (16, "Dữ liệu đã cũ")])
def test_telemetry_freshness(dashboard, age, freshness):
    from frontend.app import station_row

    timestamp = NOW - timedelta(seconds=age)
    latest = LATEST | {"timestamp": timestamp.isoformat()}
    offline = {"device_id": "station-2", "online": False}
    row = station_row(offline, latest, NOW)
    assert row["Cập nhật telemetry"] == f"07/12/2026 13:09:{60 - age:02} · {freshness}"
    assert row["Mực nước (cm)"] == latest["water_level"]
    assert row["Mưa tích lũy (mm)"] == latest["rain_mm"]


def test_overview_filters_and_table_selection(dashboard):
    from streamlit.proto.WidgetStates_pb2 import WidgetStates

    app, state, requests = dashboard
    state["latest_by_device"]["station-2"] = READINGS[0]
    state["alerts"] = [
        LATEST | {"level": "warning", "device_id": "station-1"},
        READINGS[1] | {"level": "watch", "device_id": "station-2"},
    ]
    app.run()
    assert overview(app, "strong") == ["12.00 cm", "0.00 mm", "2", "1 / 2", "2"]
    assert list(app.dataframe[1].value["Mã trạm"]) == ["station-1", "station-2"]

    requests.clear()
    app.text_input(key="station_search").input(" STATION-2 ").run()
    assert list(app.dataframe[0].value["Mã trạm"]) == ["station-2"]
    app.selectbox(key="station_filter").select("Online").run()
    assert any("Hiển thị 0 / 2" in caption.value for caption in app.caption)
    app.selectbox(key="station_filter").select("Offline").run()
    table = app.dataframe[0].value.iloc[0]
    assert table["Mưa tích lũy (mm)"] == 0
    assert table["Cường độ mưa (mm/h)"] == 0
    assert table["Cập nhật telemetry"].endswith("Dữ liệu đã cũ")
    assert not requests

    # AppTest has no dataframe row setter. Send the same row-selection state as the grid.
    widgets = WidgetStates()
    widgets.widgets.add(
        id=app.dataframe[0].proto.id, string_value=json.dumps({"selection": {"rows": [0]}}),
    )
    app._run(widgets)
    assert app.selectbox(key="history_station").value == "station-2"
    assert app.expander[0].label == "Chi tiết trạm · station-2"
    assert overview(app, "strong")[:2] == ["—", f"{table['Mưa tích lũy (mm)']:.2f} mm"]
    assert [url.path for url in requests] == ["/stations/station-2/status", "/stations/station-2/history"]
    assert not app.exception


def test_placeholders_do_not_offer_actions(dashboard):
    app, _, _ = dashboard
    app.run()
    assert all(widget.proto.disabled for widget in app.toggle)
    assert all(widget.proto.disabled for widget in app.selectbox if widget.label in (
        "Trạm dự báo", "Khoảng dự báo", "Trạm điều khiển",
    ))
    assert next(widget for widget in app.text_input if widget.label.startswith("Câu hỏi")).proto.disabled
    assert next(button for button in app.button if button.label == "Truy vấn").proto.disabled
