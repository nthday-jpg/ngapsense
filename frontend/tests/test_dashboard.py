import json
from datetime import UTC, datetime, timedelta
from xml.etree import ElementTree

import pytest


def overview(app, element):
    grid = next(node.proto.body for node in app.get("html") if node.proto.body.startswith('<dl class="dashboard-kpis">'))
    return [node.text for node in ElementTree.fromstring(grid).findall(f"./div/dd/{element}")]


def test_dashboard_polling_and_manual_refresh_preserve_selection(dashboard):
    app, state, requests = dashboard
    app.run()
    batch = ["/dashboard", "/alerts"]
    assert [url.path for url in requests[:2]] == batch

    requests.clear()
    app.selectbox(key="history_station").select("station-2").run()
    assert [url.path for url in requests] == ["/stations/station-2/history"]

    requests.clear()
    state["clock"] += 4
    app.run()
    assert not requests
    state["clock"] += 1
    app.run()
    assert [url.path for url in requests] == ["/dashboard"]

    requests.clear()
    state["clock"] += 25
    app.run()
    assert [url.path for url in requests] == batch

    requests.clear()
    app.button(key="refresh_live").click().run()
    assert [url.path for url in requests] == batch
    assert app.selectbox(key="history_station").value == "station-2"
    assert not app.exception


def test_no_stations(dashboard):
    app, state, requests = dashboard
    state["stations"] = []
    app.run().run()
    assert [url.path for url in requests] == ["/dashboard", "/alerts"]
    assert any("Chưa có trạm quan trắc" in notice.value for notice in app.info)
    assert overview(app, "strong") == ["—", "—", "0", "0 / 0", "0"]
    assert all(app.button(key=action).proto.disabled for action in ("led_on", "led_off", "buzzer_beep"))
    assert not app.exception


def test_first_request_failure_has_no_snapshot_until_recovery(dashboard):
    app, state, _ = dashboard
    state["unavailable"] = True
    app.run()
    assert overview(app, "strong") == ["—"] * 5
    assert any("Không kết nối được với backend" in message.value for message in app.warning)
    assert not any("Đang hiển thị dữ liệu lần cuối" in message.value for message in app.caption)

    state["unavailable"] = False
    state["clock"] += 5
    app.run()
    assert overview(app, "strong")[2:4] == ["2", "1 / 2"]
    assert app.selectbox(key="history_station").value == "station-1"
    assert not app.exception


@pytest.mark.parametrize("failure", ["connection", "http"])
def test_snapshot_failure_and_recovery_keep_selection_and_last_online_state(dashboard, failure):
    app, state, requests = dashboard
    app.run().selectbox(key="history_station").select("station-2").run()
    if failure == "connection":
        state["unavailable"] = True
    else:
        state["http_errors"]["/dashboard"] = 503
    requests.clear()
    app.button(key="refresh_live").click().run()
    assert [url.path for url in requests] == ["/dashboard", "/alerts"]
    assert any("Dashboard chưa cập nhật được" in message.value for message in app.warning)
    assert any("Đang hiển thị dữ liệu lần cuối" in message.value for message in app.caption)
    assert overview(app, "strong")[2:4] == ["2", "1 / 2"]
    assert app.dataframe[0].value.iloc[0]["Kết nối"] == "Lần cuối: Online"
    assert app.selectbox(key="history_station").value == "station-2"

    state["unavailable"] = False
    state["http_errors"].clear()
    state["stations"][1]["online"] = True
    state["clock"] += 5
    app.run()
    assert overview(app, "strong")[3] == "2 / 2"
    assert not any("Dashboard chưa cập nhật được" in message.value for message in app.warning)
    assert app.selectbox(key="history_station").value == "station-2"
    assert not app.exception


def test_alert_failure_keeps_global_alert_snapshot(dashboard):
    app, state, _ = dashboard
    state["alerts"] = [state["latest"] | {"device_id": "station-1", "level": "warning"}]
    app.run()
    assert overview(app, "strong")[-1] == "1"
    assert any("100 sự kiện gần nhất toàn hệ thống" in node.value for node in app.caption)
    state["http_errors"]["/alerts"] = 500
    state["clock"] += 30
    app.run()
    assert overview(app, "strong")[-1] == "1"
    assert any("cảnh báo từ lần tải cuối" in node.value for node in app.caption)
    assert not app.exception


def test_membership_changes_update_history_and_form_options(dashboard):
    app, state, _ = dashboard
    app.run().selectbox(key="history_station").select("station-2").run()
    state["stations"][:] = [state["stations"][0]]
    state["clock"] += 5
    app.run()
    assert app.selectbox(key="history_station").options == ["station-1"]
    assert app.selectbox(key="history_station").value == "station-1"
    assert app.selectbox(key="water_alert_station").options == ["station-1"]
    assert not app.exception


