from datetime import datetime
from html import escape

import streamlit as st

from constants import RECENT_ALERT_LIMIT
from utils.formatting import telemetry_time


def render_overview(
    stations: dict | None, selected: dict | None, alerts: list[dict] | None, now: datetime, stale: bool,
) -> None:
    st.header("Tổng quan hệ thống", anchor="overview", width="stretch")
    cards = []
    reading = selected["reading"] if selected is not None else None
    details = f"{selected['device_id']} · {telemetry_time(reading, now)}" if selected else "Chưa chọn trạm"
    for field, unit, label in (
        ("water_level", "cm", "Mực nước gần nhất"),
        ("rain_mm", "mm", "Mưa tích lũy từ khi khởi động"),
    ):
        value = reading[field] if reading is not None else None
        note = f"{details} · Số đo không khả dụng" if reading is not None and value is None else details
        cards.append((label, "—" if value is None else f"{value:.2f} {unit}", note))

    total = len(stations) if stations is not None else None
    online = sum(station["online"] for station in stations.values()) if stations is not None else None
    basis = "Theo lần tải cuối" if stale else "Theo trạng thái từ backend"
    if total is None:
        basis = "Chưa tải được danh sách trạm"
    cards.extend((
        ("Tổng số trạm", "—" if total is None else str(total), basis),
        ("Trạm online", "—" if total is None else f"{online} / {total}", basis),
        (
            "Cảnh báo đã tải", "—" if alerts is None else str(len(alerts)),
            f"Tối đa {RECENT_ALERT_LIMIT} sự kiện gần nhất toàn hệ thống",
        ),
    ))
    html = "".join(
        f'<div class="dashboard-kpi"><dt>{escape(label)}</dt>'
        f'<dd><strong>{escape(value)}</strong><small>{escape(note)}</small></dd></div>'
        for label, value, note in cards
    )
    st.html(f'<dl class="dashboard-kpis">{html}</dl>')
