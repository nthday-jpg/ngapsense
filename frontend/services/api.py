import json
import os
from datetime import UTC, datetime
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

import streamlit as st
from dotenv import dotenv_values

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
base_url = os.getenv("API_BASE_URL")
if base_url is None:
    base_url = dotenv_values(ENV_FILE).get("API_BASE_URL")
API_BASE_URL = ((base_url or "").strip() or "http://127.0.0.1:8000").rstrip("/")
TIMEOUT_SECONDS = 7
CHAT_TIMEOUT_SECONDS = 75
API_ERRORS = {
    "connection": "Không kết nối được với backend hoặc backend phản hồi quá chậm.",
    "response": "Phản hồi từ backend không đúng định dạng.",
    404: "Backend không tìm thấy dữ liệu được yêu cầu.",
    422: "Backend từ chối dữ liệu không hợp lệ.",
}


class ApiError(Exception):
    def __init__(self, code: int | str):
        self.code = code
        super().__init__(code)

    @property
    def user_message(self) -> str:
        return API_ERRORS.get(self.code, "Backend chưa thể trả dữ liệu.")


def clear_session() -> None:
    # The current session owns the credentials, monitoring snapshots and chat history.
    st.session_state.clear()


def get_json(
    path: str, *, method: str = "GET", body: dict | None = None,
    authenticated: bool = True, timeout: float = TIMEOUT_SECONDS,
) -> Any:
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    data = json.dumps(body).encode() if body is not None else None
    token = st.session_state.get("access_token") if authenticated else None
    if authenticated and not token:
        raise ApiError(401)
    try:
        request = Request(API_BASE_URL + path, data=data, headers=headers, method=method)
        if request.type not in {"http", "https"}:
            raise ValueError("API requires HTTP(S)")
        if token:
            request.add_unredirected_header("Authorization", f"Bearer {token}")
        with urlopen(request, timeout=timeout) as response:
            try:
                return json.load(response)
            except (ValueError, RecursionError):
                raise ApiError("response") from None
    except HTTPError as error:
        error.close()
        if error.code == 401 and token:
            clear_session()
            st.session_state.auth_expired = True
            st.rerun()
        raise ApiError(error.code) from None
    except (OSError, HTTPException, ValueError):
        raise ApiError("connection") from None


def register(username: str, password: str, registration_key: str, email: str) -> None:
    get_json(
        "/auth/register", method="POST", authenticated=False,
        body={"username": username, "password": password, "registration_key": registration_key, "email": email},
    )


def login(username: str, password: str) -> dict[str, str]:
    return get_json(
        "/auth/login", method="POST", authenticated=False, body={"username": username, "password": password},
    )


def save_email(email: str) -> str:
    return get_json("/auth/email", method="PUT", body={"email": email})["email"]


def station_path(device_id: str, resource: str) -> str:
    return f"/stations/{quote(device_id, safe='')}/{resource}"


def get_dashboard() -> list[dict]:
    return get_json("/dashboard")


def get_alerts() -> list[dict]:
    return get_json("/alerts")


def get_history(device_id: str, start: datetime, end: datetime) -> list[dict]:
    query = urlencode({"start": start.astimezone(UTC).isoformat(), "end": end.astimezone(UTC).isoformat()})
    return get_json(f"{station_path(device_id, 'history')}?{query}")


def send_command(device_id: str, action: str) -> dict:
    return get_json(station_path(device_id, "command"), method="POST", body={"action": action})


def send_chat(message: str) -> dict:
    return get_json("/chat", method="POST", body={"message": message}, timeout=CHAT_TIMEOUT_SECONDS)


def get_water_alert(device_id: str) -> dict:
    return get_json(station_path(device_id, "water-alert"))


def save_water_alert(device_id: str, watch_cm: float, warning_cm: float, danger_cm: float) -> dict:
    return get_json(station_path(device_id, "water-alert"), method="PUT", body={
        "watch_cm": watch_cm, "warning_cm": warning_cm, "danger_cm": danger_cm,
    })
