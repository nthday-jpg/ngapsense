from datetime import timedelta
from zoneinfo import ZoneInfo

LOCAL_TIME = ZoneInfo("Asia/Ho_Chi_Minh")

# Target cadence for MQTT integration. Station connectivity is computed by the API.
WATER_INTERVAL = timedelta(seconds=5)
RAIN_INTERVAL = timedelta(seconds=60)
HEARTBEAT_INTERVAL = timedelta(seconds=30)
HEARTBEAT_TIMEOUT = 3 * HEARTBEAT_INTERVAL

WATER_FRESHNESS = 3 * WATER_INTERVAL
RAIN_FRESHNESS = 3 * RAIN_INTERVAL
WATER_CHART_GAP = 3 * WATER_INTERVAL
RAIN_CHART_GAP = 3 * RAIN_INTERVAL

LIVE_POLL_INTERVAL = WATER_INTERVAL
STATIONS_POLL_SECONDS = 30
