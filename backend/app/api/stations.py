from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.stations import (
    AlertList,
    HistoryRange,
    LatestTelemetry,
    StationList,
    StationStatus,
    TelemetryHistory,
)
from app.services import stations as station_service

router = APIRouter(
    prefix="/stations",
    tags=["Stations"],
    responses={500: {"description": "Internal server error"}, 503: {"description": "Database unavailable"}},
)
DbSession = Annotated[Session, Depends(get_db)]


@router.get("")
def list_stations(db: DbSession) -> StationList:
    return station_service.list_stations(db)


@router.get("/{device_id}/latest", responses={404: {"description": "Station not found"}})
def latest(device_id: str, db: DbSession) -> LatestTelemetry:
    return station_service.latest(db, device_id)


@router.get("/{device_id}/status", responses={404: {"description": "Station not found"}})
def status(device_id: str, db: DbSession) -> StationStatus:
    return station_service.status(db, device_id)


@router.get("/{device_id}/history", responses={404: {"description": "Station not found"}})
def history(device_id: str, bounds: Annotated[HistoryRange, Query()], db: DbSession) -> TelemetryHistory:
    return station_service.history(db, device_id, bounds)


@router.get("/{device_id}/alerts", responses={404: {"description": "Station not found"}})
def alerts(device_id: str, db: DbSession) -> AlertList:
    return station_service.alerts(db, device_id)
