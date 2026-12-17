def test_dashboard_switches_stations_alerts_thresholds_and_control(dashboard):
    app, state, requests = dashboard
    state["alerts"] = [
        {"device_id": "station-1", "level": 3, "water_level": 48, "timestamp": state["latest"]["timestamp"]},
    ]
    state["water_alerts"]["station-2"] = {"watch_cm": 15.0, "warning_cm": 35.0, "danger_cm": 55.0}
    app.run()
    assert not app.exception
    assert [request.path for request in requests] == ["/dashboard", "/stations/station-1/history"]
    assert "Nguy hiểm" in str(app.dataframe[1].value)
    assert app.number_input[0].value == 10.0
    assert not app.button(key="led_on").proto.disabled

    app.selectbox(key="selected_station").select("station-2").run()
    assert requests[-1].path == "/stations/station-2/history"
    assert app.number_input[0].value == 15.0
    assert app.button(key="led_on").proto.disabled
    state["stations"][1]["online"] = True
    app.button(key="refresh_live").click().run()
    assert requests[-1].path == "/dashboard"
    app.button(key="led_on").click().run()
    assert state["commands"] == [("station-2", "led_on")]
    assert app.success[0].value == "Đã gửi lệnh."
    app.run()
    assert state["commands"] == [("station-2", "led_on")]


def test_dashboard_disables_demo_and_recovers_from_api_failure(dashboard):
    app, state, _ = dashboard
    state["stations"] = [{"device_id": "demo-esp32-01", "online": True}]
    app.run()
    assert app.button(key="led_on").proto.disabled

    state["unavailable"] = True
    app.run()
    assert not app.exception and not app.dataframe
    assert "Dashboard chưa cập nhật được" in app.warning[0].value
    state["unavailable"] = False
    state["stations"] = []
    app.run()
    assert not app.exception
    assert app.selectbox(key="selected_station").proto.disabled
    assert app.button(key="run_forecast").proto.disabled


def test_water_alert_form_saves_thresholds_for_selected_station(dashboard):
    app, state, requests = dashboard
    app.run().selectbox(key="selected_station").select("station-2").run()
    for widget, value in zip(app.number_input, (15, 35, 55)):
        widget.set_value(value)
    next(button for button in app.button if button.label == "Lưu ngưỡng").click().run()
    assert requests[-1].path == "/stations/station-2/water-alert"
    assert state["water_alerts"] == {"station-2": {"watch_cm": 15, "warning_cm": 35, "danger_cm": 55}}
    assert app.success[0].value == "Đã lưu ngưỡng cảnh báo."
    app.selectbox(key="selected_station").select("station-1").run()
    assert app.number_input[0].value == 10.0
