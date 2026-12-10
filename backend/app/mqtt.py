import logging
from collections.abc import Callable
from datetime import UTC, datetime
from threading import Event
from uuid import uuid4

import paho.mqtt.client as mqtt
from sqlalchemy import Engine

from app.core.config import MqttConfig
from app.services.ingestion import ingest_message
from app.services.water_alerts import WaterThresholdCrossing

logger = logging.getLogger(__name__)


class MqttIngestion:
    def __init__(
        self, config: MqttConfig, engine: Engine,
        on_water_alert: Callable[[WaterThresholdCrossing], None] | None = None,
    ) -> None:
        self.config = config
        self.engine = engine
        self.on_water_alert = on_water_alert
        self._connected = Event()
        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=f"ngapsense-api-{uuid4().hex}",
            protocol=mqtt.MQTTv311,
        )
        if config.username is not None:
            self.client.username_pw_set(config.username, config.password)
        if config.tls:
            self.client.tls_set()
        self.client.on_connect = self._on_connect
        self.client.on_connect_fail = self._on_connect_fail
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message

    @property
    def connected(self) -> bool:
        return self._connected.is_set()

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
            self._connected.clear()

    def _on_connect(self, client, _userdata, _flags, reason_code, _properties) -> None:
        if reason_code != 0:
            self._connected.clear()
            logger.warning("MQTT broker refused the connection (%s)", reason_code)
            return
        topics = [
            (f"{self.config.topic_root}/{device_id}/{kind}", qos)
            for device_id in sorted(self.config.allowed_device_ids)
            for kind, qos in (("telemetry", 0), ("status", 1))
        ]
        result, _ = client.subscribe(topics)
        self._connected.set()
        if result != mqtt.MQTT_ERR_SUCCESS:
            logger.warning("Could not send MQTT subscriptions (%s)", result)

    def _on_connect_fail(self, _client, _userdata) -> None:
        self._connected.clear()
        logger.warning("Could not reach MQTT broker; reconnect will be attempted")

    def _on_disconnect(self, _client, _userdata, _flags, reason_code, _properties) -> None:
        self._connected.clear()
        if reason_code != 0:
            logger.warning("MQTT broker disconnected (%s)", reason_code)

    def _on_message(self, _client, _userdata, message) -> None:
        received_at = datetime.now(UTC)
        alert = ingest_message(
            self.engine, self.config, message.topic, message.payload, retained=message.retain, received_at=received_at,
        )
        if alert is not None and self.on_water_alert is not None:
            self.on_water_alert(alert)
