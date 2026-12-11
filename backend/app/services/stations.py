from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import and_, select, true
from sqlalchemy.orm import Session, aliased

from app.models.tables import Alert, Station, Telemetry
from app.schemas.stations import AlertEvent, StationData
from app.schemas.telemetry import TelemetryData

HEARTBEAT_TIMEOUT = timedelta(seconds=90)
RECENT_ALERT_LIMIT = 100


def dashboard(db: Session) -> list[StationData]:
    cutoff = datetime.now(UTC) - HEARTBEAT_TIMEOUT
    online = and_(Station.mqtt_online, Station.last_heartbeat_at.is_not(None), Station.last_heartbeat_at > cutoff)
    # LATERAL keeps the indexed top-one lookup inside the join, including stations without readings.
    latest = aliased(Telemetry, (
        select(Telemetry)
        .where(Telemetry.device_id == Station.device_id)
        .order_by(Telemetry.timestamp.desc(), Telemetry.id.desc())
        .limit(1)
        .correlate(Station)
        .lateral()
    ))
    query = select(Station, online, latest).outerjoin(latest, true()).order_by(Station.device_id)
    return [
        StationData(
            device_id=station.device_id, online=is_online,
            last_heartbeat_at=station.last_heartbeat_at, reading=reading,
        )
        for station, is_online, reading in db.execute(query)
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
