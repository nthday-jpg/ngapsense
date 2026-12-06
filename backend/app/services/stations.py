from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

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

HEARTBEAT_TIMEOUT = timedelta(seconds=90)


class StationDataNotFound(LookupError):
    """The requested station is missing."""


def _current_online():
    cutoff = datetime.now(UTC) - HEARTBEAT_TIMEOUT
    return and_(
        Station.mqtt_online,
        Station.last_heartbeat_at.is_not(None),
        Station.last_heartbeat_at > cutoff,
    ).label("online")


def _require_station(db: Session, device_id: str) -> None:
    if db.get(Station, device_id) is None:
        raise StationDataNotFound("Station not found")


def list_stations(db: Session) -> StationList:
    query = select(Station.device_id, _current_online(), Station.last_heartbeat_at).order_by(Station.device_id)
    return StationList(items=[StationSummary.model_validate(row) for row in db.execute(query)])


def latest(db: Session, device_id: str) -> LatestReadings:
    _require_station(db, device_id)
    water = db.scalar(
        select(WaterLevelReading)
        .where(WaterLevelReading.device_id == device_id)
        .order_by(WaterLevelReading.timestamp.desc(), WaterLevelReading.id.desc())
        .limit(1)
    )
    rain = db.scalar(
        select(RainReading)
        .where(RainReading.device_id == device_id)
        .order_by(RainReading.timestamp.desc(), RainReading.id.desc())
        .limit(1)
    )
    return LatestReadings(
        device_id=device_id,
        water=WaterLevelReadingResponse.model_validate(water) if water is not None else None,
        rain=RainReadingResponse.model_validate(rain) if rain is not None else None,
    )


def status(db: Session, device_id: str) -> StationStatus:
    row = db.execute(select(Station, _current_online()).where(Station.device_id == device_id)).one_or_none()
    if row is None:
        raise StationDataNotFound("Station not found")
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


def history(db: Session, device_id: str, bounds: HistoryRange) -> TelemetryHistory:
    _require_station(db, device_id)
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


def alerts(db: Session, device_id: str) -> AlertList:
    _require_station(db, device_id)
    query = (
        select(Alert)
        .where(Alert.device_id == device_id)
        .order_by(Alert.timestamp.desc(), Alert.id.desc())
        .limit(100)
    )
    return AlertList(items=[AlertEvent.model_validate(row) for row in db.scalars(query)])
