from datetime import datetime

from pydantic import BaseModel, ConfigDict, StrictBool

from app.core.enums import AlertLevel
from app.schemas.telemetry import TelemetryData


class StationData(BaseModel):
    device_id: str
    online: bool
    last_heartbeat_at: datetime | None
    reading: TelemetryData | None


class StatusPayload(BaseModel):
    online: StrictBool


class AlertEvent(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    device_id: str
    level: AlertLevel
    water_level: float
    timestamp: datetime
