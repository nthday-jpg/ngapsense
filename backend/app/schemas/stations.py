import re
from datetime import UTC, datetime
from typing import Annotated, Self

from pydantic import AfterValidator, AwareDatetime, BaseModel, BeforeValidator, ConfigDict, model_validator

from app.core.enums import AlertLevel, RainSensorHealth, WaterSensorHealth

UTC_TIMESTAMP_PATTERN = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:[Zz]|\+00:00)"
)


def as_utc(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)


def require_utc_timestamp(value: object) -> str:
    if not isinstance(value, str) or UTC_TIMESTAMP_PATTERN.fullmatch(value) is None:
        raise ValueError("Use an RFC 3339 timestamp in UTC, for example 2026-12-06T01:00:00Z")
    return value


UtcTimestamp = Annotated[datetime, AfterValidator(as_utc)]
UtcQueryTimestamp = Annotated[AwareDatetime, BeforeValidator(require_utc_timestamp)]


class HistoryRange(BaseModel):
    start: UtcQueryTimestamp
    end: UtcQueryTimestamp

    @model_validator(mode="after")
    def validate_order(self) -> Self:
        if self.start > self.end:
            raise ValueError("start must be earlier than or equal to end")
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
