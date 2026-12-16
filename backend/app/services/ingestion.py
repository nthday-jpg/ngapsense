import logging
from datetime import UTC, datetime

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core import config
from app.models.tables import Station, Telemetry
from app.schemas.telemetry import TelemetryPayload
from app.services.water_alerts import WaterAlertTransition, evaluate_reading

logger = logging.getLogger(__name__)


def ingest_message(
    engine: Engine, topic: str, raw_payload: bytes, *, retained: bool = False,
) -> WaterAlertTransition | None:
    prefix = f"{config.MQTT_TOPIC_ROOT}/"
    device_id, _, kind = topic.removeprefix(prefix).partition("/")
    if retained or not topic.startswith(prefix) or kind != "telemetry" or device_id.startswith(config.DEMO_PREFIX):
        return None

    try:
        payload = TelemetryPayload.model_validate_json(raw_payload)
        received_at = datetime.now(UTC)
        with Session(engine) as db, db.begin():
            station = db.get(Station, device_id)
            if station is None:
                station = Station(device_id=device_id)
                db.add(station)
            station.last_seen_at = received_at
            db.flush()
            db.add(Telemetry(device_id=device_id, timestamp=received_at, **payload.model_dump(exclude={"boot"})))
            return evaluate_reading(db, device_id, payload.water_level, received_at, boot=payload.boot)
    except (ValueError, SQLAlchemyError) as error:
        logger.warning("Could not store telemetry for %s (%s)", device_id, type(error).__name__)
        return None
