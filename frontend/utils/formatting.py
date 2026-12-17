from datetime import datetime

from constants import LOCAL_TIME


def local_time(timestamp: str | None) -> str:
    if timestamp is None:
        return "—"
    return datetime.fromisoformat(timestamp).astimezone(LOCAL_TIME).strftime("%d/%m/%Y %H:%M:%S")
