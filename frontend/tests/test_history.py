import json
from datetime import UTC, datetime, timedelta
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
    app.selectbox(key="selected_station").select("station-2").run()
    assert len(history_requests(requests)) == 2
    assert history_requests(requests)[-1].path == "/stations/station-2/history"
    for preset, days in (("7 ngày gần nhất", 7), ("30 ngày gần nhất", 30)):
        app.selectbox(key="history_range").select(preset).run()
        start, end = bounds(history_requests(requests)[-1])
        assert end - start == timedelta(days=days)
    app.button(key="refresh_history").click().run()
    assert len(history_requests(requests)) == 5
    assert app.selectbox(key="selected_station").value == "station-2"
    assert not app.exception


@pytest.mark.parametrize(("kind", "chart_count", "notice"), [
    ("water", 1, "Chưa đủ cặp số đo mưa"),
    ("single-rain", 0, "Chưa có số đo mực nước"),
    ("zero-rain", 1, "Chưa có số đo mực nước"),
    ("empty", 0, "Trạm chưa có số đo"),
])
def test_partial_or_empty_history(dashboard, sample_reading, kind, chart_count, notice):
    app, state, _ = dashboard
    rain = state["history"][-1]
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


def test_history_chart_preserves_missing_water_and_plots_rain_increments(dashboard):
    app, _, _ = dashboard
    chart, = [json.loads(chart.proto.spec) for chart in app.run().get("plotly_chart")]
    water, rain = chart["data"]
    assert water["y"] == [10.0, None, 11.0, 12.0, None, 12.0, None, None]
    assert water["connectgaps"] is False
    assert [value for value in rain["y"] if value is not None] == pytest.approx([0.28])
    assert chart["layout"]["xaxis"]["matches"] == "x2"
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
