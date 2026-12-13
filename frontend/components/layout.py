from html import escape

import streamlit as st

from services import api

SECTIONS = {
    "overview": "Tổng quan",
    "stations": "Trạm quan trắc",
    "history": "Dữ liệu lịch sử",
    "alerts": "Cảnh báo",
    "notifications": "Thông báo",
    "forecast": "Dự báo",
    "control": "Điều khiển",
    "accounts": "Tài khoản",
    "query": "Truy vấn thông tin",
}


def render_header():
    with st.container(border=True, key="dashboard_header"):
        title, connection, refresh, account = st.columns([2, 2, 1.5, 1.5], vertical_alignment="center")
        title.subheader("NGAP Sense", anchor=False)
        refresh_now = refresh.button("Làm mới dữ liệu", key="refresh_live", width="stretch")
        account.markdown("**Quản trị viên**")
        account.caption("Chưa tích hợp đăng nhập")
    return refresh_now, connection


def render_sidebar():
    with st.sidebar:
        st.header("NGAP Sense", anchor=False)
        links = "".join(f'<a href="#{anchor}">{escape(label)}</a>' for anchor, label in SECTIONS.items())
        st.html(f'<nav class="dashboard-nav" aria-label="Điều hướng chính">{links}</nav>')


def control_unavailable_reason(station: dict | None, stale: bool) -> str | None:
    if station is None:
        return "Chọn trạm trong bảng giám sát để điều khiển."
    if station["device_id"].startswith("demo-esp32-"):
        return "Trạm live demo không nhận lệnh điều khiển."
    if stale:
        return "Chưa xác minh được trạng thái kết nối của trạm."
    if not station["online"]:
        return "Trạm đang offline."
    return None


def render_device_control(station_ids: list[str], index: int | None, unavailable: str | None) -> None:
    st.subheader("Điều khiển thiết bị", anchor="control")
    st.selectbox("Trạm điều khiển", station_ids, index=index, disabled=True)
    led_on, led_off = st.columns(2)
    buzzer = st.container()
    controls = (
        (led_on, "Bật LED", "led_on", "ESP32 đã bật LED."),
        (led_off, "Tắt LED", "led_off", "ESP32 đã tắt LED."),
        (buzzer, "Phát âm báo", "buzzer_beep", "ESP32 đã phát âm báo."),
    )
    for slot, label, action, success in controls:
        clicked = slot.button(label, key=action, disabled=unavailable is not None, width="stretch")
        if not clicked or unavailable is not None or index is None:
            continue
        try:
            with st.spinner("Đang gửi lệnh và chờ ESP32 xác nhận…"):
                response = api.send_command(station_ids[index], action)
        except api.ApiError:
            st.error("Không thể gửi lệnh hoặc xác minh kết quả.")
        else:
            result = response.get("result")
            if result == "success":
                st.success(success)
            elif result == "error":
                st.error("Thiết bị không thể thực thi lệnh.")
            elif result == "timeout":
                st.warning("Chưa nhận được xác nhận từ thiết bị.")
            else:
                st.error("Không thể gửi lệnh hoặc xác minh kết quả.")
    if unavailable is not None:
        st.caption(unavailable)


def render_extensions(stations: dict, selected: str | None, *, stale: bool) -> None:
    station_ids = list(stations)
    with st.container(key="extension_panels"):
        forecast, control, account = st.columns(3)
        index = station_ids.index(selected) if selected in station_ids else None
        with forecast.container(border=True, key="forecast_panel"):
            st.subheader("Dự báo mực nước", anchor="forecast")
            st.selectbox("Trạm dự báo", station_ids, index=index, disabled=True)
            st.selectbox("Khoảng dự báo", ["+1 giờ", "+3 giờ", "+6 giờ"], disabled=True)
            with st.container(border=True):
                st.caption("Chưa tích hợp mô hình. Biểu đồ dự báo sẽ hiển thị tại đây.")
        with control.container(border=True, key="control_panel"):
            render_device_control(station_ids, index, control_unavailable_reason(stations.get(selected), stale))
        with account.container(border=True, key="account_panel"):
            st.subheader("Tài khoản", anchor="accounts")
            st.write("Khu vực dành cho quản trị viên.")
            st.caption("Chưa triển khai đăng nhập và đăng xuất.")

    with st.container(border=True, key="query_panel"):
        st.subheader("Truy vấn thông tin", anchor="query")
        prompt, action = st.columns([4, 1], vertical_alignment="bottom")
        prompt.text_input("Câu hỏi hoặc yêu cầu tra cứu", disabled=True)
        action.button("Truy vấn", disabled=True, width="stretch")
        st.caption("Chưa tích hợp dịch vụ truy vấn.")
