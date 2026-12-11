from html import escape

import streamlit as st

from services.api import ApiError
from utils.formatting import local_time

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


def render_system_health(column, health: dict, dashboard_error: ApiError | None) -> None:
    if dashboard_error is None:
        column.write(":green[● Đã kết nối backend]")
    elif isinstance(dashboard_error.code, int):
        column.warning("Backend phản hồi · Dashboard chưa tải được.")
    else:
        column.warning("Backend · Chưa xác nhận kết nối")

    database = health["database"]
    if database == "unavailable":
        column.warning("PostgreSQL · Tạm thời chưa khả dụng")
    else:
        label = "Truy vấn được" if database == "connected" else "Chưa kiểm tra được"
        column.caption(f"PostgreSQL · {label}")

    mqtt = health["mqtt"]
    if mqtt is None:
        label = "Chưa kiểm tra được"
    elif not mqtt["connected"]:
        label = "Chưa kết nối broker"
    elif not mqtt["subscribed"]:
        label = "Đã kết nối broker · Chưa xác nhận subscription"
    else:
        label = "Đã kết nối broker · Subscription đã được chấp nhận"
    column.caption(f"MQTT · {label}")
    column.caption(f"Lần kiểm tra PostgreSQL và MQTT (UTC+7) · {local_time(health['checked_at'])}")


def render_sidebar():
    with st.sidebar:
        st.header("NGAP Sense", anchor=False)
        links = "".join(f'<a href="#{anchor}">{escape(label)}</a>' for anchor, label in SECTIONS.items())
        st.html(f'<nav class="dashboard-nav" aria-label="Điều hướng chính">{links}</nav>')


def render_extensions(station_ids, selected):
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
            st.subheader("Điều khiển thiết bị", anchor="control")
            st.selectbox("Trạm điều khiển", station_ids, index=index, disabled=True)
            led, buzzer = st.columns(2)
            led.toggle("LED", disabled=True)
            buzzer.toggle("Buzzer", disabled=True)
            st.caption("Chưa hỗ trợ gửi lệnh. Kết quả lệnh sẽ hiển thị tại đây.")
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
