from datetime import datetime

import pandas as pd
import streamlit as st

from utils.formatting import local_time, telemetry_time

SENSOR_HEALTH = {
    "HEALTHY": ":green[Chưa phát hiện lỗi]",
    "DEGRADED": ":orange[Hoạt động không ổn định]",
    "ERROR": ":red[Lỗi cảm biến]",
    None: "Chưa có thông tin",
}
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


def select_table_station(visible_ids: list[str]) -> None:
    rows = st.session_state.stations_grid.selection.rows
    if rows and 0 <= rows[0] < len(visible_ids):
        st.session_state.selected_station = visible_ids[rows[0]]


def render_station_table(
    stations: dict | None, selected: str | None, now: datetime, loaded_at: str | None, stale: bool,
) -> None:
    st.subheader("Giám sát trạm quan trắc", anchor="stations")
    st.caption("Bản ghi telemetry gần nhất của mỗi trạm · Giờ Việt Nam (UTC+7). Dấu — biểu thị số đo không khả dụng.")
    if loaded_at is not None:
        st.caption(f"Lần tải dashboard gần nhất (UTC+7) · {local_time(loaded_at)}")
    if stations is None:
        return
    if not stations:
        st.info("Chưa có trạm quan trắc." if not stale else "Lần tải cuối chưa có trạm quan trắc.")
        return

    search, filter_col = st.columns([2, 1])
    query = search.text_input("Tìm theo mã trạm", placeholder="Nhập device_id", key="station_search")
    connection = filter_col.selectbox("Trạng thái kết nối", ["Tất cả", "Online", "Offline"], key="station_filter")
    visible_ids = [
        device_id for device_id, station in stations.items()
        if query.strip().casefold() in device_id.casefold()
        and (connection == "Tất cả" or station["online"] == (connection == "Online"))
    ]
    st.caption(f"Hiển thị {len(visible_ids)} / {len(stations)} trạm.")
    if not visible_ids:
        st.info("Không tìm thấy trạm phù hợp.")
        return

    table = pd.DataFrame([station_row(stations[device_id], now, stale) for device_id in visible_ids])
    table = table.astype(dict.fromkeys(MEASUREMENTS.values(), "Float64"))
    st.caption("Đánh dấu ô bên cạnh mã trạm để xem chi tiết và lịch sử.")
    selected_rows = [visible_ids.index(selected)] if selected in visible_ids else []
    # Row indices only refer to this exact filtered list.
    current = st.session_state.get("stations_grid", {})
    if current.get("selection", {}).get("rows", []) != selected_rows:
        st.session_state.stations_grid = {"selection": {"rows": selected_rows}}
    st.dataframe(
        table, hide_index=True, width="stretch", key="stations_grid",
        on_select=lambda: select_table_station(visible_ids), selection_mode="single-row",
        placeholder="—", column_config={
            name: st.column_config.NumberColumn(format="%.2f") for name in MEASUREMENTS.values()
        },
    )


def render_station_details(station: dict, stale: bool) -> None:
    with st.expander(f"Chi tiết trạm · {station['device_id']}"):
        connection, heartbeat, wifi = st.columns(3)
        if stale:
            connection.write(f"Trạng thái lần cuối · {'Online' if station['online'] else 'Offline'}")
        else:
            connection.write(":green[● Trạm đang kết nối]" if station["online"] else ":orange[● Trạm offline]")
        heartbeat.write("**Heartbeat gần nhất (UTC+7)**")
        heartbeat.caption(local_time(station["last_heartbeat_at"]))
        rssi = station["rssi"]
        wifi.write("**Tín hiệu Wi-Fi (RSSI)**")
        wifi.caption("—" if rssi is None else f"{rssi} dBm")
        st.markdown("**Tình trạng cảm biến**")
        if station["timestamp"] is not None:
            st.caption(f"Backend nhận status trực tiếp gần nhất (UTC+7) · {local_time(station['timestamp'])}")
        st.caption("Chẩn đoán được lưu gần nhất cho từng cảm biến.")
        water, rain = st.columns(2)
        sensors = station["sensors"]
        water.write(f"Mực nước · {SENSOR_HEALTH[sensors['water_level']]}")
        rain.write(f"Lượng mưa · {SENSOR_HEALTH[sensors['rain']]}")
