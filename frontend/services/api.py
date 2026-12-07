import json
import os
from datetime import UTC, datetime
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from dotenv import dotenv_values

DEFAULT_BASE_URL = "http://127.0.0.1:8000"
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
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


def get_history(device_id: str, start: datetime, end: datetime) -> dict:
    if start.utcoffset() is None or end.utcoffset() is None:
        raise ValueError("History bounds must include a timezone")
    query = urlencode({"start": start.astimezone(UTC).isoformat(), "end": end.astimezone(UTC).isoformat()})
    data = get_json(f"{station_path(device_id, 'history')}?{query}", "device_id", "water", "rain")
    if not isinstance(data["water"], list) or not isinstance(data["rain"], list):
        raise ApiError("response")
    return data


def get_json(path: str, *required_fields: str) -> dict:
    base_url = os.getenv("API_BASE_URL")
    if base_url is None:
        base_url = dotenv_values(ENV_FILE).get("API_BASE_URL")
    url = ((base_url or "").strip() or DEFAULT_BASE_URL).rstrip("/") + path
    try:
        request = Request(url, headers={"Accept": "application/json"})
        if request.type not in {"http", "https"}:
            raise ApiError("url")
        with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            data = json.load(response)
    except HTTPError as error:
        error.close()
        raise ApiError(error.code) from None
    except URLError as error:
        code = "timeout" if isinstance(error.reason, TimeoutError) else "connection"
        raise ApiError(code) from None
    except TimeoutError:
        raise ApiError("timeout") from None
    except (json.JSONDecodeError, UnicodeError):
        raise ApiError("response") from None
    except ValueError:
        raise ApiError("url") from None
    except (OSError, HTTPException):
        raise ApiError("connection") from None

    if not isinstance(data, dict) or not all(field in data for field in required_fields):
        raise ApiError("response")
    return data
