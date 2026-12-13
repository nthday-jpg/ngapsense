def test_water_alert_form_saves_three_thresholds_per_station(dashboard):
    app, state, _ = dashboard
    app.run()
    labels = ("Ngưỡng theo dõi (cm)", "Ngưỡng cảnh báo (cm)", "Ngưỡng nguy hiểm (cm)")
    inputs = [next(widget for widget in app.number_input if widget.label == label) for label in labels]
    assert [widget.value for widget in inputs] == [10, 30, 45]
    for widget, value in zip(inputs, (12, 42.5, 50)):
        widget.set_value(value)
    next(button for button in app.button if button.label == "Lưu ngưỡng").click().run()
    assert state["water_alerts"] == {"station-1": {"watch_cm": 12, "warning_cm": 42.5, "danger_cm": 50}}
    assert any("42.5 cm" in node.value for node in app.caption)

    app.selectbox(key="selected_station").select("station-2").run()
    assert [widget.value for widget in app.number_input if widget.label in labels] == [10, 30, 45]
    app.selectbox(key="selected_station").select("station-1").run()
    assert [widget.value for widget in app.number_input if widget.label in labels] == [12, 42.5, 50]
    next(button for button in app.button if button.label == "Khôi phục mặc định").click().run()
    assert state["water_alerts"] == {"station-1": {"watch_cm": 10, "warning_cm": 30, "danger_cm": 45}}
    assert [widget.value for widget in app.number_input if widget.label in labels] == [10, 30, 45]
    assert not app.exception


def test_live_poll_does_not_reload_water_alert_settings(dashboard):
    app, state, requests = dashboard
    app.run()
    assert sum(url.path.endswith("/water-alert") for url in requests) == 1
    assert any("Mức cảnh báo hiện tại" in node.value and "Bình thường" in node.value for node in app.markdown)
    state["stations"][0]["current_level"] = 3
    state["clock"] += 30
    app.run()
    assert any("Mức cảnh báo hiện tại" in node.value and "Nguy hiểm" in node.value for node in app.markdown)
    assert sum(url.path.endswith("/water-alert") for url in requests) == 1
    app.button(key="reload_water_alert").click().run()
    assert sum(url.path.endswith("/water-alert") for url in requests) == 2
