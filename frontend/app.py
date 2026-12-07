from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import streamlit as st

from components.history import render_history
from services.api import ApiError, get_json, station_path

LOCAL_TIME = ZoneInfo("Asia/Ho_Chi_Minh")
# The current MQTT contract sends both readings every 5 s. Allow three intervals.
STALE_AFTER = timedelta(seconds=15)
SENSOR_HEALTH = {
    "HEALTHY": ":green[Hoạt động bình thường]",
    "DEGRADED": ":orange[Hoạt động không ổn định]",
    "ERROR": ":red[Lỗi cảm biến]",
    None: "Chưa có thông tin",
}
ALERT_LEVELS = {"watch": "🟡 Theo dõi", "warning": "🟠 Cảnh báo", "danger": "🔴 Nguy hiểm"}


def fetch(path: str, *required_fields: str) -> tuple[dict | None, str | None]:
    try:
        return get_json(path, *required_fields), None
    except ApiError as error:
        return None, error.user_message


def local_time(timestamp: str | None) -> str:
    if timestamp is None:
        return "Chưa có thông tin"
    return datetime.fromisoformat(timestamp).astimezone(LOCAL_TIME).strftime("%d/%m/%Y %H:%M:%S")


def measurement(value: float | int | None, unit: str) -> str:
    if value is None:
        return "—"
    number = f"{value:.2f}" if isinstance(value, float) else str(value)
    return f"{number} {unit}"


def render_reading(sensor_name: str, reading: dict | None, now: datetime) -> None:
    if reading is None:
        st.caption(f"{sensor_name} · Chưa có số đo")
        return
    timestamp = reading["timestamp"]
    age = now - datetime.fromisoformat(timestamp)
    freshness = "Dữ liệu đã cũ" if age > STALE_AFTER else "Dữ liệu mới"
    st.caption(f"{sensor_name} · {local_time(timestamp)} · {freshness}")


def render_station(device_id: str, summary: dict | None) -> None:
    status, status_error = fetch(station_path(device_id, "status"), "online", "rssi", "last_heartbeat_at", "sensors")
    latest, latest_error = fetch(station_path(device_id, "latest"), "water", "rain")
    station = status if status is not None else summary

    connection, heartbeat = st.columns(2)
    if station is not None:
        connection.write(":green[● Đang kết nối]" if station["online"] else ":orange[● Mất kết nối]")
        heartbeat.caption(f"Heartbeat gần nhất · {local_time(station['last_heartbeat_at'])}")
    else:
        connection.caption("Chưa xác định được kết nối của trạm")
    if status_error:
        st.warning(f"Trạng thái chi tiết chưa tải được. {status_error}")

    st.subheader("Số đo gần nhất")
    water = latest["water"] if latest is not None else None
    rain = latest["rain"] if latest is not None else None
    water_col, rain_col, rate_col, wifi_col = st.columns(4)
    water_col.metric("Mực nước", measurement(water["water_level"] if water else None, "cm"), border=True)
    rain_col.metric("Mưa tích lũy từ khi khởi động", measurement(rain["rain_mm"] if rain else None, "mm"), border=True)
    rate_col.metric("Cường độ mưa", measurement(rain["rain_rate"] if rain else None, "mm/h"), border=True)
    wifi_col.metric("Tín hiệu Wi-Fi", measurement(status["rssi"] if status else None, "dBm"), border=True)

    if latest_error:
        st.warning(f"Số đo chưa tải được. {latest_error}")
    else:
        now = datetime.now(UTC)
        water_time, rain_time = st.columns(2)
        with water_time:
            render_reading("Mực nước", water, now)
        with rain_time:
            render_reading("Lượng mưa", rain, now)

    if status is not None:
        st.markdown("**Tình trạng cảm biến**")
        if not status["online"]:
            st.caption("Trạm mất kết nối. Đây là tình trạng được báo cáo lần cuối.")
        sensors = status["sensors"]
        water_health, rain_health = st.columns(2)
        water_health.write(f"Mực nước · {SENSOR_HEALTH[sensors['water_level']]}")
        rain_health.write(f"Lượng mưa · {SENSOR_HEALTH[sensors['rain']]}")


def render_alerts(device_id: str) -> None:
    st.subheader("Cảnh báo gần đây")
    alerts, error = fetch(station_path(device_id, "alerts"), "items")
    if error:
        st.warning(f"Cảnh báo chưa tải được. {error}")
    elif not alerts["items"]:
        st.info("Trạm chưa có cảnh báo.")
    else:
        rows = [
            {
                "Thời điểm (UTC+7)": local_time(alert["timestamp"]),
                "Mức cảnh báo": ALERT_LEVELS[alert["level"]],
                "Mực nước (cm)": alert["water_level"],
            }
            for alert in alerts["items"]
        ]
        st.dataframe(rows, hide_index=True, width="stretch")


@st.fragment(run_every="5s")
def dashboard() -> None:
    # The button triggers this fragment directly, with the same fetches as an automatic refresh.
    connection, refresh = st.columns([3, 1], vertical_alignment="center")
    refresh.button("Làm mới dữ liệu", width="stretch")
    health, error = fetch("/health", "status")
    if health and health["status"] == "ok":
        connection.write(":green[● Đã kết nối backend]")
    else:
        connection.warning(error or "Backend chưa sẵn sàng.")

    with st.container(border=True):
        st.subheader("Giám sát trạm quan trắc")
        stations, error = fetch("/stations", "items")
        chosen = st.session_state.get("selected_station")
        summary = None
        if error:
            st.warning(f"Danh sách trạm chưa tải được. {error}")
            if chosen is None or health is None:
                return
            st.text(f"Mã trạm · {chosen}")
        else:
            by_id = {station["device_id"]: station for station in stations["items"]}
            if not by_id:
                if chosen is not None:
                    st.session_state.selected_station = None
                    st.rerun()
                st.info("Chưa có trạm quan trắc.")
                return
            if st.session_state.get("station_picker") not in by_id:
                st.session_state.station_picker = chosen if chosen in by_id else next(iter(by_id))
            selected = st.selectbox("Mã trạm (device_id)", list(by_id), key="station_picker", width=360)
            station_changed = "selected_station" in st.session_state and selected != chosen
            st.session_state.selected_station = selected
            # A fragment rerun normally leaves the separate history panel untouched.
            if station_changed:
                st.rerun()
            chosen = selected
            summary = by_id[chosen]
        render_station(chosen, summary)

    with st.container(border=True):
        render_alerts(chosen)


st.set_page_config(page_title="NgậpSense", layout="wide")
st.title("NgậpSense")
st.caption("Giám sát mực nước, lượng mưa và cảnh báo nguy cơ ngập.")
dashboard()
selected_station = st.session_state.setdefault("selected_station", None)
if selected_station is not None:
    render_history(selected_station, LOCAL_TIME, STALE_AFTER)
else:
    st.session_state.pop("history_snapshot", None)
