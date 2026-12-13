import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import Event, Lock
from uuid import uuid4

import paho.mqtt.client as mqtt
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode
from sqlalchemy import Engine

from app.core.config import MqttConfig
from app.schemas.stations import CommandAction, CommandResult
from app.services.ingestion import ingest_message
from app.services.water_alerts import WaterThresholdCrossing

logger = logging.getLogger(__name__)
COMMAND_TIMEOUT_SECONDS = 3


@dataclass
class PendingCommand:
    ready: Event
    result: CommandResult | None = None


class MqttIngestion:
    """Ingest sensor messages and exchange commands on the same MQTT connection."""

    def __init__(
        self, config: MqttConfig, engine: Engine,
        on_water_alert: Callable[[WaterThresholdCrossing], None] | None = None,
    ) -> None:
        self.config: MqttConfig = config
        self.engine: Engine = engine
        self.on_water_alert = on_water_alert
        self._subscriptions: list[tuple[str, int]] = [
            (f"{config.topic_root}/+/telemetry", 0),
            (f"{config.topic_root}/+/status", 1),
            (f"{config.topic_root}/+/cmd/ack", 0),
        ]
        self._pending: dict[tuple[str, str], PendingCommand] = {}
        self._pending_lock = Lock()

        self.client: mqtt.Client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=f"ngapsense-api-{uuid4().hex}",
            protocol=mqtt.MQTTv311,
        )
        self.client.on_connect = self._on_connect
        self.client.on_connect_fail = self._on_connect_fail
        self.client.on_subscribe = self._on_subscribe
        self.client.on_message = self._on_message

    def start(self) -> None:
        self.client.connect_async(self.config.host, self.config.port, keepalive=60)
        if self.client.loop_start() != mqtt.MQTT_ERR_SUCCESS:
            raise RuntimeError("Could not start the MQTT network loop.")

    def stop(self) -> None:
        try:
            self.client.disconnect()
        finally:
            self.client.loop_stop()
            # The first disconnect may race an in-progress asynchronous socket connect.
            if self.client.socket() is not None:
                self.client.disconnect()

    def send_command(self, device_id: str, action: CommandAction) -> CommandResult | None:
        """Return None when the MQTT client cannot publish the command."""
        if not self.client.is_connected():
            return None

        command_id: str = str(uuid4())
        key: tuple[str, str] = (device_id, command_id)
        pending = PendingCommand(Event())
        with self._pending_lock:
            self._pending[key] = pending
        try:
            published = self.client.publish(
                f"{self.config.topic_root}/{device_id}/cmd",
                json.dumps({"command_id": command_id, "action": action}),
                qos=0,
                retain=False,
            )
            if published.rc != mqtt.MQTT_ERR_SUCCESS:
                return None
            if pending.ready.wait(COMMAND_TIMEOUT_SECONDS) and pending.result is not None:
                return pending.result
            return {"command_id": command_id, "result": "timeout"}
        finally:
            with self._pending_lock:
                self._pending.pop(key)

    def _receive_ack(self, device_id: str, payload: bytes) -> None:
        try:
            data = json.loads(payload)
        except (ValueError, RecursionError):
            return
        if not isinstance(data, dict):
            return
        command_id = data.get("command_id")
        if not isinstance(command_id, str):
            return
        result = data.get("result")
        ack: CommandResult
        if result == "success":
            ack = {"command_id": command_id, "result": "success"}
        elif result == "error" and isinstance(error := data.get("error"), str):
            ack = {"command_id": command_id, "result": "error", "error": error}
        else:
            return
        with self._pending_lock:
            pending = self._pending.get((device_id, command_id))
            if pending is not None:
                pending.result = ack
                pending.ready.set()

    def _on_connect(
        self,
        client: mqtt.Client,
        _userdata: object,
        _flags: mqtt.ConnectFlags,
        reason_code: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        if reason_code != 0:
            logger.warning("MQTT broker refused the connection (%s)", reason_code)
            return
        result, _ = client.subscribe(self._subscriptions)
        if result != mqtt.MQTT_ERR_SUCCESS:
            logger.warning("Could not send MQTT subscriptions (%s)", result)

    def _on_subscribe(
        self,
        _client: mqtt.Client,
        _userdata: object,
        _message_id: int,
        reason_codes: list[ReasonCode],
        _properties: Properties | None,
    ) -> None:
        if any(code.is_failure for code in reason_codes):
            logger.warning("MQTT broker rejected subscriptions (%s)", ", ".join(map(str, reason_codes)))

    def _on_connect_fail(self, _client: mqtt.Client, _userdata: object) -> None:
        logger.warning("Could not reach MQTT broker; reconnect will be attempted")

    def _on_message(self, _client: mqtt.Client, _userdata: object, message: mqtt.MQTTMessage) -> None:
        prefix: str = f"{self.config.topic_root}/"
        device_id, _, kind = message.topic.removeprefix(prefix).partition("/")
        if message.topic.startswith(prefix) and kind == "cmd/ack":
            if not message.retain:
                self._receive_ack(device_id, message.payload)
            return

        received_at: datetime = datetime.now(UTC)
        try:
            alert: WaterThresholdCrossing | None = ingest_message(
                self.engine,
                self.config,
                message.topic,
                message.payload,
                retained=message.retain,
                received_at=received_at,
            )
        except Exception as error:
            # A callback failure must not terminate Paho's network thread. Avoid logging payloads or driver text.
            logger.error("Unexpected MQTT ingestion failure (%s)", type(error).__name__)
            return
        if alert is not None and self.on_water_alert is not None:
            try:
                self.on_water_alert(alert)
            except Exception as error:
                logger.error("Could not dispatch water alert (%s)", type(error).__name__)
