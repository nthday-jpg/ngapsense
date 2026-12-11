import logging
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import uuid4

import paho.mqtt.client as mqtt
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode
from sqlalchemy import Engine

from app.core.config import MqttConfig
from app.services.ingestion import ingest_message
from app.services.water_alerts import WaterThresholdCrossing

logger = logging.getLogger(__name__)


class MqttIngestion:
    """Subscribe and forward incoming messages to the ingestion service."""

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
        ]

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
