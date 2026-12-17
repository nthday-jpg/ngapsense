from datetime import datetime, timedelta

import pandas as pd
import plotly.express as px
import streamlit as st

from constants import LOCAL_TIME, TELEMETRY_CHART_GAP
from services.api import ApiError, get_history

PRESETS = {
    "15 phút gần nhất": timedelta(minutes=15),
    "1 giờ gần nhất": timedelta(hours=1),
    "6 giờ gần nhất": timedelta(hours=6),
    "24 giờ gần nhất": timedelta(hours=24),
    "7 ngày gần nhất": timedelta(days=7),
    "30 ngày gần nhất": timedelta(days=30),
}


def plot_readings(readings: list[dict], duration: timedelta) -> None:
    data = pd.DataFrame(readings)
    times = pd.to_datetime(data["timestamp"], format="ISO8601", utc=True)
    data["time"] = times.dt.tz_convert(LOCAL_TIME).dt.tz_localize(None)
    data["segment"] = data["time"].diff().gt(TELEMETRY_CHART_GAP).cumsum()
    if data["water_level"].notna().any():
        water = px.line(data, x="time", y="water_level", line_group="segment", markers=True, labels={
            "time": "Thời điểm (UTC+7)", "water_level": "Mực nước (cm)",
        })
        st.plotly_chart(water, key="water_chart", width="stretch")
    else:
        st.info("Chưa có số đo mực nước trong khoảng thời gian này.")

    if data["rain_delta_mm"].notna().any():
        minutes = 1 if duration <= timedelta(hours=1) else 5 if duration <= timedelta(hours=6) else 15
        rain = (
            data.set_index("time")["rain_delta_mm"].resample(f"{minutes}min").sum(min_count=1)
            .rename("rain_mm").reset_index()
        )
        chart = px.bar(rain, x="time", y="rain_mm", labels={
            "time": "Thời điểm (UTC+7)", "rain_mm": f"Mưa / {minutes} phút (mm)",
        })
        zero = rain.loc[rain["rain_mm"] == 0, "time"]
        if not zero.empty:
            chart.add_scatter(x=zero, y=[0] * len(zero), mode="markers", name="0 mm", showlegend=False)
        st.caption(f"Tổng mưa ghi nhận {rain['rain_mm'].sum():.2f} mm. Khoảng mất mẫu không có số đo.")
        st.plotly_chart(chart, key="rain_chart", width="stretch")
    else:
        st.info("Chưa có số đo lượng mưa trong khoảng thời gian này.")


def render_history(device_id: str | None) -> None:
    with st.container(border=True, key="history_panel"):
        st.subheader("Dữ liệu lịch sử", anchor="history")
        if device_id is None:
            st.info("Chưa có trạm để xem lịch sử.")
            return

        filters, actions = st.columns([2, 1], vertical_alignment="bottom")
        choice = filters.selectbox("Khoảng thời gian", list(PRESETS), index=1, key="history_range")
        refresh = actions.button("Làm mới lịch sử", key="refresh_history", width="stretch")
        selection = (device_id, choice)
        if refresh or st.session_state.get("history_selection") != selection:
            end = datetime.now(LOCAL_TIME)
            start = end - PRESETS[choice]
            try:
                st.session_state.history_readings = get_history(device_id, start, end)
            except ApiError as error:
                st.session_state.history_readings = error.user_message
            st.session_state.history_selection = selection
            st.session_state.history_bounds = (start, end)

        readings = st.session_state.history_readings
        start, end = st.session_state.history_bounds
        st.caption(f"{start:%d/%m/%Y %H:%M:%S} – {end:%d/%m/%Y %H:%M:%S} (UTC+7)")
        if isinstance(readings, str):
            st.warning(f"Lịch sử chưa tải được. {readings}")
        elif readings:
            plot_readings(readings, PRESETS[choice])
        else:
            st.info("Trạm chưa có số đo trong khoảng thời gian đã chọn.")
