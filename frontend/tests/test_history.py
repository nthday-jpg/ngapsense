from datetime import datetime, timedelta
from urllib.parse import parse_qs

import pytest


def history_requests(requests):
    return [request for request in requests if request.path.endswith("/history")]


def test_history_requests_only_for_new_filters_or_explicit_refresh(dashboard):
    app, _, requests = dashboard
    app.run().button(key="refresh_live").click().run()
    assert len(history_requests(requests)) == 1
    params = parse_qs(history_requests(requests)[0].query)
    assert datetime.fromisoformat(params["end"][0]) - datetime.fromisoformat(params["start"][0]) == timedelta(hours=1)
    app.selectbox(key="selected_station").select("station-2").run()
    assert history_requests(requests)[-1].path == "/stations/station-2/history"
    app.selectbox(key="history_range").select("30 ngày gần nhất").run()
    app.button(key="refresh_history").click().run()
    assert len(history_requests(requests)) == 4
    assert not app.exception


@pytest.mark.parametrize(("delta", "chart_count", "message"), [
    (None, 0, "Chưa có số đo lượng mưa"),
    (0, 1, "Tổng mưa ghi nhận 0.00 mm"),
    (0.2794, 1, "Tổng mưa ghi nhận 0.28 mm"),
])
def test_history_uses_measured_increment_and_distinguishes_unknown_and_zero(dashboard, sample_reading, delta, chart_count, message):
    app, state, _ = dashboard
    state["history"] = [sample_reading("06:00:06", rain_mm=100, rain_delta_mm=delta)]
    app.run()
    assert not app.exception
    assert len(app.get("plotly_chart")) == chart_count
    assert any(node.value.startswith(message) for node in [*app.info, *app.caption])


def test_history_renders_water_and_rain_then_retries_after_api_failure(dashboard):
    app, state, _ = dashboard
    app.run()
    assert len(app.get("plotly_chart")) == 2
    assert any("Tổng mưa ghi nhận 0.56 mm" in node.value for node in app.caption)
    state["transport_errors"].add("/stations/station-1/history")
    app.button(key="refresh_history").click().run()
    assert "Không kết nối" in app.warning[-1].value
    assert not app.get("plotly_chart")
    state["transport_errors"].clear()
    app.button(key="refresh_history").click().run()
    assert len(app.get("plotly_chart")) == 2
    assert not app.exception
