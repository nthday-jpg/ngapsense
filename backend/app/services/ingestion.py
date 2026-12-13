import json
import logging
import re
from datetime import datetime

from sqlalchemy import Engine
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import DEMO_PREFIX, MqttConfig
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
        return None

    if retained and kind == "telemetry":
        return None
    if len(raw_payload) > MAX_PAYLOAD_BYTES:
        return None

    try:
        station = insert(Station).values(device_id=device_id)
        with Session(engine) as db, db.begin():
            if kind == "telemetry":
                data = json.loads(raw_payload)
                if not isinstance(data, dict):
                    raise ValueError("Expected a telemetry object")
                payload = TelemetryData.model_validate(data | {"device_id": device_id, "timestamp": received_at})
                activity = {"mqtt_online": True, "last_heartbeat_at": received_at}
                db.execute(station.values(**activity).on_conflict_do_update(
                    index_elements=[Station.device_id], set_=activity,
                ))
                db.add(Telemetry(**payload.model_dump()))
                # Keep the station and its reading ahead of the alert rule in lock order.
                db.flush()
                return evaluate_reading(db, device_id, payload.water_level, received_at)

            status = StatusPayload.model_validate_json(raw_payload)
            if status.online and retained:
                db.execute(station.on_conflict_do_nothing(index_elements=[Station.device_id]))
            else:
                update: dict[str, bool | datetime] = {"mqtt_online": status.online}
                if status.online:
                    update["last_heartbeat_at"] = received_at
                db.execute(station.values(**update).on_conflict_do_update(
                    index_elements=[Station.device_id], set_=update,
                ))
    except (ValueError, RecursionError, SQLAlchemyError) as error:
        logger.warning("Could not process MQTT %s for %s (%s)", kind, device_id, type(error).__name__)
    return None
