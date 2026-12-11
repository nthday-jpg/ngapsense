from datetime import UTC, datetime
from time import monotonic

from constants import ALERTS_POLL_SECONDS, LIVE_POLL_INTERVAL, STATIONS_POLL_SECONDS
from services.api import ApiError, get_alerts, get_database_health, get_latest, get_mqtt_health, get_stations, get_status

UNREACHABLE = {"connection", "interrupted", "timeout", "url"}
BASE_URL_UNREACHABLE = {"connection", "url"}
ALERT_LIMIT_PER_STATION = 100


def fetch(get_data, *args):
    try:
        return get_data(*args), None
    except ApiError as error:
        return None, error


def update_station_list(state, refresh: bool) -> None:
    if not refresh and monotonic() < state.get("stations_next_poll", 0):
        return

    was_blocked = state.get("station_requests_blocked")
    previous_error = state.get("stations_error")
    stations, error = fetch(get_stations)
    state.stations_error = error
    if stations is not None:
        loaded_at = datetime.now(UTC).isoformat()
        state.stations_by_id = {station["device_id"]: station for station in stations}
        state.stations_loaded_at = loaded_at
        state.status_summaries = {
            device_id: saved for device_id, saved in state.get("status_summaries", {}).items()
            if device_id in state.stations_by_id and saved[1] > loaded_at
        }
        state.status_errors = set(state.get("status_errors", ())) & state.status_summaries.keys()
        # Refresh readings and alerts when membership changes or the list recovers.
        if previous_error or state.get("live_station_ids") != tuple(state.stations_by_id):
            state.live_next_poll = state.alerts_next_poll = 0

    base_error = error if error and error.code in BASE_URL_UNREACHABLE else None
    database, database_error = (None, base_error) if base_error else fetch(get_database_health)
    if not base_error:
        state.database_health_checked_at = datetime.now(UTC).isoformat()
    state.database_health_error = database_error
    if database is not None:
        state.database_health = database
        state.database_health_loaded_at = state.database_health_checked_at

    # A successful list proves the API was reachable even if a health request then failed.
    # When the list and database checks both failed to reach it, skip the remaining probe.
    if not base_error and stations is None and database_error and database_error.code in BASE_URL_UNREACHABLE:
        base_error = database_error
    state.base_error = base_error
    state.station_requests_blocked = base_error or (
        ApiError(503) if database and database["database"] == "unavailable" else None
    )
    if was_blocked or state.station_requests_blocked:
        state.live_next_poll = state.alerts_next_poll = 0

    health, health_error = (None, base_error) if base_error else fetch(get_mqtt_health)
    state.mqtt_health_error = health_error
    if health is not None:
        state.mqtt_health = health
        state.mqtt_health_loaded_at = datetime.now(UTC).isoformat()
    if stations is not None or database is not None or health is not None:
        state.backend_unreachable = None
    state.stations_next_poll = monotonic() + STATIONS_POLL_SECONDS


def effective_station_summaries(state) -> dict[str, tuple[dict, str, str]] | None:
    stations = state.get("stations_by_id")
    if stations is None:
        return None
    list_at = state.get("stations_loaded_at")
    status_summaries = state.get("status_summaries", {})
    status_errors = state.get("status_errors", ())
    unavailable = state.get("station_requests_blocked") or state.get("backend_unreachable")
    list_cached = bool(state.get("stations_error") or unavailable)
    summaries = {}
    for device_id, station in stations.items():
        saved = status_summaries.get(device_id)
        if saved is not None and saved[1] > list_at:
            source = "status_cache" if device_id in status_errors or unavailable else "status"
            summaries[device_id] = (*saved, source)
        else:
            summaries[device_id] = (station, list_at, "list_cache" if list_cached else "list")
    return summaries


def update_live(state, selected: str | None, refresh: bool) -> None:
    now = monotonic()
    poll_latest = refresh or now >= state.get("live_next_poll", 0)
    poll_alerts = refresh or now >= state.get("alerts_next_poll", 0)
    if not (poll_latest or poll_alerts or selected != state.get("status_device")):
        return

    station_ids = tuple(state.get("stations_by_id", {}))
    blocked = state.get("station_requests_blocked")
    base_error = state.get("base_error")
    status = status_error = None
    if poll_latest or selected != state.get("status_device"):
        if selected is not None:
            status, status_error = (None, blocked) if blocked else fetch(get_status, selected)
            summaries = state.get("status_summaries", {})
            errors = state.get("status_errors", set())
            if status is not None:
                loaded_at = datetime.now(UTC).isoformat()
                summary = {field: status[field] for field in ("device_id", "online", "last_heartbeat_at")}
                summaries[selected] = (summary, loaded_at)
                errors.discard(selected)
            else:
                errors.add(selected)
            state.status_summaries = summaries
            state.status_errors = errors
        state.status_device = selected
        state.station_status = status
        state.status_error = status_error

    ordered_ids = ([selected] if selected is not None else []) + [
        device_id for device_id in station_ids if device_id != selected
    ]
    any_response = status is not None
    for due, getter, cache_key, error_key, next_key, interval in (
        (poll_latest, get_latest, "latest_by_id", "latest_errors", "live_next_poll", LIVE_POLL_INTERVAL.total_seconds()),
        (poll_alerts, get_alerts, "alerts_by_id", "alert_errors", "alerts_next_poll", ALERTS_POLL_SECONDS),
    ):
        if not due:
            continue
        previous = state.get(cache_key, {})
        values, errors = {}, {}
        for device_id in ordered_ids:
            data, error = (None, blocked) if blocked else fetch(getter, device_id)
            if error:
                errors[device_id] = error
                if not blocked and device_id in previous:
                    values[device_id] = previous[device_id]
            else:
                any_response = True
                values[device_id] = data["reading"] if getter is get_latest else data
        state[cache_key] = values
        state[error_key] = errors
        state[next_key] = monotonic() + interval
    if poll_latest:
        state.live_station_ids = station_ids

    # Cached values and errors from an older batch do not establish current reachability.
    errors = []
    if poll_latest:
        errors.extend(state.latest_errors.values())
    if poll_alerts:
        errors.extend(state.alert_errors.values())
    if status_error:
        errors.append(status_error)
    if base_error or any_response or errors:
        state.backend_unreachable = base_error or (
            errors[0] if errors and not any_response and all(error.code in UNREACHABLE for error in errors) else None
        )
