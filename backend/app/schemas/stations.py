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
    current_level: int


class StatusPayload(BaseModel):
    online: StrictBool


class WaterThresholds(BaseModel):
    watch_cm: float
    warning_cm: float
    danger_cm: float


class WaterAlertSettings(WaterThresholds):
    model_config = ConfigDict(from_attributes=True)

    current_level: int = 0


CommandAction = Literal["led_on", "led_off", "led_blink", "buzzer_beep", "buzzer_stop"]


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
