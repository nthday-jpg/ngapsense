from datetime import UTC, datetime

import streamlit as st

from components.alerts import CURRENT_LEVELS, render_alerts
from components.layout import control_unavailable_reason
from components.overview import render_overview
from components.stations import render_station_details, render_station_table
from constants import LIVE_POLL_INTERVAL
from services.monitoring import update_snapshots
from utils.formatting import local_time


@st.fragment(run_every=LIVE_POLL_INTERVAL)
def dashboard(alert_slot, selected: str | None) -> None:
    state = st.session_state
    previous_stations = state.get("dashboard_data", {})
    previous_control = control_unavailable_reason(previous_stations.get(selected), state.get("dashboard_error") is not None)
    update_snapshots(state, False)

    stations = state.get("dashboard_data")
    station_ids = tuple(stations or {})
    station = stations.get(selected) if stations else None
    error = state.dashboard_error
    if (
        station_ids != tuple(previous_stations)
        or previous_control != control_unavailable_reason(station, error is not None)
    ):
        # The shared station selector and command buttons live outside this fragment.
        st.rerun()

    if error is None:
        st.caption(":green[● Đã kết nối backend]")
    else:
        st.warning(f"Dashboard chưa cập nhật được. {error.user_message}")
        if stations is not None:
            st.caption(f"Đang hiển thị dữ liệu lần cuối lúc {local_time(state.dashboard_updated_at)} (UTC+7).")

    alerts = state.get("alerts_data")
    now = datetime.now(UTC)
    render_overview(stations, station, alerts, now, stale=error is not None)
    with st.container(border=True, key="station_panel"):
        render_station_table(stations, now, stale=error is not None)
        if station is not None:
            level_label = "Mức cảnh báo gần nhất" if error else "Mức cảnh báo hiện tại"
            st.write(f"**{level_label}** · {station['device_id']} · {CURRENT_LEVELS[station['current_level']]}")
            render_station_details(station, stale=error is not None)

    with alert_slot.container():
        render_alerts(alerts, state.alerts_error)
