from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest


def test_forecast_uses_selected_station_history_and_fills_missing_inputs(dashboard, monkeypatch):
    pytest.importorskip("joblib")
    pytest.importorskip("sklearn")
    from components import forecast

    bundle = forecast.load_forecast_model()
    model = Mock(wraps=bundle["model"])
    monkeypatch.setattr(forecast, "load_forecast_model", lambda: bundle | {"model": model})
    app, _, requests = dashboard
    app.run()
    requests.clear()

    app.button(key="run_forecast").click().run()
    assert not app.exception
    assert [url.path for url in requests if url.path.endswith("/history")] == ["/stations/station-1/history"]
    result = app.session_state["forecast_result"]
    assert result.current == 12
    inputs = model.predict.call_args.args[0].iloc[0]
    assert inputs["water_level_cm"] == 12
    assert inputs[["water_level_lag_30m", "rainfall_mm_60m", "tide_level_cm", "drainage_restricted"]].eq(0).all()
    assert result.target_time == datetime(2026, 12, 7, 6, 31, 8, tzinfo=UTC)
    assert any(metric.value.endswith(" cm") for metric in app.metric)

    app.run()
    assert app.metric
    app.selectbox(key="selected_station").select("station-2").run()
    assert not any(metric.value.endswith(" cm") for metric in app.metric)


def test_forecast_discards_legacy_csv_result(dashboard):
    app, _, _ = dashboard
    app.session_state["forecast_result"] = (47.90, 47.78)

    app.run()

    assert not app.exception
    assert not any(metric.value.endswith(" cm") for metric in app.metric)
    assert "forecast_result" not in app.session_state
    assert not app.button(key="run_forecast").proto.disabled


def test_forecast_without_history_or_station(dashboard):
    app, state, _ = dashboard
    state["history"] = []
    app.run().button(key="run_forecast").click().run()
    assert not any(metric.value.endswith(" cm") for metric in app.metric)
    assert any("chưa có số đo trong 65 phút" in item.value for item in app.info)

    state["stations"] = []
    state["clock"] += 5
    app.run()
    assert app.button(key="run_forecast").proto.disabled


def test_features_sum_delta_in_existing_windows_and_handle_missing_input(api):
    from components.forecast import station_features

    end = datetime(2026, 12, 7, 6, 10, tzinfo=UTC)
    readings = [
        {"timestamp": (end - timedelta(minutes=65) + timedelta(seconds=5 * i)).isoformat(),
         "water_level": i, "rain_mm": i / 100, "rain_delta_mm": 0.01, "uptime_ms": i * 5000}
        for i in range(781)
    ]
    features = station_features(readings, end)
    assert features["water_level_lag_30m"] == 420
    assert features["water_level_change_5m"] == 60
    assert features["rainfall_mm_60m"] == pytest.approx(7.2)

    readings[-1].update(rain_mm=0, uptime_ms=0)
    assert station_features(readings, end)["rainfall_mm_5m"] == pytest.approx(0.6)
    for row in readings[-5:]:
        row["rain_delta_mm"] = None
    assert "rainfall_mm_5m" not in station_features(readings, end)
