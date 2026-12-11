from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from constants import TELEMETRY_CHART_GAP
from services.api import ApiError, get_history
from utils.rainfall import rainfall_buckets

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


def water_trace(readings: list[dict], zone: ZoneInfo) -> go.Scatter:
    samples = [(datetime.fromisoformat(row["timestamp"]), row["water_level"]) for row in readings]
    samples.sort(key=lambda sample: sample[0])
    dates, values = [], []
    previous = None
    for date, value in samples:
        if previous is not None and date - previous > TELEMETRY_CHART_GAP:
            dates.append(None)
            values.append(None)
        # Plotly shows Vietnam wall-clock dates regardless of the browser timezone.
        dates.append(date.astimezone(zone).replace(tzinfo=None))
        values.append(value)
        previous = date

    return go.Scatter(
        x=dates,
        y=values,
        mode="lines+markers",
        name="Mực nước (cm)",
        line={"color": "#303842"},
        marker={"size": 5},
        connectgaps=False,
        cliponaxis=False,
        hovertemplate="%{x|%d/%m/%Y %H:%M:%S} (UTC+7)<br>Mực nước %{y} cm<extra></extra>",
    )


def rain_traces(
    bounds: tuple[datetime, datetime], step: timedelta, totals: list[float | None],
) -> tuple[go.Bar, go.Scatter]:
    start, end = (bound.replace(tzinfo=None) for bound in bounds)
    edges = [(start + i * step, min(start + (i + 1) * step, end)) for i in range(len(totals))]
    midpoints = [left + (right - left) / 2 for left, right in edges]
    labels = [f"{left:%d/%m %H:%M:%S} – {right:%d/%m %H:%M:%S} (UTC+7)" for left, right in edges]
    bars = go.Bar(
        x=midpoints, y=totals, customdata=labels,
        width=[(right - left) / timedelta(milliseconds=1) * 0.9 for left, right in edges],
        name="Lượng mưa (mm)", marker_color="#2676a5",
        hovertemplate="%{customdata}<br>Ghi nhận %{y:.2f} mm<extra></extra>",
    )
    zero_indices = [i for i, total in enumerate(totals) if total == 0]
    zeros = go.Scatter(
        x=[midpoints[i] for i in zero_indices], y=[0] * len(zero_indices),
        customdata=[labels[i] for i in zero_indices],
        mode="markers", name="0 mm ghi nhận", cliponaxis=False,
        marker={"color": "#2676a5", "size": 8},
        hovertemplate="%{customdata}<br>0 mm ghi nhận từ các cặp số đo hợp lệ<extra></extra>",
    )
    return bars, zeros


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
def render_history(station_ids: list[str], selected: str | None, zone: ZoneInfo) -> None:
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
        if device_id != selected:
            st.rerun()
        choice = filters.selectbox("Khoảng thời gian", [*PRESETS, CUSTOM], index=1, key="history_range")
        refresh = actions.button("Làm mới lịch sử", key="refresh_history", width="stretch")

        custom = custom_bounds(zone) if choice == CUSTOM else None
        request = (device_id, choice, custom)
        snapshot = st.session_state.get("history_snapshot")
        if refresh or snapshot is None or snapshot["request"] != request:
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
        readings = data["items"]
        if not readings:
            st.info("Trạm chưa có số đo trong khoảng thời gian đã chọn.")
            return

        has_water = any(row["water_level"] is not None for row in readings)
        step, totals = rainfall_buckets(readings, start, end)
        recorded = [total for total in totals if total is not None]
        if not has_water:
            st.info("Chưa có số đo mực nước trong khoảng thời gian này.")
        if not any(row["rain_mm"] is not None for row in readings):
            st.info("Chưa có số đo mưa trong khoảng thời gian này.")
        elif not recorded:
            st.info("Chưa đủ số đo liên tiếp để tính lượng mưa trong khoảng thời gian này.")

        panels = []
        if has_water:
            panels.append(("Mực nước", "cm", (water_trace(readings, zone),)))
        if recorded:
            minutes = step // timedelta(minutes=1)
            panels.append((f"Lượng mưa theo khoảng {minutes} phút", "mm", rain_traces(bounds, step, totals)))
            st.markdown(f"**Tổng mưa ghi nhận trong khoảng đang xem: {sum(recorded):.2f} mm**")
            st.caption(
                "Mức tăng thuộc khoảng chứa thời điểm của số đo cuối. Số đo đúng ranh giới thuộc khoảng trước. "
                "Khoảng trống thiếu cặp số đo hợp lệ. Chấm ở 0 chỉ ghi nhận mức tăng bằng 0 của các cặp hợp lệ. "
                "Tổng cộng dồn từ các cặp này có thể thiếu lượng mưa thực tế."
            )
        if not panels:
            return

        figure = make_subplots(
            rows=len(panels), cols=1, shared_xaxes=True,
            subplot_titles=[title for title, _, _ in panels], vertical_spacing=0.14,
        )
        for row, (_, unit, traces) in enumerate(panels, start=1):
            for trace in traces:
                figure.add_trace(trace, row=row, col=1)
            figure.update_yaxes(title_text=unit, row=row, col=1)
            if unit == "mm":
                # Bar heights stay proportional to rainfall even as the upper limit adapts.
                figure.update_yaxes(autorangeoptions={"minallowed": 0}, row=row, col=1)
        render_chart(figure, bounds, height=500 if len(panels) == 2 else 275)
