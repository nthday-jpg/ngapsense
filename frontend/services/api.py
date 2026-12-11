import json
import os
from datetime import UTC, datetime
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from dotenv import dotenv_values

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
base_url = os.getenv("API_BASE_URL")
if base_url is None:
    base_url = dotenv_values(ENV_FILE).get("API_BASE_URL")
API_BASE_URL = ((base_url or "").strip() or "http://127.0.0.1:8000").rstrip("/")
TIMEOUT_SECONDS = 7
API_ERRORS = {
    "connection": "Không kết nối được với backend.",
    "interrupted": "Kết nối với backend bị gián đoạn.",
    "timeout": "Backend phản hồi quá chậm.",
    "url": "Địa chỉ API chưa hợp lệ.",
    "response": "Phản hồi từ backend không đúng định dạng.",
    404: "Backend không tìm thấy dữ liệu được yêu cầu.",
    422: "Backend từ chối dữ liệu không hợp lệ.",
    503: "Cơ sở dữ liệu tạm thời chưa khả dụng.",
}


class ApiError(Exception):
    def __init__(self, code: int | str):
        self.code = code
        super().__init__(code)

    @property
    def user_message(self) -> str:
        return API_ERRORS.get(self.code, "Backend chưa thể trả dữ liệu.")


def get_json(path: str, *, method: str = "GET", body: dict | None = None, accept_503: bool = False) -> dict:
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    data = json.dumps(body).encode() if body is not None else None
    try:
        request = Request(API_BASE_URL + path, data=data, headers=headers, method=method)
        if request.type not in {"http", "https"}:
            raise ApiError("url")
        try:
            response = urlopen(request, timeout=TIMEOUT_SECONDS)
        except HTTPError as error:
            if not (accept_503 and error.code == 503):
                error.close()
                raise ApiError(error.code) from None
            response = error
        with response:
            try:
                result = json.load(response)
            except (json.JSONDecodeError, UnicodeError, RecursionError):
                raise ApiError("response") from None
    except URLError as error:
        raise ApiError("timeout" if isinstance(error.reason, TimeoutError) else "connection") from None
    except TimeoutError:
        raise ApiError("timeout") from None
    except ValueError:
        raise ApiError("url") from None
    except (OSError, HTTPException):
        raise ApiError("interrupted") from None
    if not isinstance(result, dict):
        raise ApiError("response")
    return result


def station_path(device_id: str, resource: str) -> str:
    return f"/stations/{quote(device_id, safe='')}/{resource}"


def get_dashboard() -> list[dict]:
    return get_json("/dashboard")["items"]


def get_alerts() -> list[dict]:
    return get_json("/alerts")["items"]


def get_mqtt_health() -> dict:
    return get_json("/health/mqtt", accept_503=True)


def get_database_health() -> dict:
    return get_json("/health/db", accept_503=True)


def get_history(device_id: str, start: datetime, end: datetime) -> dict:
    query = urlencode({"start": start.astimezone(UTC).isoformat(), "end": end.astimezone(UTC).isoformat()})
    return get_json(f"{station_path(device_id, 'history')}?{query}")


def get_water_alert(device_id: str) -> dict:
    return get_json(station_path(device_id, "water-alert"))


def save_water_alert(device_id: str, threshold_cm: float | None) -> dict:
    return get_json(station_path(device_id, "water-alert"), method="PUT", body={"threshold_cm": threshold_cm})
