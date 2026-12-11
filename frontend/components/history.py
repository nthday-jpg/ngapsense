from dataclasses import dataclass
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


@dataclass(frozen=True)
class RainBucket:
    start: datetime
    end: datetime
    covered: timedelta
    recorded_mm: float | None

    @property
    def coverage(self) -> float:
        return self.covered / (self.end - self.start)

    @property
    def status(self) -> str:
        if not self.covered:
            return "Thiếu dữ liệu"
        return "Đầy đủ" if self.covered == self.end - self.start else "Một phần"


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
    frame = frame.sort_values("timestamp", kind="stable")
    gaps = frame["timestamp"].diff().gt(TELEMETRY_CHART_GAP)
    dates, values = [], []
    for date, value, gap_before in zip(frame["timestamp"], frame[field], gaps, strict=True):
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
) -> tuple[int, list[RainBucket]]:
    start, end = (bound.replace(tzinfo=None) for bound in bounds)
    duration = end - start
    minutes = 1 if duration <= timedelta(hours=1) else 5 if duration <= timedelta(hours=6) else 15
    step = timedelta(minutes=minutes)

    # Only compare adjacent valid readings within the same uninterrupted run.
    # The first counter value includes rain from before the selected window.
    increments = pd.to_numeric(frame["rain_mm"]).diff()
    dates = frame["timestamp"]
    previous = dates.shift()
    elapsed = dates - previous
    uptime = pd.to_numeric(frame["uptime_ms"])
    rebooted = uptime.lt(uptime.shift())
    valid = (
        increments.ge(0) & elapsed.gt(timedelta(0)) & elapsed.le(TELEMETRY_CHART_GAP)
        & ~rebooted & previous.ge(start) & dates.le(end)
    )
    totals: dict[int, float] = {}
    covered: dict[int, timedelta] = {}
    covered_until = start
    pairs = sorted(zip(previous[valid], dates[valid], increments[valid], strict=True))
    for left, right, increment in pairs:
        # Buckets are right-closed: the reading at the boundary measures the preceding interval.
        last_bucket, remainder = divmod(right - start, step)
        if not remainder:
            last_bucket -= 1
        totals[last_bucket] = totals.get(last_bucket, 0.0) + increment
        # Merge overlap for coverage, then credit each bucket with its actual intersection.
        left = max(left, covered_until)
        while left < right:
            bucket = (left - start) // step
            edge = min(right, start + (bucket + 1) * step)
            covered[bucket] = covered.get(bucket, timedelta(0)) + (edge - left)
            left = edge
        covered_until = max(covered_until, right)

    intervals = []
    left = start
    while left < end:
        bucket = len(intervals)
        right = min(left + step, end)
        observed = covered.get(bucket, timedelta(0))
        intervals.append(RainBucket(left, right, observed, totals.get(bucket, 0.0) if observed else None))
        left = right
    return minutes, intervals


def rain_trace(intervals: list[RainBucket]) -> tuple[go.Bar, go.Scatter]:
    midpoints = [bucket.start + (bucket.end - bucket.start) / 2 for bucket in intervals]
    labels = []
    for bucket in intervals:
        if bucket.recorded_mm is None:
            amount = "Lượng mưa ghi nhận: Không có dữ liệu"
        elif bucket.recorded_mm == 0 and bucket.coverage < 1:
            amount = "0.00 mm ghi nhận trong phần thời gian được quan sát (theo mốc số đo cuối)"
        else:
            amount = f"Lượng mưa ghi nhận: {bucket.recorded_mm:.2f} mm"
        labels.append(
            f"{bucket.start:%d/%m %H:%M:%S} – {bucket.end:%d/%m %H:%M:%S} (UTC+7)"
            f"<br>{amount}<br>Độ bao phủ: {bucket.coverage:.2%} · {bucket.status}"
        )
    bars = go.Bar(
        x=midpoints,
        y=[bucket.recorded_mm for bucket in intervals],
        width=[(bucket.end - bucket.start) / timedelta(milliseconds=1) * 0.9 for bucket in intervals],
        customdata=labels,
        name="Lượng mưa (mm)",
        marker_color="#2676a5",
        marker_pattern_shape=["/" if 0 < bucket.coverage < 1 else "" for bucket in intervals],
        hovertemplate="%{customdata}<extra></extra>",
    )
    baseline = [(i, bucket) for i, bucket in enumerate(intervals) if not bucket.recorded_mm]
    markers = go.Scatter(
        x=[midpoints[i] for i, _ in baseline], y=[0] * len(baseline),
        customdata=[labels[i] for i, _ in baseline],
        mode="markers", name="Mưa tại đường cơ sở", cliponaxis=False,
        marker={
            "symbol": [
                "x" if bucket.recorded_mm is None else "circle" if bucket.coverage == 1 else "circle-open"
                for _, bucket in baseline
            ],
            "color": ["#78828c" if bucket.recorded_mm is None else "#2676a5" for _, bucket in baseline],
            "size": 8,
        },
        hovertemplate="%{customdata}<extra></extra>",
    )
    return bars, markers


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
            if end > start:
                st.caption("Độ bao phủ mưa toàn khoảng: 0.00% · Thiếu dữ liệu")
            return

        frame = readings_frame(data["items"], zone)
        has_water = bool(frame["water_level"].notna().any())
        minutes, intervals = rain_intervals(frame, bounds)
        covered = sum((bucket.covered for bucket in intervals), timedelta(0))
        if not has_water:
            st.info("Chưa có số đo mực nước trong khoảng thời gian này.")
        if not frame["rain_mm"].notna().any():
            st.info("Chưa có số đo mưa trong khoảng thời gian này.")
        elif not covered:
            st.info("Chưa đủ số đo liên tiếp để tính lượng mưa trong khoảng thời gian này.")

        panels = []
        if has_water:
            water = reading_trace(frame, "water_level", "cm", label="Mực nước", color="#303842")
            panels.append(("Mực nước", "cm", (water,)))
        if covered:
            panels.append((f"Lượng mưa theo khoảng {minutes} phút", "mm", rain_trace(intervals)))
            total = sum(bucket.recorded_mm for bucket in intervals if bucket.recorded_mm is not None)
            st.markdown(f"**Tổng mưa ghi nhận trong khoảng đang xem: {total:.2f} mm**")
            st.caption(
                "Mỗi mức tăng được gán theo giờ ghi nhận số đo cuối. "
                "Số đo đúng ranh giới được gán vào khoảng trước. "
                "Quy ước này không xác định thời điểm mưa thực tế. "
                "Cột gạch chéo hoặc vòng tròn rỗng: quan sát một phần. "
                "Chấm tròn đặc: ghi nhận 0 mm với độ bao phủ đầy đủ. Dấu ×: thiếu dữ liệu."
            )
        if end > start:
            coverage = f"Độ bao phủ mưa toàn khoảng: {covered / (end - start):.2%}."
            if not covered:
                coverage += " Thiếu dữ liệu để tính tổng."
            elif covered < end - start:
                coverage += " Tổng ghi nhận chỉ phản ánh các khoảng đã quan sát."
            st.caption(coverage)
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