@pytest.mark.parametrize(("age", "freshness"), [(10, "Dữ liệu mới"), (15, "Dữ liệu mới"), (16, "Dữ liệu đã cũ")])
def test_telemetry_freshness(api, sample_reading, age, freshness):
    from components.stations import station_row

    now = datetime(2026, 12, 7, 6, 10, tzinfo=UTC)
    timestamp = now - timedelta(seconds=age)
    latest = sample_reading("06:00:00", 0, 0, 0) | {"timestamp": timestamp.isoformat()}
    row = station_row({"device_id": "station-2", "online": False, "reading": latest}, now, False)
    assert row["Cập nhật telemetry"] == f"07/12/2026 13:09:{60 - age:02} · {freshness}"
    assert row["Mực nước (cm)"] == 0
    assert row["Mưa tích lũy (mm)"] == 0


def test_station_details_show_rssi_and_time_from_latest_telemetry(dashboard):
    app, _, _ = dashboard
    app.run()
    assert any(node.value == "-58 dBm" for node in app.caption)
    assert any(node.value == "07/12/2026 13:05:09" for node in app.caption)
    assert not app.exception


def test_overview_filters_and_table_selection(dashboard):
    from streamlit.proto.WidgetStates_pb2 import WidgetStates

    app, state, requests = dashboard
    state["latest_by_device"]["station-2"] = state["history"][0]
    state["alerts"] = [
        state["latest"] | {"level": "warning", "device_id": "station-1"},
        state["history"][1] | {"level": "watch", "device_id": "station-2"},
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
    assert next(widget for widget in app.selectbox if widget.label == "Trạm điều khiển").value == "station-2"
    assert all(app.button(key=action).proto.disabled for action in ("led_on", "led_off", "buzzer_beep"))
    assert app.expander[0].label == "Chi tiết trạm · station-2"
    assert overview(app, "strong")[:2] == ["—", f"{table['Mưa tích lũy (mm)']:.2f} mm"]
    assert [url.path for url in requests] == ["/stations/station-2/history"]
    assert not app.exception


@pytest.mark.parametrize(("action", "result", "level", "message"), [
    ("led_on", "success", "success", "ESP32 đã bật LED."),
    ("led_off", "success", "success", "ESP32 đã tắt LED."),
    ("buzzer_beep", "success", "success", "ESP32 đã phát âm báo."),
    ("buzzer_beep", "error", "error", "Thiết bị không thể thực thi lệnh."),
    ("led_on", "timeout", "warning", "Chưa nhận được xác nhận từ thiết bị."),
    ("led_on", "unavailable", "error", "Không thể gửi lệnh hoặc xác minh kết quả."),
])
def test_command_button_reports_result_and_never_resends(dashboard, action, result, level, message):
    app, state, requests = dashboard
    command_path = "/stations/station-1/command"
    if result == "unavailable":
        state["http_errors"][command_path] = 503
    else:
        state["command_result"] = {"result": result}
        if result == "error":
            state["command_result"]["error"] = "buzzer_busy"

    app.run()
    assert not app.button(key=action).proto.disabled
    app.button(key=action).click().run()
    assert any(node.value == message for node in getattr(app, level))
    if result != "unavailable":
        assert state["commands"] == [("station-1", action)]

    state["clock"] += 5
    app.run().button(key="refresh_live").click().run()
    assert [url.path for url in requests].count(command_path) == 1
    assert not app.exception


def test_control_disables_for_demo_and_rechecks_live_station_status(dashboard):
    app, state, _ = dashboard
    state["stations"] = [{"device_id": "demo-esp32-1", "online": True, "last_heartbeat_at": None}]
    app.run()
    assert all(app.button(key=action).proto.disabled for action in ("led_on", "led_off", "buzzer_beep"))
    assert any("Trạm live demo không nhận lệnh" in caption.value for caption in app.caption)

    state["stations"][0]["device_id"] = "station-1"
    state["clock"] += 5
    app.run()
    assert not app.button(key="led_on").proto.disabled
    state["stations"][0]["online"] = False
    state["clock"] += 5
    app.run()
    assert app.button(key="led_on").proto.disabled
    state["stations"][0]["online"] = True
    state["clock"] += 5
    app.run()
    assert not app.button(key="led_on").proto.disabled
    assert not app.exception


def test_placeholders_do_not_offer_actions(dashboard):
    app, _, _ = dashboard
    app.run()
    assert not app.toggle
    assert all(widget.proto.disabled for widget in app.selectbox if widget.label in (
        "Trạm dự báo", "Khoảng dự báo", "Trạm điều khiển",
    ))
    assert next(widget for widget in app.text_input if widget.label.startswith("Câu hỏi")).proto.disabled
    assert next(button for button in app.button if button.label == "Truy vấn").proto.disabled
