from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.tables import Alert, RainReading, Station, WaterLevelReading
from app.schemas.stations import (
    AlertEvent,
    AlertList,
    HistoryRange,
    LatestReadings,
    RainReadingResponse,
    SensorStatus,
    StationList,
    StationStatus,
    StationSummary,
    TelemetryHistory,
    WaterLevelReadingResponse,
)

router = APIRouter(
    prefix="/stations",
    tags=["Stations"],
    responses={503: {"description": "Database unavailable"}},
)
DbSession = Annotated[Session, Depends(get_db)]
HEARTBEAT_TIMEOUT = timedelta(seconds=90)
STATION_NOT_FOUND = {404: {"description": "Station not found"}}


def current_online():
    cutoff = datetime.now(UTC) - HEARTBEAT_TIMEOUT
    return and_(
        Station.mqtt_online,
        Station.last_heartbeat_at.is_not(None),
        Station.last_heartbeat_at > cutoff,
    ).label("online")


def require_station(db: Session, device_id: str) -> None:
    if db.get(Station, device_id) is None:
        raise HTTPException(status_code=404, detail="Station not found")


@router.get("")
def list_stations(db: DbSession) -> StationList:
    query = select(Station.device_id, current_online(), Station.last_heartbeat_at).order_by(Station.device_id)
    return StationList(items=[StationSummary.model_validate(row) for row in db.execute(query)])


@router.get("/{device_id}/latest", responses={404: {"description": "Station or telemetry not found"}})
def latest(device_id: str, db: DbSession) -> LatestReadings:
    # Read the newest row from each series in the same database snapshot.
    latest_water_id = (
        select(WaterLevelReading.id)
        .where(WaterLevelReading.device_id == Station.device_id)
        .order_by(WaterLevelReading.timestamp.desc(), WaterLevelReading.id.desc())
        .limit(1)
        .correlate(Station)
        .scalar_subquery()
    )
    latest_rain_id = (
        select(RainReading.id)
        .where(RainReading.device_id == Station.device_id)
        .order_by(RainReading.timestamp.desc(), RainReading.id.desc())
        .limit(1)
        .correlate(Station)
        .scalar_subquery()
    )
    query = (
        select(Station.device_id, WaterLevelReading, RainReading)
        .outerjoin(WaterLevelReading, WaterLevelReading.id == latest_water_id)
        .outerjoin(RainReading, RainReading.id == latest_rain_id)
        .where(Station.device_id == device_id)
    )
    row = db.execute(query).one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Station not found")
    _, water, rain = row
    if water is None and rain is None:
        raise HTTPException(status_code=404, detail="Telemetry not found")
    return LatestReadings(
        device_id=device_id,
        water=WaterLevelReadingResponse.model_validate(water) if water is not None else None,
        rain=RainReadingResponse.model_validate(rain) if rain is not None else None,
    )


@router.get("/{device_id}/status", responses=STATION_NOT_FOUND)
def status(device_id: str, db: DbSession) -> StationStatus:
    row = db.execute(select(Station, current_online()).where(Station.device_id == device_id)).one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Station not found")
    station, online = row
    return StationStatus(
        device_id=station.device_id,
        online=online,
        last_heartbeat_at=station.last_heartbeat_at,
        fw=station.fw,
        uptime_ms=station.uptime_ms,
        rssi=station.rssi,
        sensors=SensorStatus(water_level=station.water_sensor_status, rain=station.rain_sensor_status),
        timestamp=station.status_at,
    )


@router.get("/{device_id}/history", responses=STATION_NOT_FOUND)
def history(device_id: str, bounds: Annotated[HistoryRange, Query()], db: DbSession) -> TelemetryHistory:
    require_station(db, device_id)
    water_query = (
        select(WaterLevelReading)
        .where(WaterLevelReading.device_id == device_id, WaterLevelReading.timestamp.between(bounds.start, bounds.end))
        .order_by(WaterLevelReading.timestamp, WaterLevelReading.id)
    )
    rain_query = (
        select(RainReading)
        .where(RainReading.device_id == device_id, RainReading.timestamp.between(bounds.start, bounds.end))
        .order_by(RainReading.timestamp, RainReading.id)
    )
    return TelemetryHistory(
        device_id=device_id,
        water=[WaterLevelReadingResponse.model_validate(row) for row in db.scalars(water_query)],
        rain=[RainReadingResponse.model_validate(row) for row in db.scalars(rain_query)],
    )


@router.get("/{device_id}/alerts", responses=STATION_NOT_FOUND)
def alerts(device_id: str, db: DbSession) -> AlertList:
    require_station(db, device_id)
    query = select(Alert).where(Alert.device_id == device_id).order_by(Alert.timestamp.desc(), Alert.id.desc())
    return AlertList(items=[AlertEvent.model_validate(row) for row in db.scalars(query)])
