from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Body, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import DEMO_PREFIX, ONLINE_WINDOW
from app.core.enums import CommandAction
from app.db.session import DbSession
from app.models.tables import Alert, Station, Telemetry
from app.schemas import Dashboard, StationData, TelemetryData, Thresholds

router = APIRouter()


def utc(timestamp: datetime) -> datetime:
    return timestamp if timestamp.tzinfo else timestamp.replace(tzinfo=UTC)


def latest_reading(db: Session, device_id: str) -> Telemetry | None:
    return db.scalar(
        select(Telemetry).where(Telemetry.device_id == device_id)
        .order_by(Telemetry.timestamp.desc(), Telemetry.id.desc()).limit(1)
    )


@router.get("/dashboard", response_model=Dashboard)
def dashboard(db: DbSession):
    cutoff = datetime.now(UTC) - ONLINE_WINDOW
    stations = []
    for station in db.scalars(select(Station).order_by(Station.device_id)):
        reading = latest_reading(db, station.device_id)
        stations.append(StationData(
            device_id=station.device_id,
            online=reading is not None and utc(reading.timestamp) > cutoff,
            reading=reading,
            watch_cm=station.watch_cm,
            warning_cm=station.warning_cm,
            danger_cm=station.danger_cm,
            current_level=station.current_level,
        ))
    alerts = list(db.scalars(select(Alert).order_by(Alert.timestamp.desc(), Alert.id.desc()).limit(100)))
    return {"stations": stations, "alerts": alerts}


@router.get("/stations/{device_id}/history", response_model=list[TelemetryData])
def history(device_id: str, start: datetime, end: datetime, db: DbSession):
    # Treat timezone-free bounds as UTC and preserve offsets when supplied.
    start, end = utc(start), utc(end)
    if start > end:
        raise HTTPException(422, "History start must not be after end")
    if db.get(Station, device_id) is None:
        raise HTTPException(404, "Station not found")
    return list(db.scalars(
        select(Telemetry).where(Telemetry.device_id == device_id, Telemetry.timestamp.between(start, end))
        .order_by(Telemetry.timestamp, Telemetry.id)
    ))


@router.post("/stations/{device_id}/command")
def send_command(
    device_id: str, action: Annotated[CommandAction, Body(embed=True)], request: Request, db: DbSession,
) -> dict[str, str]:
    if db.get(Station, device_id) is None:
        raise HTTPException(404, "Station not found")
    if device_id.startswith(DEMO_PREFIX):
        raise HTTPException(409, "Live demo stations do not accept commands")
    reading = latest_reading(db, device_id)
    if reading is None or utc(reading.timestamp) <= datetime.now(UTC) - ONLINE_WINDOW:
        raise HTTPException(409, "Station is offline")
    if not request.app.state.mqtt_ingestion.send_command(device_id, {"action": action}):
        raise HTTPException(503, "MQTT unavailable")
    return {"status": "sent"}


@router.put("/stations/{device_id}/water-alert")
def put_water_alert(device_id: str, thresholds: Thresholds, db: DbSession) -> Thresholds:
    if not 0 < thresholds.watch_cm < thresholds.warning_cm < thresholds.danger_cm < float("inf"):
        raise HTTPException(422, "Thresholds must satisfy 0 < watch_cm < warning_cm < danger_cm")
    station = db.get(Station, device_id)
    if station is None:
        raise HTTPException(404, "Station not found")
    station.watch_cm = thresholds.watch_cm
    station.warning_cm = thresholds.warning_cm
    station.danger_cm = thresholds.danger_cm
    db.commit()
    return thresholds
