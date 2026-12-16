import os
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

import httpx
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env")
API_BASE_URL = (os.getenv("API_BASE_URL") or "http://127.0.0.1:8000").rstrip("/")

API_ERRORS = {
    "connection": "Không kết nối được với backend hoặc backend phản hồi quá chậm.",
    "response": "Phản hồi từ backend không đúng định dạng.",
    404: "Backend không tìm thấy dữ liệu được yêu cầu.",
    422: "Backend từ chối dữ liệu không hợp lệ.",
}


class ApiError(Exception):
    def __init__(self, code: int | str):
        self.code = code
        self.user_message = API_ERRORS.get(code, "Backend chưa thể trả dữ liệu.")
        super().__init__(self.user_message)


def get_json(
    path: str, *, method: str = "GET", body: dict | None = None, params: dict | None = None, timeout: float = 7,
):
    try:
        response = httpx.request(method, API_BASE_URL + path, json=body, params=params, timeout=timeout)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as error:
        raise ApiError(error.response.status_code) from None
    except (httpx.RequestError, httpx.InvalidURL):
        raise ApiError("connection") from None
    except ValueError:
        raise ApiError("response") from None


def register(username: str, password: str, registration_key: str, email: str) -> None:
    get_json("/auth/register", method="POST", body={
        "username": username, "password": password, "registration_key": registration_key, "email": email,
    })


def login(username: str, password: str) -> dict:
    return get_json("/auth/login", method="POST", body={"username": username, "password": password})


def save_email(user_id: int, email: str) -> str:
    return get_json("/auth/email", method="PUT", body={"user_id": user_id, "email": email})["email"]


def station_path(device_id: str, resource: str) -> str:
    return f"/stations/{quote(device_id, safe='')}/{resource}"


def get_dashboard() -> list[dict]:
    return get_json("/dashboard")


def get_alerts() -> list[dict]:
    return get_json("/alerts")


def get_history(device_id: str, start: datetime, end: datetime) -> list[dict]:
    return get_json(station_path(device_id, "history"), params={
        "start": start.astimezone(UTC).isoformat(),
        "end": end.astimezone(UTC).isoformat(),
    })


def send_command(device_id: str, action: str) -> dict:
    return get_json(station_path(device_id, "command"), method="POST", body={"action": action})


def send_chat(message: str) -> str:
    return get_json("/chat", method="POST", body={"message": message}, timeout=75)["answer"]


def get_water_alert(device_id: str) -> dict:
    return get_json(station_path(device_id, "water-alert"))


def save_water_alert(device_id: str, watch_cm: float, warning_cm: float, danger_cm: float) -> dict:
    return get_json(station_path(device_id, "water-alert"), method="PUT", body={
        "watch_cm": watch_cm, "warning_cm": warning_cm, "danger_cm": danger_cm,
    })
