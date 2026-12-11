from datetime import timedelta
from zoneinfo import ZoneInfo

LOCAL_TIME = ZoneInfo("Asia/Ho_Chi_Minh")

# Target cadence for MQTT integration. Station connectivity is computed by the API.
TELEMETRY_INTERVAL = timedelta(seconds=5)
HEARTBEAT_INTERVAL = timedelta(seconds=30)
HEARTBEAT_TIMEOUT = 3 * HEARTBEAT_INTERVAL

TELEMETRY_FRESHNESS = 3 * TELEMETRY_INTERVAL
TELEMETRY_CHART_GAP = 3 * TELEMETRY_INTERVAL

LIVE_POLL_INTERVAL = TELEMETRY_INTERVAL
STATIONS_POLL_SECONDS = 30
ALERTS_POLL_SECONDS = 30
