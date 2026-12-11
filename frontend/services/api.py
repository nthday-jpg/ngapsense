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
# Allow a typical backend statement or lock timeout to produce a 503 before the HTTP client times out.
TIMEOUT_SECONDS = 7
API_ERRORS = {
    "connection": "Không kết nối được với backend.",
    "interrupted": "Kết nối với backend bị gián đoạn.",
    "timeout": "Backend phản hồi quá chậm.",
    "url": "Địa chỉ API chưa hợp lệ.",
    "response": "Phản hồi từ backend không đúng định dạng.",
    404: "Backend không tìm thấy dữ liệu được yêu cầu.",
    422: "Cấu hình ngưỡng không hợp lệ.",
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


def valid_telemetry(record: object) -> bool:
    if not isinstance(record, dict) or not valid_timestamp(record.get("timestamp")):
        return False
    if any(
        field not in record or (record[field] is not None and not valid_measurement(record[field]))
        for field in ("water_level", "rain_mm", "rain_rate")
    ):
        return False
    if (record["rain_mm"] is None) != (record["rain_rate"] is None):
        return False
    if record["water_level"] is None and record["rain_mm"] is None:
        return False
    return (
        "rssi" in record and (record["rssi"] is None or type(record["rssi"]) is int)
        and "uptime_ms" in record
        and (record["uptime_ms"] is None or (type(record["uptime_ms"]) is int and record["uptime_ms"] >= 0))
    )


def get_stations() -> list[dict]:
    items = get_json("/stations").get("items")
    if not isinstance(items, list) or not all(valid_station(item) for item in items):
        raise ApiError("response")
    return items


def get_mqtt_health() -> dict:
    data = get_json("/health/mqtt", accepted_error=503)
    if (
        type(data.get("connected")) is not bool
        or type(data.get("subscribed")) is not bool
        or (data["subscribed"] and not data["connected"])
    ):
        raise ApiError("response")
    return data


def get_database_health() -> dict:
    data = get_json("/health/db", accepted_error=503)
    database = data.get("database")
    if database not in ("connected", "unavailable", "schema_incomplete"):
        raise ApiError("response")
    if database == "schema_incomplete":
        missing = data.get("missing_tables")
        if (
            not isinstance(missing, list) or not missing
            or not all(isinstance(table, str) and table.strip() for table in missing)
            or not isinstance(data.get("detail"), str) or not data["detail"].strip()
        ):
            raise ApiError("response")
    return data


def get_status(device_id: str) -> dict:
    data = get_json(station_path(device_id, "status"))
    if not valid_station(data) or data["device_id"] != device_id:
        raise ApiError("response")
    if "rssi" not in data or (data["rssi"] is not None and type(data["rssi"]) is not int):
        raise ApiError("response")
    if data.get("timestamp") is not None and not valid_timestamp(data["timestamp"]):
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
    if data.get("device_id") != device_id or "reading" not in data:
        raise ApiError("response")
    if data["reading"] is not None and not valid_telemetry(data["reading"]):
        raise ApiError("response")
    return data


def get_history(device_id: str, start: datetime, end: datetime) -> dict:
    if start.utcoffset() is None or end.utcoffset() is None:
        raise ValueError("History bounds must include a timezone")
    query = urlencode({"start": start.astimezone(UTC).isoformat(), "end": end.astimezone(UTC).isoformat()})
    data = get_json(f"{station_path(device_id, 'history')}?{query}")
    items = data.get("items")
    if data.get("device_id") != device_id or not isinstance(items, list) or not all(map(valid_telemetry, items)):
        raise ApiError("response")
    return data


def get_alerts(device_id: str) -> list[dict]:
    items = get_json(station_path(device_id, "alerts")).get("items")
    if not isinstance(items, list):
        raise ApiError("response")
    for item in items:
        if (
            not isinstance(item, dict)
            or not valid_timestamp(item.get("timestamp"))
            or not valid_measurement(item.get("water_level"))
            or item.get("device_id") != device_id
            or not isinstance(item.get("level"), str)
        ):
            raise ApiError("response")
    return items


def _validate_water_alert(data: dict) -> dict:
    if (
        type(data.get("email_configured")) is not bool
        or "threshold_cm" not in data
        or (data["threshold_cm"] is not None and not valid_measurement(data["threshold_cm"]))
    ):
        raise ApiError("response")
    return data


def get_water_alert(device_id: str) -> dict:
    return _validate_water_alert(get_json(station_path(device_id, "water-alert")))


def save_water_alert(device_id: str, threshold_cm: float | None) -> dict:
    return _validate_water_alert(get_json(
        station_path(device_id, "water-alert"), put_data={"threshold_cm": threshold_cm},
    ))


def get_json(path: str, *, accepted_error: int | None = None, put_data: dict | None = None) -> dict:
    try:
        headers = {"Accept": "application/json"}
        if put_data is None:
            request = Request(API_BASE_URL + path, headers=headers)
        else:
            headers["Content-Type"] = "application/json"
            request = Request(API_BASE_URL + path, json.dumps(put_data).encode(), headers, method="PUT")
        if request.type not in {"http", "https"}:
            raise ApiError("url")
        try:
            response = urlopen(request, timeout=TIMEOUT_SECONDS)
        except HTTPError as error:
            if error.code != accepted_error:
                error.close()
                raise ApiError(error.code) from None
            response = error
        with response:
            try:
                data = json.load(response)
            except (ValueError, RecursionError):
                raise ApiError("response") from None
    except URLError as error:
        code = "timeout" if isinstance(error.reason, TimeoutError) else "connection"
        raise ApiError(code) from None
    except TimeoutError:
        raise ApiError("timeout") from None
    except ValueError:
        raise ApiError("url") from None
    except OSError:
        raise ApiError("interrupted") from None
    except HTTPException:
        raise ApiError("response") from None

    if not isinstance(data, dict):
        raise ApiError("response")
    return data
