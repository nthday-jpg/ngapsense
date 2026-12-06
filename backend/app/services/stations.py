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
    """The requested station or its telemetry is missing."""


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
        raise StationDataNotFound("Station not found")
    _, water, rain = row
    if water is None and rain is None:
        raise StationDataNotFound("Telemetry not found")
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
    query = select(Alert).where(Alert.device_id == device_id).order_by(Alert.timestamp.desc(), Alert.id.desc())
    return AlertList(items=[AlertEvent.model_validate(row) for row in db.scalars(query)])
