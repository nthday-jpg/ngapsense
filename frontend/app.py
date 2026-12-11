from datetime import UTC, datetime
from html import escape

import pandas as pd
import streamlit as st

from components.history import render_history
from components.notifications import render_water_alert
from constants import LIVE_POLL_INTERVAL, LOCAL_TIME, TELEMETRY_FRESHNESS
from services.monitoring import ALERT_LIMIT_PER_STATION, effective_station_summaries, update_live, update_station_list

SENSOR_HEALTH = {
    "HEALTHY": ":green[Chưa phát hiện lỗi]",
    "DEGRADED": ":orange[Hoạt động không ổn định]",
    "ERROR": ":red[Lỗi cảm biến]",
    None: "Chưa có thông tin",
}
ALERT_LEVELS = {"watch": "🟡 Theo dõi", "warning": "🟠 Cảnh báo", "danger": "🔴 Nguy hiểm"}
CONNECTIVITY_SOURCES = {
    "status": "Xác nhận qua API trạng thái",
    "status_cache": "Cache từ API trạng thái",
    "list": "Theo danh sách trạm tải gần nhất",
    "list_cache": "Cache từ danh sách trạm",
}
SECTIONS = {
    "overview": "Tổng quan",
    "stations": "Trạm quan trắc",
    "history": "Dữ liệu lịch sử",
    "alerts": "Cảnh báo",
    "notifications": "Thông báo",
    "forecast": "Dự báo",
    "control": "Điều khiển",
    "accounts": "Tài khoản",
    "query": "Truy vấn thông tin",
}


def local_time(timestamp: str | None) -> str:
    if timestamp is None:
        return "—"
    return datetime.fromisoformat(timestamp).astimezone(LOCAL_TIME).strftime("%d/%m/%Y %H:%M:%S")


def telemetry_time(reading, now, reading_error=None):
    if reading is None:
        return "Chưa tải được số đo" if reading_error else "Chưa có số đo"
    timestamp = reading["timestamp"]
    age = now - datetime.fromisoformat(timestamp)
    freshness = "Dữ liệu đã cũ" if age > TELEMETRY_FRESHNESS else "Dữ liệu mới"
    return f"{local_time(timestamp)} · {freshness}" + (" · Cache" if reading_error else "")


def station_row(station, reading, now, reading_error=None, *, source="list", loaded_at=None):
    values = reading or {}
    connection = "🟢 Online" if station["online"] else "🟠 Offline"
    return {
        "Mã trạm": station["device_id"],
        "Kết nối": f"Lần cuối: {'Online' if station['online'] else 'Offline'}" if source.endswith("_cache") else connection,
        "Nguồn kết nối (UTC+7)": f"{CONNECTIVITY_SOURCES[source]} · {local_time(loaded_at)}",
        "Mực nước (cm)": values.get("water_level"),
        "Mưa tích lũy (mm)": values.get("rain_mm"),
        "Cường độ mưa (mm/h)": values.get("rain_rate"),
        "Cập nhật telemetry": telemetry_time(reading, now, reading_error),
    }


