import json
import logging
from concurrent.futures import ThreadPoolExecutor

import paho.mqtt.client as mqtt
from sqlalchemy import Engine

from app.core import config
from app.services.email_alerts import send_alert
from app.services.ingestion import ingest_message

logger = logging.getLogger(__name__)


class MqttIngestion:
    """Receive telemetry and publish commands on the station's command topic."""

    def __init__(self, engine: Engine, email_worker: ThreadPoolExecutor | None = None) -> None:
        self.engine = engine
        self.email_worker = email_worker
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message

    def start(self) -> None:
        self.client.connect_async(config.MQTT_HOST, config.MQTT_PORT)
        self.client.loop_start()

    def stop(self) -> None:
        self.client.disconnect()
        self.client.loop_stop()

    def send_command(self, device_id: str, payload: dict[str, str | int]) -> bool:
        topic = f"{config.MQTT_TOPIC_ROOT}/{device_id}/cmd"
        return self.client.publish(topic, json.dumps(payload)).rc == mqtt.MQTT_ERR_SUCCESS

    def _on_connect(self, client, _userdata, _flags, reason_code, _properties) -> None:
        if reason_code == 0:
            client.subscribe(f"{config.MQTT_TOPIC_ROOT}/+/telemetry")

    def _on_message(self, _client, _userdata, message: mqtt.MQTTMessage) -> None:
        transition = ingest_message(self.engine, message.topic, message.payload, retained=message.retain)
        if transition is None:
            return
        if not self.send_command(transition.device_id, {
            "action": "set_alert_level", "level": transition.level,
        }):
            logger.warning("Could not send alert level to %s", transition.device_id)
        if self.email_worker is not None and transition.crossed_threshold_cm is not None:
            self.email_worker.submit(send_alert, self.engine, transition)
