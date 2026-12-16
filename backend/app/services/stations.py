from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import DEMO_PREFIX
from app.models.tables import Alert, Station, Telemetry, WaterAlertRule
from app.schemas.stations import StationData

ONLINE_WINDOW = timedelta(seconds=15)
RECENT_ALERT_LIMIT = 100


def is_online(station: Station, now: datetime) -> bool:
    if station.last_seen_at is None:
        return False
    last_seen = station.last_seen_at
    return now - (last_seen if last_seen.tzinfo else last_seen.replace(tzinfo=UTC)) < ONLINE_WINDOW


def require_commandable_station(db: Session, device_id: str) -> None:
    station = db.get(Station, device_id)
    if station is None:
        raise HTTPException(404, "Station not found")
    if device_id.startswith(DEMO_PREFIX):
        raise HTTPException(409, "Live demo stations do not accept commands")
    if not is_online(station, datetime.now(UTC)):
        raise HTTPException(409, "Station is offline")


def latest_reading(db: Session, device_id: str) -> Telemetry | None:
    return db.scalar(
        select(Telemetry).where(Telemetry.device_id == device_id)
        .order_by(Telemetry.timestamp.desc(), Telemetry.id.desc()).limit(1)
    )


def dashboard(db: Session) -> list[StationData]:
    now = datetime.now(UTC)
    rows = []
    for station in db.scalars(select(Station).order_by(Station.device_id)):
        rule = db.get(WaterAlertRule, station.device_id)
        rows.append(StationData(
            device_id=station.device_id,
            online=is_online(station, now),
            last_seen_at=station.last_seen_at,
            reading=latest_reading(db, station.device_id),
            current_level=rule.current_level if rule else 0,
        ))
    return rows


def history(db: Session, device_id: str, start: datetime, end: datetime) -> list[Telemetry]:
    if db.get(Station, device_id) is None:
        raise HTTPException(404, "Station not found")
    query = (
        select(Telemetry)
        .where(Telemetry.device_id == device_id, Telemetry.timestamp.between(start, end))
        .order_by(Telemetry.timestamp, Telemetry.id)
    )
    return list(db.scalars(query))


def alerts(db: Session) -> list[Alert]:
    query = select(Alert).order_by(Alert.timestamp.desc(), Alert.id.desc()).limit(RECENT_ALERT_LIMIT)
    return list(db.scalars(query))
