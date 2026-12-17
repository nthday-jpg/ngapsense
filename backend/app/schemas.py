from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.core.enums import AlertLevel


class Measurements(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    water_level: float | None = None
    rain_mm: float | None = None
    rain_delta_mm: float | None = None
    rain_rate: float | None = None
    uptime_ms: int | None = None


class TelemetryPayload(Measurements):
    boot: bool = False


class TelemetryData(Measurements):
    model_config = ConfigDict(from_attributes=True)

    device_id: str
    timestamp: datetime


class Thresholds(BaseModel):
    watch_cm: float
    warning_cm: float
    danger_cm: float


class StationData(Thresholds):
    device_id: str
    online: bool
    reading: TelemetryData | None
    current_level: AlertLevel


class AlertEvent(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    device_id: str
    level: AlertLevel
    water_level: float
    timestamp: datetime


class Dashboard(BaseModel):
    stations: list[StationData]
    alerts: list[AlertEvent]