def render_overview(stations, selected, reading, now, alerts_by_id, list_error, reading_error, connectivity):
    st.header("Tổng quan hệ thống", anchor="overview", width="stretch")
    cards = []
    updated = telemetry_time(reading, now, reading_error)
    for field, unit, label in (
        ("water_level", "cm", "Mực nước gần nhất"),
        ("rain_mm", "mm", "Mưa tích lũy từ khi khởi động"),
    ):
        value = reading[field] if reading is not None else None
        details = f"{selected or 'Chưa chọn trạm'} · {updated}"
        if reading is not None and value is None:
            details += " · Số đo không khả dụng"
        cards.append((label, "—" if value is None else f"{value:.2f} {unit}", details))

    total = len(stations) if stations is not None else None
    online = sum(station["online"] for station in stations.values()) if stations is not None else None
    count = sum(map(len, alerts_by_id.values()))
    covered = len(alerts_by_id)
    sources = {source for _, _, source in (connectivity or {}).values()}
    if stations is None:
        basis = "Chưa có danh sách trạm"
    elif any(source.endswith("_cache") for source in sources):
        basis = "Có trạng thái từ cache"
    elif "status" in sources:
        basis = "Theo trạng thái mới nhất của từng trạm"
    else:
        basis = "Theo danh sách trạm"
    cards.extend((
        ("Tổng số trạm", "—" if total is None else str(total), basis),
        ("Trạm online", "—" if total is None else f"{online} / {total}", basis),
        (
            "Cảnh báo đã tải", str(count) if covered or (total == 0 and not list_error) else "—",
            f"{covered}/{total if total is not None else '—'} trạm · Tối đa {ALERT_LIMIT_PER_STATION}/trạm",
        ),
    ))
    # The grid keeps all labels visible and wraps cards across columns on narrow screens.
    html = "".join(
        f'<div class="dashboard-kpi"><dt>{escape(label)}</dt>'
        f'<dd><strong>{escape(value)}</strong><small>{escape(note)}</small></dd></div>'
        for label, value, note in cards
    )
    st.html(f'<dl class="dashboard-kpis">{html}</dl>')


def select_table_station(visible_ids):
    rows = st.session_state.stations_grid.selection.rows
    if rows and 0 <= rows[0] < len(visible_ids):
        st.session_state.selected_station = visible_ids[rows[0]]


def render_station_table(stations, rows, selected, list_error, latest_errors, loaded_at):
    st.subheader("Giám sát trạm quan trắc", anchor="stations")
    st.caption("Bản ghi telemetry gần nhất của mỗi trạm · Giờ Việt Nam (UTC+7). Dấu — biểu thị số đo không khả dụng.")
    if list_error:
        st.warning(f"Danh sách trạm chưa cập nhật được. {list_error.user_message}")
    if loaded_at:
        st.caption(f"Lần tải thông tin kết nối toàn bộ trạm gần nhất (UTC+7) · {local_time(loaded_at)}")
    if not stations:
        if stations is not None and list_error is None:
            st.info("Chưa có trạm quan trắc.")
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
    if visible_ids:
        table = pd.DataFrame([rows[device_id] for device_id in visible_ids])
        numeric_columns = ("Mực nước (cm)", "Mưa tích lũy (mm)", "Cường độ mưa (mm/h)")
        table = table.astype(dict.fromkeys(numeric_columns, "Float64"))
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
                name: st.column_config.NumberColumn(format="%.2f") for name in numeric_columns
            },
        )
    else:
        st.info("Không tìm thấy trạm phù hợp.")
    if latest_errors:
        error = next(iter(latest_errors.values()))
        st.caption(f"Số đo chưa tải được ở {len(latest_errors)}/{len(stations)} trạm. {error.user_message}")


def render_station_details(selected, effective, status, error):
    if selected is None:
        return
    with st.expander(f"Chi tiết trạm · {selected}"):
        if error:
            st.warning(f"Trạng thái chi tiết chưa khả dụng. {error.user_message}")
        connection, heartbeat, wifi = st.columns(3)
        station, loaded_at, source = effective if effective else (None, None, None)
        if station is None:
            connection.write("Chưa có thông tin kết nối")
        else:
            if source == "status":
                connection.write(":green[● Trạm đang kết nối]" if station["online"] else ":orange[● Trạm offline]")
            else:
                label = "Trạng thái lần cuối" if source.endswith("_cache") else "Theo danh sách trạm"
                connection.write(f"{label} · {'Online' if station['online'] else 'Offline'}")
            connection.caption(f"{CONNECTIVITY_SOURCES[source]} (UTC+7) · {local_time(loaded_at)}")
        heartbeat.write("**Heartbeat gần nhất (UTC+7)**")
        heartbeat.caption(local_time(station["last_heartbeat_at"] if station is not None else None))
        rssi = status["rssi"] if status is not None else None
        wifi.write("**Tín hiệu Wi-Fi (RSSI)**")
        wifi.caption("—" if rssi is None else f"{rssi} dBm")
        st.markdown("**Tình trạng cảm biến**")
        if status is None:
            st.caption("Không khả dụng khi chưa tải được trạng thái chi tiết.")
            water_health = rain_health = "Không khả dụng"
        else:
            if status.get("timestamp") is not None:
                st.caption(f"Backend nhận status trực tiếp gần nhất (UTC+7) · {local_time(status['timestamp'])}")
            st.caption("Chẩn đoán được lưu gần nhất cho từng cảm biến.")
            sensors = status["sensors"]
            water_health = SENSOR_HEALTH.get(sensors["water_level"], "Không xác định")
            rain_health = SENSOR_HEALTH.get(sensors["rain"], "Không xác định")
        water, rain = st.columns(2)
        water.write(f"Mực nước · {water_health}")
        rain.write(f"Lượng mưa · {rain_health}")


