"""Backend configuration from the process environment or the root .env file."""

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

ENV_FILE = Path(__file__).resolve().parents[3] / ".env"
DEMO_PREFIX = "demo-esp32-"
CHATBOT_ROLE = "ngapsense_chatbot"


@dataclass(frozen=True)
class MqttConfig:
    host: str = "broker.emqx.io"
    port: int = 1883
    topic_root: str = "ngapsense"


@dataclass(frozen=True)
class SmtpConfig:
    username: str
    password: str = field(repr=False)
    recipient: str


@dataclass(frozen=True)
class AuthConfig:
    registration_key: str = field(repr=False)
    jwt_secret: str = field(repr=False)


@dataclass(frozen=True)
class ChatbotConfig:
    base_url: str
    api_key: str = field(repr=False)
    model: str
    database_url: URL = field(repr=False)
    temperature_zero: bool = True


def _settings() -> dict[str, str]:
    return {key: value for key, value in dotenv_values(ENV_FILE).items() if value is not None} | os.environ


def get_auth_config() -> AuthConfig:
    settings = _settings()
    registration_key = settings.get("REGISTRATION_KEY", "")
    jwt_secret = settings.get("JWT_SECRET", "")
    if not registration_key.strip() or not jwt_secret.strip():
        raise RuntimeError("REGISTRATION_KEY and JWT_SECRET must be configured.")
    if registration_key == jwt_secret:
        raise RuntimeError("REGISTRATION_KEY and JWT_SECRET must be different.")
    return AuthConfig(registration_key, jwt_secret)


def get_mqtt_config() -> MqttConfig:
    settings = _settings()
    default = MqttConfig()
    return MqttConfig(
        host=settings.get("MQTT_HOST", default.host),
        port=int(settings.get("MQTT_PORT", str(default.port))),
        topic_root=settings.get("MQTT_TOPIC_ROOT", default.topic_root),
    )


def get_smtp_config() -> SmtpConfig | None:
    settings = _settings()
    username = settings.get("SMTP_USERNAME", "")
    password = settings.get("SMTP_PASSWORD", "")
    recipient = settings.get("SMTP_TO", "")
    if username and password and recipient:
        return SmtpConfig(username, password, recipient)
    return None


def get_database_url() -> URL:
    value = _settings().get("DATABASE_URL")
    if not value:
        raise RuntimeError("DATABASE_URL is required. Set it in the environment or root .env file.")

    try:
        url = make_url(value)
    except (ArgumentError, ValueError):
        raise RuntimeError("DATABASE_URL must be a valid postgresql+psycopg URL.") from None
    if url.drivername != "postgresql+psycopg":
        raise RuntimeError("DATABASE_URL must use postgresql+psycopg.")
    return url


def get_chatbot_config() -> ChatbotConfig | None:
    settings = _settings()
    base_url = settings.get("LLM_BASE_URL", "").strip()
    api_key = settings.get("LLM_API_KEY", "").strip()
    model = settings.get("LLM_MODEL", "").strip()
    database_url = settings.get("CHATBOT_DATABASE_URL", "").strip()
    if not all((base_url, api_key, model, database_url)):
        return None
    try:
        inference_url = urlsplit(base_url)
        port = inference_url.port
        url = make_url(database_url)
    except (ArgumentError, ValueError):
        return None
    if (
        inference_url.scheme not in {"http", "https"} or not inference_url.hostname
        or inference_url.username is not None or port == 0
    ):
        return None
    # Supavisor session connections append the project ref to the login name.
    if url.drivername != "postgresql+psycopg" or (url.username or "").split(".", 1)[0] != CHATBOT_ROLE:
        return None
    temperature_zero = settings.get("LLM_TEMPERATURE_ZERO", "true").strip().lower() != "false"
    return ChatbotConfig(base_url, api_key, model, url, temperature_zero)
