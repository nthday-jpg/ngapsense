from datetime import UTC, datetime, timedelta
from typing import Annotated, Self

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, model_validator

from app.core.enums import AlertLevel, RainSensorHealth, WaterSensorHealth

def as_utc(value: datetime) -> datetime:
    try:
        return value.astimezone(UTC)
    except OverflowError:
        raise ValueError("Timestamp is outside the supported UTC range") from None


UtcTimestamp = Annotated[AwareDatetime, AfterValidator(as_utc)]


class HistoryRange(BaseModel):
    start: UtcTimestamp
    end: UtcTimestamp

    @model_validator(mode="after")
    def validate_range(self) -> Self:
        if self.start > self.end:
            raise ValueError("start must be earlier than or equal to end")
        if self.end - self.start > timedelta(hours=24):
            raise ValueError("Maximum range is 24 hours")
        return self


class StationSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    device_id: str
    online: bool
    last_heartbeat_at: UtcTimestamp | None


class StationList(BaseModel):
    items: list[StationSummary]


class SensorStatus(BaseModel):
    water_level: WaterSensorHealth | None
    rain: RainSensorHealth | None


class StationStatus(StationSummary):
    fw: str | None
    uptime_ms: int | None
    rssi: int | None
    sensors: SensorStatus
    timestamp: UtcTimestamp | None


class SensorReading(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    rssi: int | None
    uptime_ms: int | None
    timestamp: UtcTimestamp


class WaterLevelReadingResponse(SensorReading):
    water_level: float


class RainReadingResponse(SensorReading):
    rain_mm: float
    rain_rate: float


class LatestReadings(BaseModel):
    device_id: str
    water: WaterLevelReadingResponse | None
    rain: RainReadingResponse | None


class TelemetryHistory(BaseModel):
    device_id: str
    water: list[WaterLevelReadingResponse]
    rain: list[RainReadingResponse]


class AlertEvent(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    device_id: str
    level: AlertLevel
    water_level: float
    timestamp: UtcTimestamp


class AlertList(BaseModel):
    items: list[AlertEvent]
