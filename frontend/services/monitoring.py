from datetime import UTC, datetime
from time import monotonic

from constants import LIVE_POLL_INTERVAL, STATIONS_POLL_SECONDS
from services.api import ApiError, get_alerts, get_latest, get_mqtt_health, get_stations, get_status

UNREACHABLE = {"connection", "timeout", "url"}
ALERT_LIMIT_PER_STATION = 100


def fetch(get_data, *args):
    try:
        return get_data(*args), None
    except ApiError as error:
        return None, error


def update_station_list(state, refresh: bool) -> ApiError | None:
    if not refresh and monotonic() < state.get("stations_next_poll", 0):
        return None
    stations, error = fetch(get_stations)
    previous_error = state.get("stations_error")
    state.stations_next_poll = monotonic() + STATIONS_POLL_SECONDS
    state.stations_error = error
    if stations is not None:
        state.stations_by_id = {station["device_id"]: station for station in stations}
        state.stations_loaded_at = datetime.now(UTC).isoformat()
        # The live batch must match the current station list.
        if previous_error or state.get("live_station_ids") != tuple(state.stations_by_id):
            state.live_next_poll = 0
    state.mqtt_health = None if error and error.code in UNREACHABLE else fetch(get_mqtt_health)[0]
    return error


def update_live(state, selected: str | None, refresh: bool, list_error: ApiError | None) -> None:
    poll_all = refresh or list_error is not None or monotonic() >= state.get("live_next_poll", 0)
    station_ids = tuple(state.get("stations_by_id", {}))
    if not poll_all and selected == state.get("status_device"):
        return

    stations_error = state.get("stations_error")
    blocked = (
        stations_error if stations_error and (stations_error.code in UNREACHABLE or stations_error.code == 503) else None
    )
    if not poll_all:
        blocked = state.get("live_blocked")
    status, status_error = (None, blocked)
    if selected is not None and blocked is None:
        status, status_error = fetch(get_status, selected)
        if status is not None:
            state.stations_by_id[selected] = {
                field: status[field] for field in ("device_id", "online", "last_heartbeat_at")
            }
    if status_error and status_error.code in UNREACHABLE:
        blocked = status_error
    state.status_device = selected
    state.station_status = status
    state.status_error = status_error

    if poll_all:
        latest, alerts, latest_errors, alert_errors = {}, {}, {}, {}
        # Read the selected station first so its KPIs survive a later batch failure.
        ordered_ids = ([selected] if selected is not None else []) + [
            device_id for device_id in station_ids if device_id != selected
        ]
        for getter, values, errors in (
            (get_latest, latest, latest_errors), (get_alerts, alerts, alert_errors),
        ):
            for device_id in ordered_ids:
                data, error = (None, blocked) if blocked else fetch(getter, device_id)
                if error:
                    errors[device_id] = error
                    if error.code in UNREACHABLE:
                        blocked = error
                else:
                    values[device_id] = data
        state.latest_by_id = {device_id: data["reading"] for device_id, data in latest.items()}
        state.alerts_by_id = alerts
        state.latest_errors = latest_errors
        state.alert_errors = alert_errors
        state.live_station_ids = station_ids
        state.live_next_poll = monotonic() + LIVE_POLL_INTERVAL.total_seconds()

    state.live_blocked = blocked