def render_alerts(stations, alerts_by_id, errors, list_error):
    total = len(stations) if stations is not None else None
    if total:
        st.caption(f"Đã tải {len(alerts_by_id)}/{total} trạm · Tối đa {ALERT_LIMIT_PER_STATION} sự kiện gần nhất mỗi trạm.")
    if errors or list_error:
        error = next(iter(errors.values()), list_error)
        st.warning(f"Cảnh báo chưa tải được đầy đủ. {error.user_message}")
        if errors.keys() & alerts_by_id.keys():
            st.caption("Các trạm chưa cập nhật được vẫn hiển thị cảnh báo từ lần tải gần nhất.")
    alerts = [alert for events in alerts_by_id.values() for alert in events]
    if alerts:
        alerts.sort(key=lambda alert: datetime.fromisoformat(alert["timestamp"]), reverse=True)
        st.dataframe([
            {
                "Mã trạm": alert["device_id"],
                "Mức cảnh báo": ALERT_LEVELS.get(alert["level"], "Không xác định"),
                "Mực nước (cm)": alert["water_level"],
                "Thời điểm (UTC+7)": local_time(alert["timestamp"]),
            }
            for alert in alerts
        ], hide_index=True, width="stretch")
    elif not errors and not list_error:
        st.info("Chưa ghi nhận cảnh báo." if total else "Chưa có trạm quan trắc.")


def render_backend_connection(column, state):
    errors = [*state.get("latest_errors", {}).values(), *state.get("alert_errors", {}).values()]
    errors.extend(error for error in (state.get("stations_error"), state.get("status_error")) if error)
    blocked = state.get("backend_unreachable")
    if blocked:
        column.warning(blocked.user_message)
    elif errors:
        column.warning("Backend phản hồi · Một số dữ liệu chưa tải được.")
    else:
        column.write(":green[● Đã kết nối backend]")

    database = state.get("database_health")
    database_error = state.get("database_health_error")
    checked_at = state.get("database_health_checked_at")
    if database is None:
        db_label = "Chưa kiểm tra được"
    else:
        db_label = {
            "connected": "Đã kết nối PostgreSQL, đủ bảng yêu cầu",
            "unavailable": "Cơ sở dữ liệu PostgreSQL tạm thời chưa khả dụng",
            "schema_incomplete": "Đã kết nối PostgreSQL, thiếu bảng ứng dụng",
        }[database["database"]]
        loaded_at = local_time(state.get("database_health_loaded_at"))
        db_label += (
            f" · Cache từ lần kiểm tra lúc {loaded_at} (UTC+7)" if database_error or blocked
            else f" · Kiểm tra lúc {loaded_at} (UTC+7)"
        )
    if database_error and checked_at:
        db_label += f" · Chưa cập nhật được · Lần thử gần nhất {local_time(checked_at)} (UTC+7)"
    if database and database["database"] != "connected":
        column.warning(f"PostgreSQL · {db_label}")
        if database["database"] == "schema_incomplete":
            column.caption(f"Bảng còn thiếu · {', '.join(database['missing_tables'])}")
            command = database["detail"].removeprefix("Run ")
            column.caption(f"Chạy `{command}`")
    else:
        column.caption(f"PostgreSQL · {db_label}")

    mqtt_health = state.get("mqtt_health")
    if mqtt_health is None:
        mqtt_label = "Chưa kiểm tra được"
    else:
        mqtt_label = "Đã kết nối broker" if mqtt_health["connected"] else "Chưa kết nối broker"
        if mqtt_health["connected"]:
            mqtt_label += (
                " · Broker đã chấp nhận hai subscription" if mqtt_health["subscribed"]
                else " · Subscription đang chờ xác nhận hoặc chưa thành công"
            )
    if mqtt_health is not None:
        timestamp = local_time(state.get("mqtt_health_loaded_at"))
        if state.get("mqtt_health_error") or blocked:
            mqtt_label += f" · Kết quả lần kiểm tra gần nhất (UTC+7) · {timestamp} · Chưa cập nhật được"
        else:
            mqtt_label += f" · Kiểm tra lúc {timestamp} (UTC+7)"
    column.caption(f"MQTT · {mqtt_label}")


