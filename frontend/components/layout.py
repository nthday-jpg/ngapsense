from html import escape

import streamlit as st

from components.chatbot import render_chatbot
from services import api

SECTIONS = {
    "overview": "Tổng quan",
    "stations": "Trạm quan trắc",
    "forecast": "Dự báo mực nước",
    "history": "Dữ liệu lịch sử",
    "alerts": "Cảnh báo",
    "notifications": "Thông báo",
    "control": "Điều khiển",
    "accounts": "Tài khoản",
    "query": "Truy vấn thông tin",
}


def render_header() -> bool:
    with st.container(border=True, key="dashboard_header"):
        title, refresh, account = st.columns([2, 1.5, 1.5], vertical_alignment="center")
        title.subheader("NGAP Sense", anchor=False)
        refresh_now = refresh.button("Làm mới dữ liệu", key="refresh_live", width="stretch")
        account.markdown("**Quản trị viên**")
        account.text(st.session_state.username)
    return refresh_now


def render_sidebar():
    with st.sidebar:
        st.header("NGAP Sense", anchor=False)
        links = "".join(f'<a href="#{anchor}">{escape(label)}</a>' for anchor, label in SECTIONS.items())
        st.html(f'<nav class="dashboard-nav" aria-label="Điều hướng chính">{links}</nav>')


def control_unavailable_reason(station: dict | None, stale: bool) -> str | None:
    if station is None:
        return "Chọn trạm quan trắc để điều khiển."
    if station["device_id"].startswith("demo-esp32-"):
        return "Trạm live demo không nhận lệnh điều khiển."
    if stale:
        return "Chưa xác minh được trạng thái kết nối của trạm."
    if not station["online"]:
        return "Trạm đang offline."
    return None


def render_device_control(device_id: str | None, unavailable: str | None) -> None:
    st.subheader("Điều khiển thiết bị", anchor="control")
    if device_id is not None:
        st.caption(device_id)
    led_on, led_off, led_blink = st.columns(3)
    buzzer_beep, buzzer_stop = st.columns(2)
    controls = (
        (led_on, "Bật LED", "led_on", "ESP32 đã bật LED."),
        (led_off, "Tắt LED", "led_off", "ESP32 đã tắt LED."),
        (led_blink, "LED nhấp nháy", "led_blink", "ESP32 đã nhận chế độ LED nhấp nháy."),
        (buzzer_beep, "Phát âm báo", "buzzer_beep", "ESP32 đã phát âm báo."),
        (buzzer_stop, "Dừng âm báo", "buzzer_stop", "ESP32 đã dừng âm báo."),
    )
    for slot, label, action, success in controls:
        clicked = slot.button(label, key=action, disabled=unavailable is not None, width="stretch")
        if not clicked or device_id is None:
            continue
        try:
            with st.spinner("Đang gửi lệnh và chờ ESP32 xác nhận…"):
                response = api.send_command(device_id, action)
        except api.ApiError:
            st.error("Không thể gửi lệnh hoặc xác minh kết quả.")
        else:
            result = response["result"]
            if result == "success":
                st.success(success)
            elif result == "error":
                st.error("Thiết bị không thể thực thi lệnh.")
            else:
                st.warning("Chưa nhận được xác nhận từ thiết bị.")
    if unavailable is not None:
        st.caption(unavailable)


def render_extensions(stations: dict, selected: str | None, *, stale: bool) -> None:
    with st.container(key="extension_panels"):
        control, account = st.columns([2, 1])
        with control.container(border=True, key="control_panel"):
            render_device_control(selected, control_unavailable_reason(stations.get(selected), stale))
        with account.container(border=True, key="account_panel"):
            st.subheader("Tài khoản", anchor="accounts")
            with st.form("account_email", clear_on_submit=True):
                email = st.text_input("Email mới", help="Để trống rồi lưu để xóa email.")
                if st.form_submit_button("Lưu email"):
                    try:
                        st.session_state.email = api.save_email(st.session_state.user_id, email)
                    except api.ApiError as error:
                        st.error(error.user_message)
                    else:
                        st.success("Đã lưu email.")
            st.text(f"Email đang sử dụng: {st.session_state.get('email') or 'Chưa cập nhật'}")
            st.button("Đăng xuất", key="logout", on_click=st.session_state.clear)

    render_chatbot()
