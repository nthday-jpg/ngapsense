from datetime import datetime, timedelta

import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from constants import LOCAL_TIME, TELEMETRY_CHART_GAP
from services.api import ApiError, get_history
from utils.rainfall import rainfall_buckets

PRESETS = {
    "15 phút gần nhất": timedelta(minutes=15),
    "1 giờ gần nhất": timedelta(hours=1),
    "6 giờ gần nhất": timedelta(hours=6),
    "24 giờ gần nhất": timedelta(hours=24),
    "7 ngày gần nhất": timedelta(days=7),
    "30 ngày gần nhất": timedelta(days=30),
}


def water_trace(readings: list[dict]) -> go.Scatter:
    dates, values = [], []
    previous = None
    for reading in readings:
        timestamp = datetime.fromisoformat(reading["timestamp"])
        if previous is not None and timestamp - previous > TELEMETRY_CHART_GAP:
            dates.append(None)
            values.append(None)
        dates.append(timestamp.astimezone(LOCAL_TIME).replace(tzinfo=None))
        values.append(reading["water_level"])
        previous = timestamp
    return go.Scatter(x=dates, y=values, name="Mực nước", mode="lines+markers", connectgaps=False)


def plot_readings(readings: list[dict], start: datetime, end: datetime) -> None:
    has_water = any(row["water_level"] is not None for row in readings)
    step, totals = rainfall_buckets(readings, start, end)
    recorded = [total for total in totals if total is not None]
    if not has_water:
        st.info("Chưa có số đo mực nước trong khoảng thời gian này.")
    if not recorded:
        st.info("Chưa đủ cặp số đo mưa liên tiếp để tính lượng mưa.")
    if not has_water and not recorded:
        return

    chart = make_subplots(rows=2 if has_water and recorded else 1, cols=1, shared_xaxes=True)
    if has_water:
        chart.add_trace(water_trace(readings), row=1, col=1)
        chart.update_yaxes(title_text="Mực nước (cm)", row=1, col=1)
    if recorded:
        plot_start, plot_end = start.replace(tzinfo=None), end.replace(tzinfo=None)
        midpoints = [
            left + (min(left + step, plot_end) - left) / 2
            for left in (plot_start + i * step for i in range(len(totals)))
        ]
        row = 2 if has_water else 1
        chart.add_trace(go.Bar(x=midpoints, y=totals, name="Lượng mưa"), row=row, col=1)
        zeroes = [time for time, total in zip(midpoints, totals) if total == 0]
        if zeroes:
            chart.add_trace(go.Scatter(
                x=zeroes, y=[0] * len(zeroes), mode="markers", name="0 mm", cliponaxis=False,
            ), row=row, col=1)
        chart.update_yaxes(title_text=f"Mưa / {step // timedelta(minutes=1)} phút (mm)", rangemode="tozero", row=row, col=1)
        st.markdown(f"**Tổng mưa ghi nhận trong khoảng đang xem: {sum(recorded):.2f} mm**")
        st.caption("Khoảng trống thiếu cặp số đo hợp lệ. Tổng ghi nhận có thể thấp hơn lượng mưa thực tế.")

    chart.update_xaxes(range=[start.replace(tzinfo=None), end.replace(tzinfo=None)], tickformat="%H:%M:%S\n%d/%m")
    chart.update_layout(showlegend=False, height=480 if has_water and recorded else 280)
    st.plotly_chart(chart, key="history_chart", width="stretch")


@st.fragment
def render_history(device_id: str | None) -> None:
    with st.container(border=True, key="history_panel"):
        st.subheader("Dữ liệu lịch sử", anchor="history")
        st.caption("Giờ Việt Nam (UTC+7)")
        if device_id is None:
            st.session_state.pop("history_snapshot", None)
            st.info("Chưa có trạm để xem lịch sử.")
            return

        filters, actions = st.columns([2, 1], vertical_alignment="bottom")
        choice = filters.selectbox("Khoảng thời gian", list(PRESETS), index=1, key="history_range")
        refresh = actions.button("Làm mới lịch sử", key="refresh_history", width="stretch")
        request = (device_id, choice)
        snapshot = st.session_state.get("history_snapshot")
        if refresh or snapshot is None or snapshot["request"] != request:
            end = datetime.now(LOCAL_TIME)
            start = end - PRESETS[choice]
            try:
                readings = get_history(device_id, start, end)
            except ApiError as error:
                snapshot = {"request": request, "error": error.user_message}
            else:
                snapshot = {"request": request, "bounds": (start, end), "data": readings, "error": None}
            st.session_state.history_snapshot = snapshot

        if snapshot["error"]:
            st.warning(f"Lịch sử chưa tải được. {snapshot['error']}")
        else:
            start, end = snapshot["bounds"]
            st.caption(f"{start:%d/%m/%Y %H:%M:%S} – {end:%d/%m/%Y %H:%M:%S}")
            if snapshot["data"]:
                plot_readings(snapshot["data"], start, end)
            else:
                st.info("Trạm chưa có số đo trong khoảng thời gian đã chọn.")
