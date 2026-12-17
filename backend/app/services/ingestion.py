import logging
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core import config
from app.core.enums import AlertLevel
from app.models.tables import Alert, Station, Telemetry
from app.schemas import TelemetryPayload

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AlertUpdate:
    device_id: str
    level: AlertLevel
    water_level: float
    timestamp: datetime
    crossed_threshold_cm: float | None


def get_or_create_station(db: Session, device_id: str) -> Station:
    station = db.get(Station, device_id)
    if station is None:
        station = Station(device_id=device_id)
        db.add(station)
        db.flush()
    return station


def store_reading(
    db: Session, station: Station, payload: TelemetryPayload, timestamp: datetime,
) -> AlertUpdate | None:
    db.add(Telemetry(device_id=station.device_id, timestamp=timestamp, **payload.model_dump(exclude={"boot"})))
    water = payload.water_level
    if water is None:
        return None

    thresholds = (station.watch_cm, station.warning_cm, station.danger_cm)
    level = AlertLevel(sum(water >= threshold for threshold in thresholds))
    previous = station.current_level
    if level == previous and not payload.boot:
        return None

    station.current_level = level
    crossed_threshold = None
    if level > previous:
        crossed_threshold = thresholds[level - 1]
        db.add(Alert(device_id=station.device_id, level=level, water_level=water, timestamp=timestamp))
    return AlertUpdate(station.device_id, level, water, timestamp, crossed_threshold)


def ingest_message(
    engine: Engine, topic: str, raw_payload: bytes, *, retained: bool = False,
) -> AlertUpdate | None:
    prefix = f"{config.MQTT_TOPIC_ROOT}/"
    device_id, _, kind = topic.removeprefix(prefix).partition("/")
    if retained or not topic.startswith(prefix) or kind != "telemetry" or not device_id:
        return None
    if device_id.startswith(config.DEMO_PREFIX):
        return None

    try:
        payload = TelemetryPayload.model_validate_json(raw_payload)
        received_at = datetime.now(UTC)
        with Session(engine) as db, db.begin():
            station = get_or_create_station(db, device_id)
            update = store_reading(db, station, payload, received_at)
        return update
    except (ValueError, SQLAlchemyError) as error:
        logger.warning("Could not store telemetry for %s (%s)", device_id, type(error).__name__)
        return None
