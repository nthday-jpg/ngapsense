import logging
from collections.abc import Callable
from datetime import UTC, datetime
from threading import Event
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
    """Receive telemetry and track broker connection and subscription separately."""

    def __init__(
        self, config: MqttConfig, engine: Engine,
        on_water_alert: Callable[[WaterThresholdCrossing], None] | None = None,
    ) -> None:
        self.config: MqttConfig = config
        self.engine: Engine = engine
        self.on_water_alert = on_water_alert
        self._connected: Event = Event()
        self._subscribed: Event = Event()
        self._pending_message_id: int | None = None
        self._subscriptions: list[tuple[str, int]] = []
        for device_id in sorted(config.allowed_device_ids):
            device_topic: str = f"{config.topic_root}/{device_id}"
            self._subscriptions.extend([
                (f"{device_topic}/telemetry", 0),
                (f"{device_topic}/status", 1),
            ])

        self.client: mqtt.Client = mqtt.Client(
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
        self.client.on_subscribe = self._on_subscribe
        self.client.on_message = self._on_message

    @property
    def connected(self) -> bool:
        return self._connected.is_set()

    @property
    def subscribed(self) -> bool:
        return self._subscribed.is_set()

    def _reset_connection(self) -> None:
        self._connected.clear()
        self._subscribed.clear()
        self._pending_message_id = None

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
            self._reset_connection()

    def _on_connect(
        self,
        client: mqtt.Client,
        _userdata: object,
        _flags: mqtt.ConnectFlags,
        reason_code: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        self._reset_connection()
        if reason_code != 0:
            logger.warning("MQTT broker refused the connection (%s)", reason_code)
            return
        topics = [
            (f"{self.config.topic_root}/+/{kind}", qos)
            for kind, qos in (("telemetry", 0), ("status", 1))
        ]
        result, _ = client.subscribe(topics)
        self._connected.set()
        logger.info("Connected to MQTT broker")
        result: mqtt.MQTTErrorCode
        message_id: int | None
        try:
            result, message_id = client.subscribe(self._subscriptions)
        except ValueError:
            logger.warning("Could not send MQTT subscriptions (invalid subscription request)")
            return
        if result != mqtt.MQTT_ERR_SUCCESS or message_id is None:
            logger.warning("Could not send MQTT subscriptions (%s)", result)
            return
        self._pending_message_id = message_id
        logger.info("Sent MQTT subscription request for %d topics (mid %s)", len(self._subscriptions), message_id)

    def _on_subscribe(
        self,
        _client: mqtt.Client,
        _userdata: object,
        message_id: int,
        reason_codes: list[ReasonCode],
        _properties: Properties | None,
    ) -> None:
        if message_id != self._pending_message_id:
            return
        self._pending_message_id = None

        topic_count: int = len(self._subscriptions)
        if len(reason_codes) != topic_count:
            logger.warning(
                "MQTT SUBACK (mid %s) returned %d codes for %d topics",
                message_id,
                len(reason_codes),
                topic_count,
            )
            return

        all_accepted: bool = True
        for (topic, _qos), reason_code in zip(self._subscriptions, reason_codes, strict=True):
            if reason_code.is_failure:
                all_accepted = False
                logger.warning("MQTT SUBACK rejected %s (%s)", topic, reason_code)
        if all_accepted:
            self._subscribed.set()
            logger.info("MQTT SUBACK accepted all %d topics (mid %s)", topic_count, message_id)

    def _on_connect_fail(self, _client: mqtt.Client, _userdata: object) -> None:
        self._reset_connection()
        logger.warning("Could not reach MQTT broker; reconnect will be attempted")

    def _on_disconnect(
        self,
        _client: mqtt.Client,
        _userdata: object,
        _flags: mqtt.DisconnectFlags,
        reason_code: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        self._reset_connection()
        if reason_code != 0:
            logger.warning("MQTT broker disconnected (%s)", reason_code)

    def _on_message(self, _client: mqtt.Client, _userdata: object, message: mqtt.MQTTMessage) -> None:
        received_at: datetime = datetime.now(UTC)
        try:
            alert = ingest_message(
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
        if alert is not None and self.on_water_alert is not None:
            self.on_water_alert(alert)
