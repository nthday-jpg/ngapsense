from datetime import datetime

from constants import LOCAL_TIME, TELEMETRY_FRESHNESS


def local_time(timestamp: str | None) -> str:
    if timestamp is None:
        return "—"
    return datetime.fromisoformat(timestamp).astimezone(LOCAL_TIME).strftime("%d/%m/%Y %H:%M:%S")


def telemetry_time(reading: dict | None, now: datetime) -> str:
    if reading is None:
        return "Chưa có số đo"
    timestamp = reading["timestamp"]
    age = now - datetime.fromisoformat(timestamp)
    freshness = "Dữ liệu đã cũ" if age > TELEMETRY_FRESHNESS else "Dữ liệu mới"
    return f"{local_time(timestamp)} · {freshness}"
