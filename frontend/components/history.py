from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from constants import RAIN_CHART_GAP, WATER_CHART_GAP
from services.api import ApiError, get_history

MAX_RANGE = timedelta(hours=24)
PRESETS = {
    "15 phút gần nhất": timedelta(minutes=15),
    "1 giờ gần nhất": timedelta(hours=1),
    "6 giờ gần nhất": timedelta(hours=6),
    "24 giờ gần nhất": MAX_RANGE,
}
CUSTOM = "Tùy chỉnh"


def custom_bounds(zone: ZoneInfo) -> tuple[datetime, datetime]:
    if "history_custom_bounds" not in st.session_state:
        end = datetime.now(zone).replace(second=0, microsecond=0)
        st.session_state.history_custom_bounds = (end - timedelta(hours=1), end)
    start, end = st.session_state.history_custom_bounds

    with st.form("history_custom_form", border=False):
        start_col, end_col = st.columns(2)
        start_date = start_col.date_input("Ngày bắt đầu", start.date(), format="DD/MM/YYYY", key="history_start_date")
        start_time = start_col.time_input("Giờ bắt đầu", start.time(), step=60, key="history_start_time")
        end_date = end_col.date_input("Ngày kết thúc", end.date(), format="DD/MM/YYYY", key="history_end_date")
        end_time = end_col.time_input("Giờ kết thúc", end.time(), step=60, key="history_end_time")
        if st.form_submit_button("Áp dụng khoảng thời gian"):
            start = datetime.combine(start_date, start_time, zone)
            end = datetime.combine(end_date, end_time, zone)
            st.session_state.history_custom_bounds = (start, end)
    return start, end


def readings_frame(readings: list[dict], zone: ZoneInfo, chart_gap: timedelta) -> pd.DataFrame:
    frame = pd.DataFrame.from_records(readings)
    timestamps = [datetime.fromisoformat(reading["timestamp"]) for reading in readings]
    frame["timestamp"] = pd.to_datetime(timestamps, utc=True).tz_convert(zone)
    frame = frame.sort_values("timestamp", kind="stable")
    frame["gap_before"] = frame["timestamp"].diff().gt(chart_gap)
    return frame


def render_chart(
    frame: pd.DataFrame,
    field: str,
    unit: str,
    bounds: tuple[datetime, datetime],
    *,
    color: str,
    line_shape: str = "linear",
) -> None:
    # Send local wall-clock dates to Plotly so the display uses UTC+7 in every browser.
    local_dates = frame["timestamp"].dt.tz_localize(None)
    dates, values = [], []
    for date, value, gap_before in zip(local_dates, frame[field], frame["gap_before"], strict=True):
        if gap_before:
            # A null separator breaks the line without introducing a timestamp or a reading.
            dates.append(None)
            values.append(None)
        dates.append(date)
        values.append(value)

    figure = go.Figure(go.Scatter(
        x=dates,
        y=values,
        mode="lines+markers",
        line={"shape": line_shape, "color": color},
        marker={"size": 5},
        connectgaps=False,
        cliponaxis=False,
        hovertemplate=f"%{{x|%d/%m/%Y %H:%M:%S}} (UTC+7)<br>%{{y}} {unit}<extra></extra>",
    ))
    figure.update_layout(
        height=250,
        margin={"l": 0, "r": 12, "t": 12, "b": 0},
        xaxis={
            "type": "date",
            "range": [bound.replace(tzinfo=None) for bound in bounds],
            "tickformat": "%H:%M:%S\n%d/%m",
        },
        yaxis={"title": unit, "rangemode": "tozero", "fixedrange": True},
    )
    st.plotly_chart(figure, key=f"history_chart_{field}", width="stretch")


@st.fragment
def render_history(device_id: str, zone: ZoneInfo) -> None:
    with st.container(border=True):
        st.subheader("Lịch sử quan trắc")
        st.caption(f"Trạm {device_id} · Giờ Việt Nam (UTC+7)")
        filters, actions = st.columns([3, 1], vertical_alignment="bottom")
        choice = filters.selectbox("Khoảng thời gian", [*PRESETS, CUSTOM], index=1)
        refresh = actions.button("Làm mới lịch sử", width="stretch")

        custom = custom_bounds(zone) if choice == CUSTOM else None
        request = (device_id, choice, custom)
        snapshot = st.session_state.get("history_snapshot")
        if refresh or not isinstance(snapshot, dict) or snapshot["request"] != request:
            if custom is None:
                end = datetime.now(zone)
                start = end - PRESETS[choice]
            else:
                start, end = custom

            data, error = None, None
            if start > end:
                error = "Thời gian bắt đầu phải trước hoặc bằng thời gian kết thúc."
            elif end - start > MAX_RANGE:
                error = "Mỗi lần tra cứu tối đa 24 giờ."
            else:
                try:
                    data = get_history(device_id, start, end)
                except ApiError as exc:
                    error = f"Lịch sử chưa tải được. {exc.user_message}"
            snapshot = {"request": request, "bounds": (start, end), "data": data, "error": error}
            st.session_state.history_snapshot = snapshot

        bounds, data, error = snapshot["bounds"], snapshot["data"], snapshot["error"]
        if error:
            st.warning(error)
            return

        start, end = bounds
        st.caption(f"{start:%d/%m/%Y %H:%M:%S} – {end:%d/%m/%Y %H:%M:%S}")
        if not data["water"] and not data["rain"]:
            st.info("Trạm chưa có số đo trong khoảng thời gian đã chọn.")
            return

        st.markdown("**Mực nước**")
        if data["water"]:
            water = readings_frame(data["water"], zone, WATER_CHART_GAP)
            render_chart(water, "water_level", "cm", bounds, color="#1476ab")
        else:
            st.info("Chưa có số đo mực nước trong khoảng thời gian này.")

        if data["rain"]:
            rain = readings_frame(data["rain"], zone, RAIN_CHART_GAP)
            total, rate = st.columns(2)
            with total:
                st.markdown("**Lượng mưa tích lũy từ khi ESP32 khởi động**")
                render_chart(rain, "rain_mm", "mm", bounds, color="#157a70", line_shape="hv")
                st.caption(
                    "Lượng mưa được tích lũy kể từ khi ESP32 khởi động. "
                    "Giá trị có thể giảm khi thiết bị khởi động lại."
                )
            with rate:
                st.markdown("**Cường độ mưa**")
                render_chart(rain, "rain_rate", "mm/h", bounds, color="#6757a6")
        else:
            st.info("Chưa có số đo mưa trong khoảng thời gian này.")
