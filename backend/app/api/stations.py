from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import AwareDatetime
from sqlalchemy.orm import Session

from app.core.auth import require_auth
from app.db.session import get_db
from app.mqtt import MqttIngestion
from app.schemas.stations import (
    AlertEvent,
    CommandRequest,
    CommandResult,
    StationData,
    WaterAlertSettings,
    WaterThresholds,
)
from app.schemas.telemetry import TelemetryData
from app.services import stations as station_service
from app.services import water_alerts

router = APIRouter(dependencies=[Depends(require_auth)])
DbSession = Annotated[Session, Depends(get_db)]


@router.get("/dashboard", tags=["Dashboard"])
def dashboard(db: DbSession) -> list[StationData]:
    return station_service.dashboard(db)


@router.get("/alerts", tags=["Dashboard"])
def recent_alerts(db: DbSession) -> list[AlertEvent]:
    return station_service.alerts(db)


@router.get("/stations/{device_id}/history", tags=["Stations"])
def history(device_id: str, start: AwareDatetime, end: AwareDatetime, db: DbSession) -> list[TelemetryData]:
    if not timedelta(0) <= end - start <= timedelta(hours=24):
        raise HTTPException(422, "History range must be between 0 and 24 hours")
    return station_service.history(db, device_id, start, end)


@router.post("/stations/{device_id}/command", tags=["Stations"])
def send_command(device_id: str, command: CommandRequest, request: Request, db: DbSession) -> CommandResult:
    # Release the database connection before waiting for the MQTT ACK.
    with db.begin():
        station_service.require_commandable_station(db, device_id)
    ingestion: MqttIngestion = request.app.state.mqtt_ingestion
    result = ingestion.send_command(device_id, command.action)
    if result is None:
        raise HTTPException(503, "MQTT unavailable")
    return result


@router.get("/stations/{device_id}/water-alert", tags=["Stations"])
def get_water_alert(device_id: str, db: DbSession) -> WaterAlertSettings:
    return water_alerts.get_settings(db, device_id)


@router.put("/stations/{device_id}/water-alert", tags=["Stations"])
def put_water_alert(device_id: str, db: DbSession, thresholds: WaterThresholds) -> WaterAlertSettings:
    if not 0 < thresholds.watch_cm < thresholds.warning_cm < thresholds.danger_cm < float("inf"):
        raise HTTPException(422, "Thresholds must be finite and satisfy 0 < watch_cm < warning_cm < danger_cm")
    return water_alerts.set_thresholds(db, device_id, thresholds)
