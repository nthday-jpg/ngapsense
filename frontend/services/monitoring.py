from datetime import UTC, datetime
from time import monotonic

from constants import ALERTS_POLL_SECONDS, HEALTH_POLL_SECONDS, LIVE_POLL_INTERVAL
from services import api


def fetch(get_data):
    try:
        return get_data(), None
    except api.ApiError as error:
        return None, error


def update_snapshots(state, refresh: bool) -> None:
    now = monotonic()
    if refresh or now >= state.get("dashboard_next_poll", 0):
        data, error = fetch(api.get_dashboard)
        state.dashboard_error = error
        if data is not None:
            state.dashboard_data = {station["device_id"]: station for station in data}
            state.dashboard_updated_at = datetime.now(UTC).isoformat()
        state.dashboard_next_poll = now + LIVE_POLL_INTERVAL.total_seconds()

    if refresh or now >= state.get("alerts_next_poll", 0):
        data, error = fetch(api.get_alerts)
        state.alerts_error = error
        if data is not None:
            state.alerts_data = data
        state.alerts_next_poll = now + ALERTS_POLL_SECONDS

    if refresh or now >= state.get("health_next_poll", 0):
        database, _ = fetch(api.get_database_health)
        mqtt, _ = fetch(api.get_mqtt_health)
        state.system_health = {
            "database": database["database"] if database is not None else None,
            "mqtt": mqtt,
            "checked_at": datetime.now(UTC).isoformat(),
        }
        state.health_next_poll = now + HEALTH_POLL_SECONDS
