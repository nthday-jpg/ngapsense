from datetime import UTC, datetime, timedelta
from time import monotonic

import streamlit as st

from components.history import render_history
from constants import LIVE_POLL_INTERVAL, LOCAL_TIME, RAIN_FRESHNESS, STATIONS_POLL_SECONDS, WATER_FRESHNESS
from services.api import ApiError, get_alerts, get_latest, get_stations, get_status

SENSOR_HEALTH = {
    "HEALTHY": ":green[Hoạt động bình thường]",
    "DEGRADED": ":orange[Hoạt động không ổn định]",
    "ERROR": ":red[Lỗi cảm biến]",
    None: "Chưa có thông tin",
}
ALERT_LEVELS = {"watch": "🟡 Theo dõi", "warning": "🟠 Cảnh báo", "danger": "🔴 Nguy hiểm"}


def fetch(get_data, *args, after: ApiError | None = None):
    # A transport failure blocks the rest of this cycle. An HTTP error is endpoint-specific.
    if after is not None and after.code in {"connection", "url"}:
        return None, after
    try:
        return get_data(*args), None
    except ApiError as error:
        return None, error


def local_time(timestamp: str | None) -> str:
    if timestamp is None:
        return "Chưa có thông tin"
    return datetime.fromisoformat(timestamp).astimezone(LOCAL_TIME).strftime("%d/%m/%Y %H:%M:%S")


def measurement(value: float | int | None, unit: str) -> str:
    if value is None:
        return "—"
    number = f"{value:.2f}" if isinstance(value, float) else str(value)
    return f"{number} {unit}"


def render_reading(sensor_name: str, reading: dict | None, now: datetime, freshness_limit: timedelta) -> None:
    if reading is None:
        st.caption(f"{sensor_name} · Chưa có số đo")
        return
    timestamp = reading["timestamp"]
    age = now - datetime.fromisoformat(timestamp)
    freshness = "Dữ liệu đã cũ" if age > freshness_limit else "Dữ liệu mới"
    st.caption(f"{sensor_name} · {local_time(timestamp)} · {freshness}")


def render_station(
    summary: dict | None,
    status: dict | None,
    status_error: ApiError | None,
    latest: dict | None,
    latest_error: ApiError | None,
) -> None:
    station = status if status is not None else summary

    connection, heartbeat = st.columns(2)
    if station is not None:
        connection.write(":green[● Trạm đang kết nối]" if station["online"] else ":orange[● Trạm offline]")
        heartbeat.caption(f"Heartbeat gần nhất · {local_time(station['last_heartbeat_at'])}")
        if status is None:
            connection.caption("Theo danh sách trạm vừa tải")
    else:
        connection.caption("Chưa xác định được kết nối của trạm")
    if status_error:
        st.warning(f"Trạng thái chi tiết chưa khả dụng. {status_error.user_message}")

    st.subheader("Số đo gần nhất")
    water = latest["water"] if latest is not None else None
    rain = latest["rain"] if latest is not None else None
    water_col, rain_col, rate_col, wifi_col = st.columns(4)
    water_col.metric("Mực nước", measurement(water["water_level"] if water else None, "cm"), border=True)
    rain_col.metric("Mưa tích lũy từ khi khởi động", measurement(rain["rain_mm"] if rain else None, "mm"), border=True)
    rate_col.metric("Cường độ mưa", measurement(rain["rain_rate"] if rain else None, "mm/h"), border=True)
    wifi_col.metric("Tín hiệu Wi-Fi", measurement(status["rssi"] if status else None, "dBm"), border=True)

    if latest_error:
        st.warning(f"Số đo chưa khả dụng. {latest_error.user_message}")
    else:
        now = datetime.now(UTC)
        water_time, rain_time = st.columns(2)
        with water_time:
            render_reading("Mực nước", water, now, WATER_FRESHNESS)
        with rain_time:
            render_reading("Lượng mưa", rain, now, RAIN_FRESHNESS)

    st.markdown("**Tình trạng cảm biến**")
    if status is not None and not status["online"]:
        st.caption("Đây là tình trạng cảm biến được báo cáo lần cuối.")
    sensors = status["sensors"] if status is not None else {}
    water_health, rain_health = st.columns(2)
    water_health.write(f"Mực nước · {SENSOR_HEALTH.get(sensors.get('water_level'), 'Không xác định')}")
    rain_health.write(f"Lượng mưa · {SENSOR_HEALTH.get(sensors.get('rain'), 'Không xác định')}")