@st.fragment(run_every=LIVE_POLL_INTERVAL)
def dashboard(alert_slot):
    state = st.session_state
    with st.container(border=True, key="dashboard_header"):
        title, connection, refresh, account = st.columns([2, 2, 1.5, 1.5], vertical_alignment="center")
        title.subheader("NGAP Sense", anchor=False)
        refresh_now = refresh.button("Làm mới dữ liệu", key="refresh_live", width="stretch")
        account.markdown("**Quản trị viên**")
        account.caption("Chưa tích hợp đăng nhập")

    update_station_list(state, refresh_now)
    stations = state.get("stations_by_id")
    selected = state.get("selected_station")
    if selected not in (stations or {}):
        selected = next(iter(stations or {}), None)
    state.selected_station = selected
    station_ids = tuple(stations or {})
    selection_changed = state.get("history_station", selected) != selected
    options_changed = state.get("history_station_ids", station_ids) != station_ids
    if selected is not None or "history_station" in state:
        state.history_station = selected
    if selection_changed or options_changed:
        state.history_station_ids = station_ids
        st.rerun()

    update_live(state, selected, refresh_now)
    render_backend_connection(connection, state)
    latest = state.get("latest_by_id", {})
    latest_errors = state.get("latest_errors", {})
    alerts = state.get("alerts_by_id", {})
    stations_error = state.get("stations_error")
    summaries = effective_station_summaries(state)
    stations = None if summaries is None else {device_id: summary[0] for device_id, summary in summaries.items()}
    now = datetime.now(UTC)
    rows = {
        device_id: station_row(station, latest.get(device_id), now, latest_errors.get(device_id), source=source, loaded_at=loaded_at)
        for device_id, (station, loaded_at, source) in (summaries or {}).items()
    }
    render_overview(
        stations, selected, latest.get(selected), now, alerts, stations_error, latest_errors.get(selected), summaries,
    )
    with st.container(border=True, key="station_panel"):
        render_station_table(stations, rows, selected, stations_error, latest_errors, state.get("stations_loaded_at"))
        render_station_details(
            selected, (summaries or {}).get(selected), state.station_status, state.status_error,
        )

    with alert_slot.container():
        render_alerts(stations, alerts, state.get("alert_errors", {}), state.get("stations_error"))


def render_sidebar():
    with st.sidebar:
        st.header("NGAP Sense", anchor=False)
        links = "".join(f'<a href="#{anchor}">{escape(label)}</a>' for anchor, label in SECTIONS.items())
        st.html(f'<nav class="dashboard-nav" aria-label="Điều hướng chính">{links}</nav>')


