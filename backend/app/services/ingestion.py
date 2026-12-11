import logging
from datetime import datetime

from sqlalchemy import Engine
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import MQTT_DEVICE_ID_MAX_LENGTH, MQTT_TOPIC_SEGMENT, MqttConfig
from app.db.init_db import SCHEMA_INIT_COMMAND
from app.models.tables import Station, Telemetry
from app.schemas.mqtt import StatusPayload, TelemetryPayload, decode_payload
from app.services.water_alerts import WaterThresholdCrossing, evaluate_reading

logger = logging.getLogger(__name__)


def _apply_status(station: Station, payload: StatusPayload, received_at: datetime, retained: bool) -> None:
    if not retained:
        station.status_at = received_at
        station.mqtt_online = payload.online
        if payload.online:
            station.last_heartbeat_at = received_at
    elif not payload.online:
        station.mqtt_online = False

    fields = payload.model_dump(exclude_unset=True)
    sensors = fields.get("sensors", {})
    metadata = {
        key: fields[key] for key in ("fw", "uptime_ms", "rssi") if key in fields
    }
    for key, column in (("water_level", "water_sensor_status"), ("rain", "rain_sensor_status")):
        if key in sensors:
            metadata[column] = sensors[key]
    for name, value in metadata.items():
        if not retained or getattr(station, name) is None:
            setattr(station, name, value)


def ingest_message(
    engine: Engine, config: MqttConfig, topic: str, raw_payload: bytes, *, retained: bool, received_at: datetime,
) -> WaterThresholdCrossing | None:
    prefix = f"{config.topic_root}/"
    device_id, _, kind = topic.removeprefix(prefix).partition("/")
    if (
        not topic.startswith(prefix)
        or kind not in {"telemetry", "status"}
        or len(device_id) > MQTT_DEVICE_ID_MAX_LENGTH
        or device_id in {".", ".."}
        or not MQTT_TOPIC_SEGMENT.fullmatch(device_id)
    ):
        logger.debug("Ignored MQTT message outside the configured ingestion topics")
        return None

    try:
        data = decode_payload(raw_payload)
        payload = TelemetryPayload.model_validate(data) if kind == "telemetry" else StatusPayload.model_validate(data)
        if "device_id" in payload.model_fields_set and payload.device_id != device_id:
            raise ValueError("Payload device_id differs from topic")
    except (ValueError, RecursionError):
        logger.warning("Rejected invalid MQTT %s payload for %s", kind, device_id)
        return None

    if retained and isinstance(payload, TelemetryPayload):
        return None

    crossing = None
    try:
        with Session(engine) as db, db.begin():
            is_status = isinstance(payload, StatusPayload)
            station = db.get(Station, device_id, with_for_update=is_status)
            if station is None:
                # The primary key also protects concurrent first messages for a station.
                insert = sqlite_insert if engine.dialect.name == "sqlite" else postgres_insert
                db.execute(insert(Station).values(device_id=device_id).on_conflict_do_nothing(index_elements=["device_id"]))
            if isinstance(payload, TelemetryPayload):
                db.add(Telemetry(device_id=device_id, timestamp=received_at, **payload.model_dump(exclude={"device_id"})))
                # Acquire the telemetry foreign key's station lock before the rule lock.
                db.flush()
                crossing = evaluate_reading(db, device_id, payload.water_level, received_at)
            else:
                if station is None:
                    station = db.get_one(Station, device_id, with_for_update=True)
                _apply_status(station, payload, received_at, retained)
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