def render_alerts(alerts: list[dict] | None, error: ApiError | None) -> None:
    st.subheader("Cảnh báo gần đây")
    if error:
        st.warning(f"Cảnh báo chưa tải được. {error.user_message}")
    elif not alerts:
        st.info("Trạm chưa có cảnh báo.")
    else:
        rows = [
            {
                "Thời điểm (UTC+7)": local_time(alert["timestamp"]),
                "Mức cảnh báo": ALERT_LEVELS.get(alert["level"], "Không xác định"),
                "Mực nước (cm)": alert["water_level"],
            }
            for alert in alerts
        ]
        st.dataframe(rows, hide_index=True, width="stretch")


def render_backend_connection(connection, *errors: ApiError | None) -> None:
    for error in errors:
        if error is not None and error.code in {"connection", "url"}:
            connection.warning(error.user_message)
            return
    if errors and all(error is not None and error.code == "timeout" for error in errors):
        connection.warning(errors[0].user_message)
    else:
        connection.write(":green[● Đã kết nối backend]")


@st.fragment(run_every=LIVE_POLL_INTERVAL)
def dashboard() -> None:
    connection, refresh = st.columns([3, 1], vertical_alignment="center")
    refresh_now = refresh.button("Làm mới dữ liệu", width="stretch")
    state = st.session_state
    by_id = state.get("stations_by_id")
    stations_error = state.get("stations_error")
    poll_stations = refresh_now or monotonic() >= state.get("stations_next_poll", 0)
    if poll_stations:
        stations, stations_error = fetch(get_stations)
        state["stations_error"] = stations_error
        state["stations_next_poll"] = monotonic() + STATIONS_POLL_SECONDS
        if stations is not None:
            by_id = {station["device_id"]: station for station in stations}
            state["stations_by_id"] = by_id

    with st.container(border=True):
        st.subheader("Giám sát trạm quan trắc")
        chosen = state.get("selected_station")
        if stations_error:
            st.warning(f"Lần cập nhật danh sách trạm gần nhất thất bại. {stations_error.user_message}")
        if not by_id:
            if chosen is not None:
                state.selected_station = None
                st.rerun()
            if by_id is not None and stations_error is None:
                st.info("Chưa có trạm quan trắc.")
            render_backend_connection(connection, stations_error)
            return

        if state.get("station_picker") not in by_id:
            state.station_picker = chosen if chosen in by_id else next(iter(by_id))
        selected = st.selectbox("Mã trạm (device_id)", list(by_id), key="station_picker", width=360)
        station_changed = "selected_station" in state and selected != chosen
        state.selected_station = selected
        # Refresh the separate history panel only when the selected station changes.
        if station_changed:
            st.rerun()

        station_poll = (stations_error,) if poll_stations else ()
        status, status_error = fetch(get_status, selected, after=stations_error if poll_stations else None)
        latest, latest_error = fetch(get_latest, selected, after=status_error)
        alerts, alerts_error = fetch(get_alerts, selected, after=latest_error)
        render_backend_connection(connection, *station_poll, status_error, latest_error, alerts_error)
        summary = by_id[selected] if stations_error is None else None
        render_station(summary, status, status_error, latest, latest_error)

    with st.container(border=True):
        render_alerts(alerts, alerts_error)


if __name__ == "__main__":
    st.set_page_config(page_title="NgậpSense", layout="wide")
    st.title("NgậpSense")
    st.caption("Giám sát mực nước, lượng mưa và cảnh báo nguy cơ ngập.")
    dashboard()
    selected_station = st.session_state.setdefault("selected_station", None)
    if selected_station is not None:
        render_history(selected_station, LOCAL_TIME)
    else:
        st.session_state.pop("history_snapshot", None)
