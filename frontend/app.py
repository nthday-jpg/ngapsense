from pathlib import Path

import streamlit as st

from components.auth import render_auth
from components.dashboard import dashboard
from components.forecast import render_forecast
from components.history import render_history
from components.layout import render_extensions, render_header, render_sidebar
from components.notifications import render_water_alert
from services.monitoring import update_snapshots


if __name__ == "__main__":
    st.set_page_config(page_title="NGAP Sense", layout="wide")
    st.html(Path(__file__).with_name("styles.css"))
    if not st.session_state.get("access_token"):
        render_auth()
        st.stop()

    render_sidebar()
    update_snapshots(st.session_state, render_header())
    stations = st.session_state.get("dashboard_data", {})
    if st.session_state.get("selected_station") not in stations:
        st.session_state.selected_station = next(iter(stations), None)
    selected = st.selectbox("Trạm quan trắc", list(stations), key="selected_station", disabled=not stations)

    live_panel = st.container()
    history_panel = st.container()
    with st.container():
        alerts, notifications = st.columns([3, 2])
        with alerts.container(border=True, key="alert_panel"):
            st.subheader("Cảnh báo gần đây", anchor="alerts")
            alert_slot = st.empty()
        with notifications.container(border=True, key="notification_panel"):
            st.subheader("Trung tâm thông báo", anchor="notifications")
            notification_slot = st.empty()

    with live_panel:
        dashboard(alert_slot, selected)
        render_forecast(selected)
    with history_panel:
        render_history(selected)
    with notification_slot.container():
        render_water_alert(selected)
    render_extensions(stations, selected, stale=st.session_state.dashboard_error is not None)
