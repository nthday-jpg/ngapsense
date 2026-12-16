import json
import logging
from concurrent.futures import Future, ThreadPoolExecutor
from uuid import uuid4

import paho.mqtt.client as mqtt
from sqlalchemy import Engine

from app.core import config
from app.core.enums import CommandAction, CommandResult
from app.services.email_alerts import send_alert
from app.services.ingestion import ingest_message

logger = logging.getLogger(__name__)
COMMAND_TIMEOUT_SECONDS = 3


class MqttIngestion:
    """Receive telemetry and match device acknowledgements to REST requests."""

    def __init__(self, engine: Engine, email_worker: ThreadPoolExecutor | None = None) -> None:
        self.engine = engine
        self.email_worker = email_worker
        self.pending: dict[tuple[str, str], Future[dict[str, str]]] = {}
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"ngapsense-api-{uuid4().hex}")
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message

    def start(self) -> None:
        self.client.connect_async(config.MQTT_HOST, config.MQTT_PORT)
        self.client.loop_start()

    def stop(self) -> None:
        self.client.disconnect()
        self.client.loop_stop()

    def send_command(self, device_id: str, action: CommandAction) -> dict[str, str] | None:
        command_id = str(uuid4())
        key = (device_id, command_id)
        pending = Future()
        self.pending[key] = pending
        try:
            if not self._publish(device_id, {"command_id": command_id, "action": action}):
                return None
            return pending.result(timeout=COMMAND_TIMEOUT_SECONDS)
        except TimeoutError:
            return {"command_id": command_id, "result": CommandResult.TIMEOUT, "error": "ack_timeout"}
        finally:
            del self.pending[key]

    def _publish(self, device_id: str, payload: dict[str, str]) -> bool:
        topic = f"{config.MQTT_TOPIC_ROOT}/{device_id}/cmd"
        return self.client.publish(topic, json.dumps(payload)).rc == mqtt.MQTT_ERR_SUCCESS

    def _on_connect(self, client, _userdata, _flags, reason_code, _properties) -> None:
        if reason_code == 0:
            root = config.MQTT_TOPIC_ROOT
            client.subscribe([(f"{root}/+/telemetry", 0), (f"{root}/+/cmd/ack", 0)])

    def _on_message(self, _client, _userdata, message: mqtt.MQTTMessage) -> None:
        if message.topic.endswith("/cmd/ack"):
            if not message.retain:
                self._receive_ack(message.topic.rsplit("/", 3)[-3], message.payload)
            return

        transition = ingest_message(self.engine, message.topic, message.payload, retained=message.retain)
        if transition is None:
            return
        # An automatic command cannot wait for an ACK in the MQTT network thread.
        if not self._publish(transition.device_id, {
            "command_id": str(uuid4()), "action": "set_alert_level", "level": transition.level,
        }):
            logger.warning("Could not send alert level to %s", transition.device_id)
        if self.email_worker is not None and transition.crossed_threshold_cm is not None:
            self.email_worker.submit(send_alert, self.engine, transition)

    def _receive_ack(self, device_id: str, payload: bytes) -> None:
        try:
            ack = json.loads(payload)
            command_id, result, error = ack["command_id"], ack["result"], ack["error"]
            pending = self.pending.get((device_id, command_id))
        except (ValueError, KeyError, TypeError):
            return
        if pending and not pending.done() and result in (CommandResult.SUCCESS, CommandResult.ERROR):
            if isinstance(error, str):
                pending.set_result({"command_id": command_id, "result": result, "error": error})
