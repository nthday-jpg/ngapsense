from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import and_, func, select, true
from sqlalchemy.orm import Session, aliased
from sqlalchemy.sql.elements import ColumnElement

from app.core.config import DEMO_PREFIX
from app.models.tables import Alert, Station, Telemetry, WaterAlertRule
from app.schemas.stations import AlertEvent, StationData
from app.schemas.telemetry import TelemetryData

HEARTBEAT_TIMEOUT = timedelta(seconds=90)
RECENT_ALERT_LIMIT = 100


def _online() -> ColumnElement[bool]:
    cutoff = datetime.now(UTC) - HEARTBEAT_TIMEOUT
    return and_(Station.mqtt_online, Station.last_heartbeat_at.is_not(None), Station.last_heartbeat_at > cutoff)


def require_commandable_station(db: Session, device_id: str) -> None:
    online: bool | None = db.scalar(select(_online()).where(Station.device_id == device_id))
    if online is None:
        raise HTTPException(404, "Station not found")
    if device_id.startswith(DEMO_PREFIX):
        raise HTTPException(409, "Live demo stations do not accept commands")
    if not online:
        raise HTTPException(409, "Station is offline")


def dashboard(db: Session) -> list[StationData]:
    # LATERAL keeps the indexed top-one lookup inside the join, including stations without readings.
    latest = aliased(Telemetry, (
        select(Telemetry)
        .where(Telemetry.device_id == Station.device_id)
        .order_by(Telemetry.timestamp.desc(), Telemetry.id.desc())
        .limit(1)
        .correlate(Station)
        .lateral()
    ))
    query = (
        select(Station, _online(), latest, func.coalesce(WaterAlertRule.current_level, 0))
        .outerjoin_from(Station, latest, true())
        .outerjoin_from(Station, WaterAlertRule, WaterAlertRule.device_id == Station.device_id)
        .order_by(Station.device_id)
    )
    return [
        StationData(
            device_id=station.device_id, online=is_online,
            last_heartbeat_at=station.last_heartbeat_at, reading=reading, current_level=current_level,
        )
        for station, is_online, reading, current_level in db.execute(query)
    ]


def history(db: Session, device_id: str, start: datetime, end: datetime) -> list[TelemetryData]:
    if db.get(Station, device_id) is None:
        raise HTTPException(404, "Station not found")
    query = (
        select(Telemetry)
        .where(Telemetry.device_id == device_id, Telemetry.timestamp.between(start, end))
        .order_by(Telemetry.timestamp, Telemetry.id)
    )
    return [TelemetryData.model_validate(row) for row in db.scalars(query)]


def alerts(db: Session) -> list[AlertEvent]:
    query = select(Alert).order_by(Alert.timestamp.desc(), Alert.id.desc()).limit(RECENT_ALERT_LIMIT)
    return [AlertEvent.model_validate(row) for row in db.scalars(query)]
