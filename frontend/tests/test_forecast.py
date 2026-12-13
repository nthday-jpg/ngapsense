import pytest


def test_csv_forecast_runs_without_a_station(dashboard):
    pytest.importorskip("joblib")
    pytest.importorskip("sklearn")

    app, state, requests = dashboard
    state["stations"] = []
    app.run()
    assert not app.metric
    requests.clear()

    app.button(key="run_forecast").click().run()
    assert not app.exception
    assert not requests
    assert any("Demo trên dữ liệu mô phỏng" in item.value for item in app.caption)
    assert app.metric[0].value == "47.78 cm"
    assert app.session_state["forecast_result"][0] == pytest.approx(47.904)

    app.run()
    assert app.metric[0].value == "47.78 cm"
