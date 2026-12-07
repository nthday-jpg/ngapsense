import json
import os
from datetime import UTC, datetime
from http.client import HTTPException
from pathlib import Path
from sys import float_info
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from dotenv import dotenv_values

from constants import LOCAL_TIME

DEFAULT_BASE_URL = "http://127.0.0.1:8000"
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


def load_base_url() -> str:
    base_url = os.getenv("API_BASE_URL")
    if base_url is None:
        base_url = dotenv_values(ENV_FILE).get("API_BASE_URL")
    return ((base_url or "").strip() or DEFAULT_BASE_URL).rstrip("/")


API_BASE_URL = load_base_url()
# Leave enough time for the backend's 3 s database connection check to report a 503.
TIMEOUT_SECONDS = 4
API_ERRORS = {
    "connection": "Không kết nối được với backend.",
    "timeout": "Backend phản hồi quá chậm.",
    "url": "Địa chỉ API chưa hợp lệ.",
    "response": "Phản hồi từ backend không đúng định dạng.",
    404: "Backend không tìm thấy dữ liệu được yêu cầu.",
    503: "Cơ sở dữ liệu tạm thời chưa khả dụng.",
}


class ApiError(Exception):
    def __init__(self, code: int | str):
        self.code = code
        super().__init__(code)

    @property
    def user_message(self) -> str:
        return API_ERRORS.get(self.code, "Backend chưa thể trả dữ liệu.")


def station_path(device_id: str, resource: str) -> str:
    return f"/stations/{quote(device_id, safe='')}/{resource}"


def valid_timestamp(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        timestamp = datetime.fromisoformat(value)
        if timestamp.utcoffset() is None:
            return False
        # Both UTC and Vietnam time must be representable for the dashboard.
        timestamp.astimezone(UTC).astimezone(LOCAL_TIME)
    except (ValueError, OverflowError):
        return False
    return True


def valid_measurement(value: object) -> bool:
    return type(value) in (int, float) and 0 <= value <= float_info.max


def valid_station(item: object) -> bool:
    if not isinstance(item, dict):
        return False
    device_id = item.get("device_id")
    if not isinstance(device_id, str) or not device_id.strip():
        return False
    try:
        device_id.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return (
        isinstance(item.get("online"), bool)
        and "last_heartbeat_at" in item
        and (item["last_heartbeat_at"] is None or valid_timestamp(item["last_heartbeat_at"]))
    )


def valid_reading(record: object, *measurements: str) -> bool:
    return (
        isinstance(record, dict) and valid_timestamp(record.get("timestamp"))
        and all(valid_measurement(record.get(field)) for field in measurements)
    )


def get_stations() -> list[dict]:
    items = get_json("/stations").get("items")
    if not isinstance(items, list) or not all(valid_station(item) for item in items):
        raise ApiError("response")
    return items


def get_status(device_id: str) -> dict:
    data = get_json(station_path(device_id, "status"))
    if not valid_station(data) or data["device_id"] != device_id:
        raise ApiError("response")
    if "rssi" not in data or (data["rssi"] is not None and type(data["rssi"]) is not int):
        raise ApiError("response")
    sensors = data.get("sensors")
    if not isinstance(sensors, dict) or any(
        key not in sensors or (sensors[key] is not None and not isinstance(sensors[key], str))
        for key in ("water_level", "rain")
    ):
        raise ApiError("response")
    return data


def get_latest(device_id: str) -> dict:
    data = get_json(station_path(device_id, "latest"))
    if data.get("device_id") != device_id or "water" not in data or "rain" not in data:
        raise ApiError("response")
    if data["water"] is not None and not valid_reading(data["water"], "water_level"):
        raise ApiError("response")
    if data["rain"] is not None and not valid_reading(data["rain"], "rain_mm", "rain_rate"):
        raise ApiError("response")
    return data


def get_history(device_id: str, start: datetime, end: datetime) -> dict:
    if start.utcoffset() is None or end.utcoffset() is None:
        raise ValueError("History bounds must include a timezone")
    query = urlencode({"start": start.astimezone(UTC).isoformat(), "end": end.astimezone(UTC).isoformat()})
    data = get_json(f"{station_path(device_id, 'history')}?{query}")
    water, rain = data.get("water"), data.get("rain")
    if data.get("device_id") != device_id or not isinstance(water, list) or not isinstance(rain, list):
        raise ApiError("response")
    if not all(valid_reading(record, "water_level") for record in water) or not all(
        valid_reading(record, "rain_mm", "rain_rate") for record in rain
    ):
        raise ApiError("response")
    return data


def get_alerts(device_id: str) -> list[dict]:
    items = get_json(station_path(device_id, "alerts")).get("items")
    if not isinstance(items, list):
        raise ApiError("response")
    for item in items:
        if (
            not valid_reading(item, "water_level")
            or item.get("device_id") != device_id
            or not isinstance(item.get("level"), str)
        ):
            raise ApiError("response")
    return items


def get_json(path: str) -> dict:
    try:
        request = Request(API_BASE_URL + path, headers={"Accept": "application/json"})
        if request.type not in {"http", "https"}:
            raise ApiError("url")
        with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            try:
                data = json.load(response)
            except (ValueError, RecursionError):
                raise ApiError("response") from None
    except HTTPError as error:
        error.close()
        raise ApiError(error.code) from None
    except URLError as error:
        code = "timeout" if isinstance(error.reason, TimeoutError) else "connection"
        raise ApiError(code) from None
    except TimeoutError:
        raise ApiError("timeout") from None
    except ValueError:
        raise ApiError("url") from None
    except OSError:
        raise ApiError("connection") from None
    except HTTPException:
        raise ApiError("response") from None

    if not isinstance(data, dict):
        raise ApiError("response")
    return data
