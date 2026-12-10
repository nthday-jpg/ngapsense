"""Backend configuration from the process environment or the root .env file."""

import os
import re
from dataclasses import dataclass, field
from email.errors import MessageError
from email.headerregistry import Address
from ipaddress import IPv6Address
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

ENV_FILE = Path(__file__).resolve().parents[3] / ".env"
MQTT_TOPIC_SEGMENT = re.compile(r"[A-Za-z0-9_.-]+")


@dataclass(frozen=True)
class MqttConfig:
    enabled: bool = False
    host: str = ""
    port: int = 1883
    username: str | None = field(default=None, repr=False)
    password: str | None = field(default=None, repr=False)
    tls: bool = False
    topic_root: str = "ngapsense"
    allowed_device_ids: frozenset[str] = frozenset()


def _mqtt_bool(name: str, value: str) -> bool:
    value = value.strip().lower()
    if value not in {"true", "false"}:
        raise RuntimeError(f"{name} must be true or false.")
    return value == "true"


def get_mqtt_config() -> MqttConfig:
    defaults = dotenv_values(ENV_FILE)

    def setting(name: str, default: str = "") -> str:
        value = os.environ.get(name, defaults.get(name))
        return default if value is None else value

    if not _mqtt_bool("MQTT_ENABLED", setting("MQTT_ENABLED", "false")):
        return MqttConfig()

    host = setting("MQTT_HOST").strip()
    try:
        if ":" in host:
            IPv6Address(host)
        elif len(host) > 253 or not re.fullmatch(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*\.?", host):
            raise ValueError
    except ValueError:
        raise RuntimeError("MQTT_HOST must be a hostname or IP address without a scheme or port.") from None

    try:
        port = int(setting("MQTT_PORT", "1883"))
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        raise RuntimeError("MQTT_PORT must be an integer between 1 and 65535.") from None

    username = setting("MQTT_USERNAME") or None
    password = setting("MQTT_PASSWORD") or None
    if password is not None and username is None:
        raise RuntimeError("MQTT_USERNAME is required when MQTT_PASSWORD is set.")
    for name, value in (("MQTT_USERNAME", username), ("MQTT_PASSWORD", password)):
        if value is not None:
            try:
                if len(value.encode("utf-8")) > 65535 or "\0" in value:
                    raise ValueError
            except ValueError:
                raise RuntimeError(f"{name} must be valid MQTT UTF-8 of at most 65535 bytes.") from None

    tls = _mqtt_bool("MQTT_TLS", setting("MQTT_TLS", "false"))
    root = setting("MQTT_TOPIC_ROOT", "ngapsense").strip()
    if not all(MQTT_TOPIC_SEGMENT.fullmatch(part) for part in root.split("/")):
        raise RuntimeError("MQTT_TOPIC_ROOT must contain valid slash-separated MQTT topic segments.")

    allowed_ids = frozenset(part.strip() for part in setting("MQTT_ALLOWED_DEVICE_IDS").split(","))
    if not all(MQTT_TOPIC_SEGMENT.fullmatch(part) and part not in {".", ".."} for part in allowed_ids):
        raise RuntimeError("MQTT_ALLOWED_DEVICE_IDS must list one or more comma-separated device IDs.")
    if any(len(f"{root}/{device_id}/telemetry") > 65535 for device_id in allowed_ids):
        raise RuntimeError("MQTT_TOPIC_ROOT and MQTT_ALLOWED_DEVICE_IDS produce a topic over 65535 bytes.")

    return MqttConfig(
        enabled=True, host=host, port=port, username=username, password=password,
        tls=tls, topic_root=root, allowed_device_ids=allowed_ids,
    )


@dataclass(frozen=True)
class SmtpConfig:
    host: str
    port: int
    security: str
    sender: str
    recipient: str
    username: str | None = field(default=None, repr=False)
    password: str | None = field(default=None, repr=False)


def get_smtp_config() -> SmtpConfig | None:
    defaults = dotenv_values(ENV_FILE)

    def setting(name: str, default: str = "") -> str:
        value = os.environ.get(name, defaults.get(name))
        return default if value is None else value

    enabled = setting("SMTP_ENABLED", "false").strip().lower()
    if enabled not in {"true", "false"}:
        raise RuntimeError("SMTP_ENABLED must be true or false.")
    if enabled == "false":
        return None

    host = setting("SMTP_HOST").strip()
    if not host or any(char.isspace() or char in "/:" for char in host):
        raise RuntimeError("SMTP_HOST must be a hostname without a scheme or port.")
    security = setting("SMTP_SECURITY", "starttls").strip().lower()
    if security not in {"starttls", "ssl"}:
        raise RuntimeError("SMTP_SECURITY must be starttls or ssl.")
    try:
        port = int(setting("SMTP_PORT", "465" if security == "ssl" else "587"))
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        raise RuntimeError("SMTP_PORT must be an integer between 1 and 65535.") from None

    def mailbox(name: str) -> str:
        value = setting(name).strip()
        try:
            address = Address(addr_spec=value)
            if not value.isascii() or not address.username or not address.domain:
                raise ValueError
        except (ValueError, MessageError):
            raise RuntimeError(f"{name} must be a single email address.") from None
        return address.addr_spec

    username = setting("SMTP_USERNAME").strip() or None
    password = setting("SMTP_PASSWORD") or None
    if (username is None) != (password is None):
        raise RuntimeError("Set both SMTP_USERNAME and SMTP_PASSWORD, or neither.")
    return SmtpConfig(host, port, security, mailbox("SMTP_FROM"), mailbox("SMTP_TO"), username, password)


def get_database_url() -> URL:
    value = os.environ.get("DATABASE_URL")
    if value is None:
        value = dotenv_values(ENV_FILE).get("DATABASE_URL")
    if not value or not value.strip():
        raise RuntimeError("DATABASE_URL is required. Set it in the environment or root .env file.")

    try:
        url = make_url(value.strip())
        valid = (
            url.drivername == "postgresql+psycopg"
            and url.host
            and url.username
            and url.database
            and (url.port is None or 1 <= url.port <= 65535)
        )
    except (ArgumentError, ValueError):
        valid = False

    if not valid:
        # Never include the supplied URL or the parser's exception: both may contain secrets.
        raise RuntimeError(
            "DATABASE_URL must be a valid postgresql+psycopg URL with a host, user and database."
        ) from None
    return url
