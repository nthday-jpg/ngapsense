import streamlit as st

from components.forecast import render_forecast
from components.history import render_history
from components.layout import render_account
from services import api
from utils.formatting import local_time

LEVEL_LABELS = ("🟢 Bình thường", "🟡 Theo dõi", "🟠 Cảnh báo", "🔴 Nguy hiểm")
MEASUREMENTS = {
    "water_level": "Mực nước (cm)",
    "rain_mm": "Mưa tích lũy (mm)",
    "rain_rate": "Cường độ mưa (mm/h)",
}


def station_row(station: dict) -> dict:
    reading = station["reading"] or {}
    return {
        "Mã trạm": station["device_id"],
        "Kết nối": "🟢 Online" if station["online"] else "🟠 Offline",
        **{label: reading.get(field) for field, label in MEASUREMENTS.items()},
        "Số đo gần nhất (UTC+7)": local_time(reading.get("timestamp")),
    }


def render_thresholds(station: dict | None) -> None:
    if station is None:
        st.info("Chưa có trạm để thiết lập ngưỡng cảnh báo.")
        return

    device_id = station["device_id"]
    with st.form(f"water_alert_form_{device_id}"):
        watch = st.number_input("Ngưỡng theo dõi (cm)", value=station["watch_cm"])
        warning = st.number_input("Ngưỡng cảnh báo (cm)", value=station["warning_cm"])
        danger = st.number_input("Ngưỡng nguy hiểm (cm)", value=station["danger_cm"])
        if st.form_submit_button("Lưu ngưỡng"):
            try:
                api.save_water_alert(device_id, watch, warning, danger)
            except api.ApiError as error:
                message = "Cần 0 < theo dõi < cảnh báo < nguy hiểm." if error.code == 422 else error.user_message
                st.error(message)
            else:
                st.success("Đã lưu ngưỡng cảnh báo.")


def render_device_control(station: dict | None) -> None:
    st.subheader("Điều khiển thiết bị", anchor="control")
    if station is None:
        st.caption("Chọn trạm quan trắc để điều khiển.")
        return

    device_id = station["device_id"]
    st.caption(device_id)
    reason = None
    if device_id.startswith("demo-esp32-"):
        reason = "Trạm live demo không nhận lệnh điều khiển."
    elif not station["online"]:
        reason = "Trạm đang offline."

    led_columns = st.columns(3)
    buzzer_columns = st.columns(2)
    controls = zip(led_columns + buzzer_columns, (
        ("Bật LED", "led_on"), ("Tắt LED", "led_off"), ("LED nhấp nháy", "led_blink"),
        ("Phát âm báo", "buzzer_beep"), ("Dừng âm báo", "buzzer_stop"),
    ))
    for column, (label, action) in controls:
        if column.button(label, key=action, disabled=reason is not None, width="stretch"):
            try:
                api.send_command(device_id, action)
            except api.ApiError as error:
                st.error(f"Không gửi được lệnh. {error.user_message}")
            else:
                st.success("Đã gửi lệnh.")
    if reason is not None:
        st.caption(reason)


@st.fragment(run_every=5)
def dashboard() -> None:
    with st.container(border=True, key="dashboard_header"):
        title, refresh, account = st.columns([2, 1.5, 1.5], vertical_alignment="center")
        title.subheader("NGAP Sense", anchor=False)
        refresh.button("Làm mới dữ liệu", key="refresh_live", width="stretch")
        account.text(st.session_state.username)

    try:
        data = api.get_dashboard()
    except api.ApiError as error:
        st.warning(f"Dashboard chưa cập nhật được. {error.user_message}")
        render_account()
        return

    stations = {station["device_id"]: station for station in data["stations"]}
    alerts = data["alerts"]
    if st.session_state.get("selected_station") not in stations:
        st.session_state.selected_station = next(iter(stations), None)
    selected = st.selectbox("Trạm quan trắc", list(stations), key="selected_station", disabled=not stations)
    station = stations.get(selected)
    reading = (station["reading"] or {}) if station else {}
    st.header("Tổng quan hệ thống", anchor="overview")
    columns = st.columns(5)
    for column, (field, label) in zip(columns, list(MEASUREMENTS.items())[:2]):
        value = reading.get(field)
        column.metric(label, "—" if value is None else f"{value:.2f}")
    columns[2].metric("Tổng số trạm", len(stations))
    columns[3].metric("Trạm online", sum(item["online"] for item in stations.values()))
    columns[4].metric("Cảnh báo gần đây", len(alerts))

    with st.container(border=True, key="station_panel"):
        st.subheader("Giám sát trạm quan trắc", anchor="stations")
        if stations:
            st.dataframe([station_row(item) for item in stations.values()], hide_index=True, placeholder="—")
            st.write(f"**{selected}** · {LEVEL_LABELS[station['current_level']]}")
        else:
            st.info("Chưa có trạm quan trắc.")

    render_forecast(selected)
    render_history(selected)
    alerts_column, notifications = st.columns([3, 2])
    with alerts_column.container(border=True, key="alert_panel"):
        st.subheader("Cảnh báo gần đây", anchor="alerts")
        if alerts:
            st.dataframe([
                {
                    "Mã trạm": alert["device_id"],
                    "Mức cảnh báo": LEVEL_LABELS[alert["level"]],
                    "Mực nước (cm)": alert["water_level"],
                    "Thời điểm (UTC+7)": local_time(alert["timestamp"]),
                }
                for alert in alerts
            ], hide_index=True)
        else:
            st.info("Chưa ghi nhận cảnh báo.")
    with notifications.container(border=True, key="notification_panel"):
        st.subheader("Trung tâm thông báo", anchor="notifications")
        render_thresholds(station)
    control, account = st.columns([2, 1])
    with control.container(border=True, key="control_panel"):
        render_device_control(station)
    with account:
        render_account()
