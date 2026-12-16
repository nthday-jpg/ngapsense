from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.core.enums import AlertLevel
from app.models.tables import DEFAULT_DANGER_CM, DEFAULT_WARNING_CM, DEFAULT_WATCH_CM
from app.schemas.telemetry import TelemetryData


class StationData(BaseModel):
    device_id: str
    online: bool
    last_seen_at: datetime | None
    reading: TelemetryData | None
    current_level: int


class WaterAlertSettings(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    watch_cm: float = DEFAULT_WATCH_CM
    warning_cm: float = DEFAULT_WARNING_CM
    danger_cm: float = DEFAULT_DANGER_CM
    current_level: int = 0


class AlertEvent(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    device_id: str
    level: AlertLevel
    water_level: float
    timestamp: datetime
