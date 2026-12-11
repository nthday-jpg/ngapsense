import json
import logging
import re
from datetime import datetime

from sqlalchemy import Engine
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import DEMO_PREFIX, MqttConfig
from app.db.init_db import SCHEMA_INIT_COMMAND
from app.models.tables import Station, Telemetry
from app.schemas.stations import StatusPayload
from app.schemas.telemetry import TelemetryData
from app.services.water_alerts import WaterThresholdCrossing, evaluate_reading

logger = logging.getLogger(__name__)
MAX_PAYLOAD_BYTES = 4096
MQTT_DEVICE_ID = re.compile(r"[A-Za-z0-9_.-]{1,128}")


def ingest_message(
    engine: Engine, config: MqttConfig, topic: str, raw_payload: bytes, *, retained: bool, received_at: datetime,
) -> WaterThresholdCrossing | None:
    prefix = f"{config.topic_root}/"
    device_id, _, kind = topic.removeprefix(prefix).partition("/")
    if (
        not topic.startswith(prefix)
        or kind not in {"telemetry", "status"}
        or device_id.startswith(DEMO_PREFIX)
        or device_id in {".", ".."}
        or not MQTT_DEVICE_ID.fullmatch(device_id)
    ):
        logger.debug("Ignored MQTT message outside the configured ingestion topics")
        return None

    if retained and kind == "telemetry":
        return None
    if len(raw_payload) > MAX_PAYLOAD_BYTES:
        logger.warning("Rejected oversized MQTT %s payload for %s", kind, device_id)
        return None

    try:
        data = json.loads(raw_payload)
        if not isinstance(data, dict):
            raise ValueError("MQTT payload must be a JSON object")
        if data.get("device_id", device_id) != device_id:
            raise ValueError("MQTT device ID does not match topic")
        payload: TelemetryData | StatusPayload
        if kind == "telemetry":
            data["device_id"] = device_id
            data["timestamp"] = received_at
            payload = TelemetryData.model_validate(data)
        else:
            payload = StatusPayload.model_validate(data)
    except (ValueError, RecursionError):
        logger.warning("Rejected invalid MQTT %s payload for %s", kind, device_id)
        return None

    crossing: WaterThresholdCrossing | None = None
    try:
        with Session(engine) as db, db.begin():
            is_status = isinstance(payload, StatusPayload)
            station = db.get(Station, device_id, with_for_update=is_status)
            if station is None:
                # The primary key also protects concurrent first messages for a station.
                db.execute(
                    insert(Station).values(device_id=device_id)
                    .on_conflict_do_nothing(index_elements=[Station.device_id])
                )
            if isinstance(payload, TelemetryData):
                db.add(Telemetry(**payload.model_dump()))
                # Acquire the telemetry foreign key's station lock before the rule lock.
                db.flush()
                crossing = evaluate_reading(db, device_id, payload.water_level, received_at)
            else:
                if station is None:
                    station = db.get_one(Station, device_id, with_for_update=True)
                if not payload.online:
                    station.mqtt_online = False
                elif not retained:
                    station.mqtt_online = True
                    station.last_heartbeat_at = received_at
    except SQLAlchemyError as error:
        # SQL and driver errors can include connection details or parameters.
        sqlstate = getattr(error.orig, "sqlstate", None) if isinstance(error, DBAPIError) else None
        logger.warning(
            "Could not store MQTT %s for %s (%s, SQLSTATE %s)", kind, device_id, type(error).__name__, sqlstate or "-",
        )
        if sqlstate == "42P01":
            logger.warning("NgapSense database table missing. Run %s", SCHEMA_INIT_COMMAND)
        return None
    return crossing
