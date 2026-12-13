from datetime import UTC, datetime

import streamlit as st

from components.alerts import render_alerts
from components.layout import control_unavailable_reason, render_header
from components.overview import render_overview
from components.stations import render_station_details, render_station_table
from constants import LIVE_POLL_INTERVAL
from services.monitoring import update_snapshots
from utils.formatting import local_time


@st.fragment(run_every=LIVE_POLL_INTERVAL)
def dashboard(alert_slot) -> None:
    state = st.session_state
    refresh, connection = render_header()
    previous_stations = state.get("dashboard_data", {})
    selected = state.get("selected_station")
    previous_control = control_unavailable_reason(previous_stations.get(selected), state.get("dashboard_error") is not None)
    update_snapshots(state, refresh)

    stations = state.get("dashboard_data")
    station_ids = tuple(stations or {})
    if selected not in station_ids:
        selected = next(iter(station_ids), None)
    station = stations.get(selected) if stations else None
    error = state.dashboard_error
    state.selected_station = selected
    if (
        state.get("history_station") != selected
        or station_ids != tuple(previous_stations)
        or previous_control != control_unavailable_reason(station, error is not None)
    ):
        state.history_station = selected
        # Refresh panels outside this fragment when their station or controls change.
        st.rerun()

    if error is None:
        connection.write(":green[● Đã kết nối backend]")
    else:
        connection.write(":orange[● Dashboard chưa cập nhật]")
        st.warning(f"Dashboard chưa cập nhật được. {error.user_message}")
        if stations is not None:
            st.caption(f"Đang hiển thị dữ liệu lần cuối lúc {local_time(state.dashboard_updated_at)} (UTC+7).")

    alerts = state.get("alerts_data")
    now = datetime.now(UTC)
    render_overview(stations, station, alerts, now, stale=error is not None)
    with st.container(border=True, key="station_panel"):
        render_station_table(stations, selected, now, state.get("dashboard_updated_at"), stale=error is not None)
        if station is not None:
            render_station_details(station, stale=error is not None)

    with alert_slot.container():
        render_alerts(alerts, state.alerts_error)
