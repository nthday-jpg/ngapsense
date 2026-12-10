from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from constants import TELEMETRY_CHART_GAP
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


def readings_frame(readings: list[dict], zone: ZoneInfo) -> pd.DataFrame:
    frame = pd.DataFrame.from_records(readings)
    timestamps = [datetime.fromisoformat(reading["timestamp"]) for reading in readings]
    frame["timestamp"] = pd.to_datetime(timestamps, utc=True).tz_convert(zone)
    frame = frame.sort_values("timestamp", kind="stable")
    frame["gap_before"] = frame["timestamp"].diff().gt(TELEMETRY_CHART_GAP)
    # Plotly receives Vietnam wall-clock dates regardless of the browser timezone.
    frame["timestamp"] = frame["timestamp"].dt.tz_localize(None)
    return frame


def reading_trace(
    frame: pd.DataFrame,
    field: str,
    unit: str,
    *,
    label: str,
    color: str,
) -> go.Scatter:
    dates, values = [], []
    for date, value, gap_before in zip(frame["timestamp"], frame[field], frame["gap_before"], strict=True):
        if gap_before:
            # A null separator breaks the line without introducing a timestamp or a reading.
            dates.append(None)
            values.append(None)
        dates.append(date)
        values.append(None if pd.isna(value) else value)

    return go.Scatter(
        x=dates,
        y=values,
        mode="lines+markers",
        name=f"{label} ({unit})",
        line={"color": color},
        marker={"size": 5},
        connectgaps=False,
        cliponaxis=False,
        hovertemplate=f"%{{x|%d/%m/%Y %H:%M:%S}} (UTC+7)<br>{label} %{{y}} {unit}<extra></extra>",
    )


def rain_intervals(
    frame: pd.DataFrame, bounds: tuple[datetime, datetime],
) -> tuple[int, list[tuple[datetime, datetime, float]]]:
    start, end = (bound.replace(tzinfo=None) for bound in bounds)
    duration = end - start
    minutes = 1 if duration <= timedelta(hours=1) else 5 if duration <= timedelta(hours=6) else 15
    step = timedelta(minutes=minutes)

    # Only compare adjacent valid readings within the same uninterrupted run.
    # The first counter value includes rain from before the selected window.
    increments = pd.to_numeric(frame["rain_mm"]).diff()
    elapsed = frame["timestamp"].diff()
    uptime = pd.to_numeric(frame["uptime_ms"])
    rebooted = uptime.lt(uptime.shift())
    valid = increments.ge(0) & elapsed.gt(timedelta(0)) & ~frame["gap_before"] & ~rebooted
    totals = {}
    for date, increment in zip(frame.loc[valid, "timestamp"], increments[valid], strict=True):
        # Buckets are right-closed: the reading at the boundary measures the preceding interval.
        bucket, remainder = divmod(date - start, step)
        if not remainder:
            bucket -= 1
        totals[bucket] = totals.get(bucket, 0.0) + increment

    intervals = []
    for bucket, total in totals.items():
        left = start + bucket * step
        intervals.append((left, min(left + step, end), total))
    return minutes, intervals


def rain_trace(intervals: list[tuple[datetime, datetime, float]]) -> go.Bar:
    return go.Bar(
        x=[left + (right - left) / 2 for left, right, _ in intervals],
        y=[total for _, _, total in intervals],
        width=[(right - left) / timedelta(milliseconds=1) * 0.9 for left, right, _ in intervals],
        customdata=[[f"{left:%d/%m %H:%M:%S}", f"{right:%d/%m %H:%M:%S}"] for left, right, _ in intervals],
        name="Lượng mưa (mm)",
        marker_color="#2676a5",
        hovertemplate="%{customdata[0]} – %{customdata[1]} (UTC+7)<br>Lượng mưa ghi nhận: %{y:.2f} mm<extra></extra>",
    )


def render_chart(figure: go.Figure, bounds: tuple[datetime, datetime], *, height: int) -> None:
    figure.update_layout(
        height=height,
        margin={"l": 0, "r": 0, "t": 36, "b": 0},
        paper_bgcolor="#ffffff",
        plot_bgcolor="#ffffff",
        showlegend=False,
    )
    figure.update_xaxes(
        type="date",
        range=[bound.replace(tzinfo=None) for bound in bounds],
        tickformat="%H:%M:%S\n%d/%m",
    )
    figure.update_yaxes(autorange=True, fixedrange=False)
    st.plotly_chart(figure, key="history_chart", width="stretch")


def select_history_station() -> None:
    st.session_state.selected_station = st.session_state.history_station


@st.fragment
def render_history(station_ids: list[str], zone: ZoneInfo) -> None:
    with st.container(border=True, key="history_panel"):
        st.subheader("Dữ liệu lịch sử", anchor="history")
        st.caption("Giờ Việt Nam (UTC+7) · Tối đa 24 giờ mỗi lần tra cứu")
        if not station_ids:
            st.session_state.pop("history_snapshot", None)
            st.info("Chưa có trạm để xem lịch sử.")
            return

        station, filters, actions = st.columns([2, 2, 1.5], vertical_alignment="bottom")
        device_id = station.selectbox(
            "Trạm quan trắc", station_ids, key="history_station", on_change=select_history_station,
        )
        if device_id != st.session_state.get("status_device"):
            st.rerun()
        choice = filters.selectbox("Khoảng thời gian", [*PRESETS, CUSTOM], index=1, key="history_range")
        refresh = actions.button("Làm mới lịch sử", key="refresh_history", width="stretch")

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
        if not data["items"]:
            st.info("Trạm chưa có số đo trong khoảng thời gian đã chọn.")
            return

        frame = readings_frame(data["items"], zone)
        has_water = bool(frame["water_level"].notna().any())
        minutes, intervals = rain_intervals(frame, bounds)
        if not has_water:
            st.info("Chưa có số đo mực nước trong khoảng thời gian này.")
        if not frame["rain_mm"].notna().any():
            st.info("Chưa có số đo mưa trong khoảng thời gian này.")
        elif not intervals:
            st.info("Chưa đủ số đo liên tiếp để tính lượng mưa trong khoảng thời gian này.")

        panels = []
        if has_water:
            panels.append(("Mực nước", "cm", reading_trace(frame, "water_level", "cm", label="Mực nước", color="#303842")))
        if intervals:
            panels.append((f"Lượng mưa theo khoảng {minutes} phút", "mm", rain_trace(intervals)))
        if not panels:
            return

        if intervals:
            total = sum(value for _, _, value in intervals)
            st.markdown(f"**Tổng mưa ghi nhận trong khoảng đang xem: {total:.2f} mm**")
            st.caption(
                "Chỉ tính chênh lệch giữa các số đo liên tiếp hợp lệ. "
                "Khoảng mất dữ liệu hoặc qua lần khởi động lại không được tính vào tổng."
            )

        figure = make_subplots(
            rows=len(panels), cols=1, shared_xaxes=True,
            subplot_titles=[title for title, _, _ in panels], vertical_spacing=0.14,
        )
        for row, (_, unit, trace) in enumerate(panels, start=1):
            figure.add_trace(trace, row=row, col=1)
            figure.update_yaxes(title_text=unit, row=row, col=1)
            if trace.type == "bar":
                # Bar heights stay proportional to rainfall even as the upper limit adapts.
                figure.update_yaxes(autorangeoptions={"minallowed": 0}, row=row, col=1)
        render_chart(figure, bounds, height=500 if len(panels) == 2 else 275)