def render_extensions(station_ids, selected):
    with st.container(key="extension_panels"):
        forecast, control, account = st.columns(3)
        index = station_ids.index(selected) if selected in station_ids else None
        with forecast.container(border=True, key="forecast_panel"):
            st.subheader("Dự báo mực nước", anchor="forecast")
            st.selectbox("Trạm dự báo", station_ids, index=index, disabled=True)
            st.selectbox("Khoảng dự báo", ["+1 giờ", "+3 giờ", "+6 giờ"], disabled=True)
            with st.container(border=True):
                st.caption("Chưa tích hợp mô hình. Biểu đồ dự báo sẽ hiển thị tại đây.")
        with control.container(border=True, key="control_panel"):
            st.subheader("Điều khiển thiết bị", anchor="control")
            st.selectbox("Trạm điều khiển", station_ids, index=index, disabled=True)
            led, buzzer = st.columns(2)
            led.toggle("LED", disabled=True)
            buzzer.toggle("Buzzer", disabled=True)
            st.caption("Chưa hỗ trợ gửi lệnh. Kết quả lệnh sẽ hiển thị tại đây.")
        with account.container(border=True, key="account_panel"):
            st.subheader("Tài khoản", anchor="accounts")
            st.write("Khu vực dành cho quản trị viên.")
            st.caption("Chưa triển khai đăng nhập và đăng xuất.")

    with st.container(border=True, key="query_panel"):
        st.subheader("Truy vấn thông tin", anchor="query")
        prompt, action = st.columns([4, 1], vertical_alignment="bottom")
        prompt.text_input("Câu hỏi hoặc yêu cầu tra cứu", disabled=True)
        action.button("Truy vấn", disabled=True, width="stretch")
        st.caption("Chưa tích hợp dịch vụ truy vấn.")


if __name__ == "__main__":
    st.set_page_config(page_title="NGAP Sense", layout="wide")
    st.html("""
        <style>
          .dashboard-nav { display: grid; gap: 0.25rem; }
          .dashboard-nav a { display: block; border-radius: 0.375rem; padding: 0.55rem 0.75rem;
                             color: inherit; text-decoration: none; }
          .dashboard-nav a:hover, .dashboard-nav a:focus-visible { background: #e9ebed; }
          .st-key-dashboard_header, .st-key-station_panel, .st-key-history_panel,
          .st-key-alert_panel, .st-key-notification_panel, .st-key-query_panel,
          .st-key-forecast_panel, .st-key-control_panel, .st-key-account_panel { background: #fff; }
          dl.dashboard-kpis { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr));
                              gap: 0.75rem; margin: 0 !important; padding: 0 !important; }
          .dashboard-kpi { background: #fff; border: 1px solid #d5d7da; border-radius: 0.375rem;
                           padding: 0.875rem; overflow-wrap: anywhere; }
          .dashboard-kpi dt { font-size: 0.8125rem; min-height: 2.5rem; }
          .dashboard-kpi dd { margin: 0.25rem 0 0; }
          .dashboard-kpi strong { display: block; font-size: 1.625rem; font-weight: 650; }
          .dashboard-kpi small { display: block; color: #555e68; font-size: 0.75rem; }
          @media (max-width: 1100px) { dl.dashboard-kpis { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
          @media (max-width: 640px) { dl.dashboard-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
        </style>
    """)
    render_sidebar()
    live_panel = st.container()
    history_panel = st.container()
    with st.container():
        alerts, notifications = st.columns([3, 2])
        with alerts.container(border=True, key="alert_panel"):
            st.subheader("Cảnh báo gần đây", anchor="alerts")
            alert_slot = st.empty()
        with notifications.container(border=True, key="notification_panel"):
            st.subheader("Trung tâm thông báo", anchor="notifications")
            notification_slot = st.empty()

    with live_panel:
        dashboard(alert_slot)
    station_ids = list(st.session_state.get("stations_by_id", {}))
    st.session_state.history_station_ids = tuple(station_ids)
    with history_panel:
        render_history(station_ids, LOCAL_TIME)
    with notification_slot.container():
        render_water_alert(station_ids)
    render_extensions(station_ids, st.session_state.get("selected_station"))
