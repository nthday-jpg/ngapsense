from datetime import datetime
from typing import Literal, NotRequired, TypedDict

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


CommandAction = Literal["led_on", "led_off", "buzzer_beep"]


class CommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: CommandAction


class CommandResult(TypedDict):
    command_id: str
    result: Literal["success", "error", "timeout"]
    error: NotRequired[str]


class AlertEvent(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    device_id: str
    level: AlertLevel
    water_level: float
    timestamp: datetime
