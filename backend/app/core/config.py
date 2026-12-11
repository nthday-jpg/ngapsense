"""Backend configuration from the process environment or the root .env file."""

import os
import re
from dataclasses import dataclass, field
from email.errors import MessageError
from email.headerregistry import Address
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

ENV_FILE = Path(__file__).resolve().parents[3] / ".env"
MQTT_TOPIC_SEGMENT = re.compile(r"[A-Za-z0-9_.-]+")
MQTT_DEVICE_ID_MAX_LENGTH = 128


@dataclass(frozen=True)
class MqttConfig:
    host: str = "broker.emqx.io"
    port: int = 1883
    username: str | None = field(default=None, repr=False)
    password: str | None = field(default=None, repr=False)
    tls: bool = False
    topic_root: str = "ngapsense"


def _settings() -> dict[str, str]:
    return {key: value for key, value in dotenv_values(ENV_FILE).items() if value is not None} | os.environ


def _port(name: str, value: str) -> int:
    try:
        port = int(value)
        if 1 <= port <= 65535:
            return port
    except ValueError:
        pass
    raise RuntimeError(f"{name} must be an integer between 1 and 65535.")


def get_mqtt_config() -> MqttConfig:
    settings = _settings()
    default = MqttConfig()
    host = settings.get("MQTT_HOST", default.host).strip()
    if not host or "/" in host or "@" in host or any(char.isspace() for char in host):
        raise RuntimeError("MQTT_HOST must be a hostname or IP address.")
    username = settings.get("MQTT_USERNAME") or None
    password = settings.get("MQTT_PASSWORD") or None
    if password is not None and username is None:
        raise RuntimeError("MQTT_USERNAME is required when MQTT_PASSWORD is set.")
    tls = settings.get("MQTT_TLS", "false").strip().lower()
    if tls not in {"true", "false"}:
        raise RuntimeError("MQTT_TLS must be true or false.")
    root = settings.get("MQTT_TOPIC_ROOT", default.topic_root).strip()
    if not all(MQTT_TOPIC_SEGMENT.fullmatch(part) for part in root.split("/")):
        raise RuntimeError("MQTT_TOPIC_ROOT must contain valid slash-separated MQTT topic segments.")

    return MqttConfig(
        host=host, port=_port("MQTT_PORT", settings.get("MQTT_PORT", str(default.port))),
        username=username, password=password, tls=tls == "true", topic_root=root,
    )


@dataclass(frozen=True)
class SmtpConfig:
    host: str
    port: int
    security: str
    sender: str = field(repr=False)
    recipient: str = field(repr=False)
    username: str | None = field(default=None, repr=False)
    password: str | None = field(default=None, repr=False)


def get_smtp_config() -> SmtpConfig | None:
    settings = _settings()
    username = settings.get("SMTP_USERNAME", "").strip() or None
    password = settings.get("SMTP_PASSWORD") or None
    sender = settings.get("SMTP_FROM", "").strip() or username or ""
    recipient = settings.get("SMTP_TO", "").strip()
    if not any((sender, recipient, password)):
        return None
    if (username is None) != (password is None):
        raise RuntimeError("Set both SMTP_USERNAME and SMTP_PASSWORD, or neither.")

    host = settings.get("SMTP_HOST", "smtp.gmail.com").strip()
    if not (host and sender and recipient):
        raise RuntimeError("SMTP needs a host, a sender (SMTP_FROM or SMTP_USERNAME) and SMTP_TO.")
    for name, mailbox in (("SMTP_FROM", sender), ("SMTP_TO", recipient)):
        try:
            Address(addr_spec=mailbox)
        except (MessageError, ValueError):
            raise RuntimeError(f"{name} must be a single email address.") from None
    security = settings.get("SMTP_SECURITY", "starttls").strip().lower()
    if security not in {"starttls", "ssl"}:
        raise RuntimeError("SMTP_SECURITY must be starttls or ssl.")
    port = _port("SMTP_PORT", settings.get("SMTP_PORT", "465" if security == "ssl" else "587"))
    return SmtpConfig(host, port, security, sender, recipient, username, password)


def get_database_url() -> URL:
    value = _settings().get("DATABASE_URL", "").strip()
    if not value:
        raise RuntimeError("DATABASE_URL is required. Set it in the environment or root .env file.")

    try:
        url = make_url(value)
        if (
            url.drivername == "postgresql+psycopg"
            and url.host
            and url.username
            and url.database
            and (url.port is None or 1 <= url.port <= 65535)
        ):
            return url
    except (ArgumentError, ValueError):
        pass
    # Never include the supplied URL or parser error: both may contain credentials.
    raise RuntimeError("DATABASE_URL must be a valid postgresql+psycopg URL with a host, user and database.")
