from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.stations import (
    AlertList,
    DashboardSnapshot,
    HistoryRange,
    LatestTelemetry,
    StationList,
    StationStatus,
    TelemetryHistory,
    WaterAlertConfiguration,
    WaterAlertSettings,
)
from app.services import stations as station_service
from app.services import water_alerts

router = APIRouter(
    responses={500: {"description": "Internal server error"}, 503: {"description": "Database unavailable"}},
)
DbSession = Annotated[Session, Depends(get_db)]


@router.get("/dashboard", tags=["Dashboard"])
def dashboard(db: DbSession) -> DashboardSnapshot:
    return station_service.dashboard(db)


@router.get("/alerts", tags=["Dashboard"])
def recent_alerts(db: DbSession) -> AlertList:
    return station_service.alerts(db)


@router.get("/stations", tags=["Stations"])
def list_stations(db: DbSession) -> StationList:
    return station_service.list_stations(db)


@router.get("/stations/{device_id}/latest", tags=["Stations"], responses={404: {"description": "Station not found"}})
def latest(device_id: str, db: DbSession) -> LatestTelemetry:
    return station_service.latest(db, device_id)


@router.get("/stations/{device_id}/status", tags=["Stations"], responses={404: {"description": "Station not found"}})
def status(device_id: str, db: DbSession) -> StationStatus:
    return station_service.status(db, device_id)


@router.get("/stations/{device_id}/history", tags=["Stations"], responses={404: {"description": "Station not found"}})
def history(device_id: str, bounds: Annotated[HistoryRange, Query()], db: DbSession) -> TelemetryHistory:
    return station_service.history(db, device_id, bounds)


@router.get("/stations/{device_id}/alerts", tags=["Stations"], responses={404: {"description": "Station not found"}})
def alerts(device_id: str, db: DbSession) -> AlertList:
    return station_service.alerts(db, device_id)


@router.get("/stations/{device_id}/water-alert", tags=["Stations"], responses={404: {"description": "Station not found"}})
def get_water_alert(device_id: str, db: DbSession, request: Request) -> WaterAlertConfiguration:
    return WaterAlertConfiguration(
        threshold_cm=water_alerts.get_threshold(db, device_id),
        email_configured=request.app.state.alert_email_configured,
    )


@router.put("/stations/{device_id}/water-alert", tags=["Stations"], responses={404: {"description": "Station not found"}})
def put_water_alert(
    device_id: str, settings: WaterAlertSettings, db: DbSession, request: Request,
) -> WaterAlertConfiguration:
    water_alerts.set_threshold(db, device_id, settings.threshold_cm)
    return WaterAlertConfiguration(
        threshold_cm=settings.threshold_cm, email_configured=request.app.state.alert_email_configured,
    )
