from datetime import datetime

import pandas as pd
import streamlit as st

from utils.formatting import local_time, telemetry_time

MEASUREMENTS = {
    "water_level": "Mực nước (cm)",
    "rain_mm": "Mưa tích lũy (mm)",
    "rain_rate": "Cường độ mưa (mm/h)",
}


def station_row(station: dict, now: datetime, stale: bool) -> dict:
    reading = station["reading"]
    connection = "Online" if station["online"] else "Offline"
    icon = "🟢" if station["online"] else "🟠"
    return {
        "Mã trạm": station["device_id"],
        "Kết nối": f"Lần cuối: {connection}" if stale else f"{icon} {connection}",
        **{label: reading[field] if reading is not None else None for field, label in MEASUREMENTS.items()},
        "Cập nhật telemetry": telemetry_time(reading, now),
    }


def render_station_table(stations: dict | None, now: datetime, stale: bool) -> None:
    st.subheader("Giám sát trạm quan trắc", anchor="stations")
    st.caption("Bản ghi telemetry gần nhất của mỗi trạm · Giờ Việt Nam (UTC+7). Dấu — biểu thị số đo không khả dụng.")
    if stations is None:
        return
    if not stations:
        st.info("Chưa có trạm quan trắc." if not stale else "Lần tải cuối chưa có trạm quan trắc.")
        return

    table = pd.DataFrame([station_row(station, now, stale) for station in stations.values()])
    table = table.astype(dict.fromkeys(MEASUREMENTS.values(), "Float64"))
    st.dataframe(
        table, hide_index=True, width="stretch",
        placeholder="—", column_config={
            name: st.column_config.NumberColumn(format="%.2f") for name in MEASUREMENTS.values()
        },
    )


def render_station_details(station: dict, stale: bool) -> None:
    with st.expander(f"Chi tiết trạm · {station['device_id']}"):
        connection, heartbeat, received, wifi = st.columns(4)
        if stale:
            connection.write(f"Trạng thái lần cuối · {'Online' if station['online'] else 'Offline'}")
        else:
            connection.write(":green[● Trạm đang kết nối]" if station["online"] else ":orange[● Trạm offline]")
        heartbeat.write("**Tín hiệu kết nối gần nhất (UTC+7)**")
        heartbeat.caption(local_time(station["last_heartbeat_at"]))
        reading = station["reading"]
        received.write("**Số đo gần nhất (UTC+7)**")
        received.caption(local_time(reading["timestamp"] if reading is not None else None))
        rssi = reading["rssi"] if reading is not None else None
        wifi.write("**Tín hiệu Wi-Fi (RSSI)**")
        wifi.caption("—" if rssi is None else f"{rssi} dBm")
