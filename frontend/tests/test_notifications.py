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


def test_live_poll_does_not_reload_water_alert_settings(dashboard):
    app, state, requests = dashboard
    app.run()
    assert sum(url.path.endswith("/water-alert") for url in requests) == 1
    state["clock"] += 30
    app.run()
    assert sum(url.path.endswith("/water-alert") for url in requests) == 1
    app.button(key="reload_water_alert").click().run()
    assert sum(url.path.endswith("/water-alert") for url in requests) == 2
