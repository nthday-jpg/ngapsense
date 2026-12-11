from datetime import UTC, datetime
from time import monotonic

from constants import LIVE_POLL_INTERVAL, STATIONS_POLL_SECONDS
from services.api import ApiError, get_alerts, get_database_health, get_latest, get_mqtt_health, get_stations, get_status

UNREACHABLE = {"connection", "interrupted", "timeout", "url"}
BASE_URL_UNREACHABLE = {"connection", "url"}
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
    db_health, _ = fetch(get_database_health) if error and error.code == 503 else (None, None)
    state.database_unavailable = db_health == "unavailable"
    if stations is not None:
        state.stations_by_id = {station["device_id"]: station for station in stations}
        state.stations_loaded_at = datetime.now(UTC).isoformat()
        state.status_summaries = {}
        # The live batch must match the current station list.
        if previous_error or state.get("live_station_ids") != tuple(state.stations_by_id):
            state.live_next_poll = 0
    health, health_error = (None, error) if error and error.code in BASE_URL_UNREACHABLE else fetch(get_mqtt_health)
    state.mqtt_health_error = health_error
    if health is not None:
        state.mqtt_health = health
        state.mqtt_health_loaded_at = datetime.now(UTC).isoformat()
    return error


def update_live(state, selected: str | None, refresh: bool, list_error: ApiError | None) -> None:
    poll_all = refresh or list_error is not None or monotonic() >= state.get("live_next_poll", 0)
    station_ids = tuple(state.get("stations_by_id", {}))
    if not poll_all and selected == state.get("status_device"):
        return

    stations_error = state.get("stations_error")
    # Only confirmed service outages short-circuit the batch.
    base_error = stations_error if stations_error and stations_error.code in BASE_URL_UNREACHABLE else None
    blocked = stations_error if state.get("database_unavailable") else base_error
    status, status_error = (None, blocked)
    if selected is not None and blocked is None:
        status, status_error = fetch(get_status, selected)
        if status is not None:
            loaded_at = datetime.now(UTC).isoformat()
            summaries = state.get("status_summaries", {})
            summary = {field: status[field] for field in ("device_id", "online", "last_heartbeat_at")}
            summaries[selected] = (summary, loaded_at)
            state.status_summaries = summaries
            state.status_loaded_at = loaded_at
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
                else:
                    values[device_id] = data
        state.latest_by_id = {device_id: data["reading"] for device_id, data in latest.items()}
        state.alerts_by_id = alerts
        state.latest_errors = latest_errors
        state.alert_errors = alert_errors
        state.live_station_ids = station_ids
        state.live_next_poll = monotonic() + LIVE_POLL_INTERVAL.total_seconds()

    errors = [*state.get("latest_errors", {}).values(), *state.get("alert_errors", {}).values()]
    errors.extend(error for error in (status_error, list_error) if error)
    any_response = status is not None or bool(state.get("latest_by_id")) or bool(state.get("alerts_by_id"))
    state.backend_unreachable = (
        base_error or (errors[0] if errors and not any_response and all(error.code in UNREACHABLE for error in errors) else None)
    )
