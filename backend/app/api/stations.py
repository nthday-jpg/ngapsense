from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.stations import AlertEvent, StationData
from app.schemas.telemetry import TelemetryData
from app.services import stations as station_service
from app.services import water_alerts

router = APIRouter(
    responses={500: {"description": "Internal server error"}, 503: {"description": "Database unavailable"}},
)
DbSession = Annotated[Session, Depends(get_db)]


@router.get("/dashboard", tags=["Dashboard"])
def dashboard(db: DbSession) -> list[StationData]:
    return station_service.dashboard(db)


@router.get("/alerts", tags=["Dashboard"])
def recent_alerts(db: DbSession) -> list[AlertEvent]:
    return station_service.alerts(db)


@router.get("/stations/{device_id}/history", tags=["Stations"], responses={404: {"description": "Station not found"}})
def history(device_id: str, start: datetime, end: datetime, db: DbSession) -> list[TelemetryData]:
    if start.tzinfo is None or end.tzinfo is None:
        raise HTTPException(422, "start and end must include a timezone")
    if not timedelta(0) <= end - start <= timedelta(hours=24):
        raise HTTPException(422, "History range must be between 0 and 24 hours")
    return station_service.history(db, device_id, start, end)


@router.get("/stations/{device_id}/water-alert", tags=["Stations"], responses={404: {"description": "Station not found"}})
def get_water_alert(device_id: str, db: DbSession) -> dict[str, float | None]:
    return {"threshold_cm": water_alerts.get_threshold(db, device_id)}


@router.put("/stations/{device_id}/water-alert", tags=["Stations"], responses={404: {"description": "Station not found"}})
def put_water_alert(
    device_id: str, db: DbSession, threshold_cm: Annotated[float | None, Body(embed=True, strict=True)],
) -> dict[str, float | None]:
    if threshold_cm is not None and not 0 <= threshold_cm < float("inf"):
        raise HTTPException(422, "threshold_cm must be finite and non-negative")
    water_alerts.set_threshold(db, device_id, threshold_cm)
    return {"threshold_cm": threshold_cm}
