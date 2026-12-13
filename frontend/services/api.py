import json
import os
from datetime import UTC, datetime
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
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
API_ERRORS = {
    "connection": "Không kết nối được với backend.",
    "interrupted": "Kết nối với backend bị gián đoạn.",
    "timeout": "Backend phản hồi quá chậm.",
    "url": "Địa chỉ API chưa hợp lệ.",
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


def get_json[Response: (dict, list)](
    path: str, response_type: type[Response], *, method: str = "GET", body: dict | None = None,
    authenticated: bool = True, timeout: float = TIMEOUT_SECONDS,
) -> Response:
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    data = json.dumps(body).encode() if body is not None else None
    token = st.session_state.get("access_token") if authenticated else None
    if authenticated and not token:
        raise ApiError(401)
    try:
        if not path.startswith("/"):
            raise ApiError("url")
        request = Request(API_BASE_URL + path, data=data, headers=headers, method=method)
        if request.type not in {"http", "https"}:
            raise ApiError("url")
        if token:
            request.add_unredirected_header("Authorization", f"Bearer {token}")
        with urlopen(request, timeout=timeout) as response:
            try:
                result = json.load(response)
            except (json.JSONDecodeError, UnicodeError, RecursionError):
                raise ApiError("response") from None
    except HTTPError as error:
        error.close()
        if error.code == 401 and token:
            clear_session()
            st.session_state.auth_expired = True
            st.rerun()
        raise ApiError(error.code) from None
    except URLError as error:
        raise ApiError("timeout" if isinstance(error.reason, TimeoutError) else "connection") from None
    except TimeoutError:
        raise ApiError("timeout") from None
    except ValueError:
        raise ApiError("url") from None
    except (OSError, HTTPException):
        raise ApiError("interrupted") from None
    if not isinstance(result, response_type):
        raise ApiError("response")
    return result


def register(username: str, password: str, registration_key: str) -> None:
    get_json(
        "/auth/register", dict, method="POST", authenticated=False,
        body={"username": username, "password": password, "registration_key": registration_key},
    )


def login(username: str, password: str) -> str:
    response = get_json(
        "/auth/login", dict, method="POST", authenticated=False, body={"username": username, "password": password},
    )
    token = response.get("access_token")
    if not isinstance(token, str) or not token or response.get("token_type") != "bearer":
        raise ApiError("response")
    return token


def station_path(device_id: str, resource: str) -> str:
    return f"/stations/{quote(device_id, safe='')}/{resource}"


def get_dashboard() -> list[dict]:
    return get_json("/dashboard", list)


def get_alerts() -> list[dict]:
    return get_json("/alerts", list)


def get_history(device_id: str, start: datetime, end: datetime) -> list[dict]:
    query = urlencode({"start": start.astimezone(UTC).isoformat(), "end": end.astimezone(UTC).isoformat()})
    return get_json(f"{station_path(device_id, 'history')}?{query}", list)


def send_command(device_id: str, action: str) -> dict:
    return get_json(station_path(device_id, "command"), dict, method="POST", body={"action": action})


def send_chat(message: str, device_id: str | None) -> dict:
    response = get_json("/chat", dict, method="POST", body={"message": message, "device_id": device_id}, timeout=30)
    sql = response.get("sql")
    if not isinstance(response.get("answer"), str) or (sql is not None and not isinstance(sql, str)):
        raise ApiError("response")
    return response


def get_water_alert(device_id: str) -> dict:
    return get_json(station_path(device_id, "water-alert"), dict)


def save_water_alert(device_id: str, threshold_cm: float | None) -> dict:
    return get_json(station_path(device_id, "water-alert"), dict, method="PUT", body={"threshold_cm": threshold_cm})
