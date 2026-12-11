from datetime import UTC, datetime, timedelta

from sqlalchemy import Select, and_, select, true
from sqlalchemy.orm import InstrumentedAttribute, Session, aliased

from app.models.tables import Alert, Station, Telemetry
from app.schemas.stations import (
    AlertEvent,
    AlertList,
    DashboardSnapshot,
    DashboardStation,
    HistoryRange,
    LatestTelemetry,
    SensorStatus,
    StationList,
    StationStatus,
    StationSummary,
    TelemetryHistory,
    TelemetryReading,
)

HEARTBEAT_TIMEOUT = timedelta(seconds=90)
RECENT_ALERT_LIMIT = 100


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


def _latest_query(device_id: str | InstrumentedAttribute[str]) -> Select[tuple[Telemetry]]:
    return (
        select(Telemetry)
        .where(Telemetry.device_id == device_id)
        .order_by(Telemetry.timestamp.desc(), Telemetry.id.desc())
        .limit(1)
    )


def latest(db: Session, device_id: str) -> LatestTelemetry:
    _require_station(db, device_id)
    row = db.scalar(_latest_query(device_id))
    return LatestTelemetry(
        device_id=device_id,
        reading=TelemetryReading.model_validate(row) if row is not None else None,
    )


def _status_fields(station: Station, online: bool) -> dict:
    return dict(
        device_id=station.device_id,
        online=online,
        last_heartbeat_at=station.last_heartbeat_at,
        fw=station.fw,
        uptime_ms=station.uptime_ms,
        rssi=station.rssi,
        sensors=SensorStatus(water_level=station.water_sensor_status, rain=station.rain_sensor_status),
        timestamp=station.status_at,
    )


def status(db: Session, device_id: str) -> StationStatus:
    row = db.execute(select(Station, _current_online()).where(Station.device_id == device_id)).one_or_none()
    if row is None:
        raise StationDataNotFound("Station not found")
    return StationStatus(**_status_fields(*row))


def dashboard(db: Session) -> DashboardSnapshot:
    # LATERAL keeps the indexed top-one lookup inside the join, including stations without readings.
    latest_reading = aliased(Telemetry, _latest_query(Station.device_id).correlate(Station).lateral())
    query = (
        select(Station, _current_online(), latest_reading)
        .outerjoin(latest_reading, true())
        .order_by(Station.device_id)
    )
    return DashboardSnapshot(items=[
        DashboardStation(**_status_fields(station, online), reading=reading)
        for station, online, reading in db.execute(query)
    ])


def history(db: Session, device_id: str, bounds: HistoryRange) -> TelemetryHistory:
    _require_station(db, device_id)
    query = (
        select(Telemetry)
        .where(Telemetry.device_id == device_id, Telemetry.timestamp.between(bounds.start, bounds.end))
        .order_by(Telemetry.timestamp, Telemetry.id)
    )
    return TelemetryHistory(
        device_id=device_id,
        items=[TelemetryReading.model_validate(row) for row in db.scalars(query)],
    )


def alerts(db: Session, device_id: str | None = None) -> AlertList:
    query = select(Alert).order_by(Alert.timestamp.desc(), Alert.id.desc()).limit(RECENT_ALERT_LIMIT)
    if device_id is not None:
        _require_station(db, device_id)
        query = query.where(Alert.device_id == device_id)
    return AlertList(items=[AlertEvent.model_validate(row) for row in db.scalars(query)])
