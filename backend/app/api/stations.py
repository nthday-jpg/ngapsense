from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from pydantic import AwareDatetime
from sqlalchemy.orm import Session

from app.core.auth import require_auth
from app.db.session import get_db
from app.mqtt import MqttIngestion
from app.schemas.stations import AlertEvent, CommandRequest, CommandResult, StationData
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
def get_water_alert(device_id: str, db: DbSession) -> dict[str, float | None]:
    return {"threshold_cm": water_alerts.get_threshold(db, device_id)}


@router.put("/stations/{device_id}/water-alert", tags=["Stations"])
def put_water_alert(
    device_id: str, db: DbSession, threshold_cm: Annotated[float | None, Body(embed=True, strict=True)],
) -> dict[str, float | None]:
    if threshold_cm is not None and not 0 <= threshold_cm < float("inf"):
        raise HTTPException(422, "threshold_cm must be finite and non-negative")
    water_alerts.set_threshold(db, device_id, threshold_cm)
    return {"threshold_cm": threshold_cm}
