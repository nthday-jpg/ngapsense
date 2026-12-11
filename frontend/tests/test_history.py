import json
from datetime import UTC, date, datetime, time, timedelta
from urllib.parse import parse_qs

import pytest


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
    app, state, _ = dashboard
    app.run().selectbox(key="history_range").select("Tùy chỉnh").run()
    for widget in app.date_input:
        widget.set_value(date(2026, 12, 7))
    app.time_input[0].set_value(time(13, 1))
    app.time_input[1].set_value(time(13, 2))
    next(button for button in app.button if button.label == "Áp dụng khoảng thời gian").click().run()
    data = app.session_state["history_snapshot"]["data"]
    assert data["items"] == [state["history"][0]]
    assert not app.get("plotly_chart")
    assert any("Chưa đủ số đo liên tiếp" in info.value for info in app.info)
    assert not app.exception


@pytest.mark.parametrize(("kind", "chart_count", "notice"), [
    ("water", 1, "Chưa có số đo mưa"),
    ("single-rain", 0, "Chưa có số đo mực nước"),
    ("zero-rain", 1, "Chưa có số đo mực nước"),
    ("empty", 0, "Trạm chưa có số đo"),
])
def test_partial_or_empty_history(dashboard, sample_reading, kind, chart_count, notice):
    app, state, _ = dashboard
    rain = state["history"][0]
    state["history"] = {
        "water": [sample_reading("06:00:06", 10)],
        "single-rain": [rain],
        "zero-rain": [rain, sample_reading("06:01:13", rain_mm=0, rain_rate=0)],
        "empty": [],
    }[kind]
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
    assert rain_markers["x"] == []
    assert any("Tổng mưa ghi nhận trong khoảng đang xem: 0.28 mm" in node.value for node in app.markdown)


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
