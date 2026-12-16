from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Body, HTTPException, Request

from app.core.enums import CommandAction
from app.db.session import DbSession
from app.schemas.stations import AlertEvent, StationData, WaterAlertSettings
from app.schemas.telemetry import TelemetryData
from app.services import stations, water_alerts

router = APIRouter()


@router.get("/dashboard")
def dashboard(db: DbSession) -> list[StationData]:
    return stations.dashboard(db)


@router.get("/alerts", response_model=list[AlertEvent])
def recent_alerts(db: DbSession):
    return stations.alerts(db)


@router.get("/stations/{device_id}/history", response_model=list[TelemetryData])
def history(device_id: str, start: datetime, end: datetime, db: DbSession):
    # Treat timezone-free bounds as UTC and preserve offsets when supplied.
    start = start if start.tzinfo else start.replace(tzinfo=UTC)
    end = end if end.tzinfo else end.replace(tzinfo=UTC)
    if start > end:
        raise HTTPException(422, "History start must not be after end")
    return stations.history(db, device_id, start, end)


@router.post("/stations/{device_id}/command")
def send_command(
    device_id: str, action: Annotated[CommandAction, Body(embed=True)], request: Request, db: DbSession,
) -> dict[str, str]:
    with db.begin():
        stations.require_commandable_station(db, device_id)
    result = request.app.state.mqtt_ingestion.send_command(device_id, action)
    if result is None:
        raise HTTPException(503, "MQTT unavailable")
    return result


@router.get("/stations/{device_id}/water-alert", response_model=WaterAlertSettings)
def get_water_alert(device_id: str, db: DbSession):
    return water_alerts.get_settings(db, device_id)


@router.put("/stations/{device_id}/water-alert", response_model=WaterAlertSettings)
def put_water_alert(
    device_id: str, db: DbSession,
    watch_cm: Annotated[float, Body()], warning_cm: Annotated[float, Body()], danger_cm: Annotated[float, Body()],
):
    return water_alerts.set_thresholds(db, device_id, watch_cm, warning_cm, danger_cm)
