from datetime import UTC, datetime, timedelta
from typing import Annotated, Self

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, model_validator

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


class TelemetryReading(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    timestamp: UtcTimestamp
    water_level: float | None
    rain_mm: float | None
    rain_rate: float | None
    rssi: int | None
    uptime_ms: int | None


class LatestTelemetry(BaseModel):
    device_id: str
    reading: TelemetryReading | None


class DashboardStation(StationStatus):
    reading: TelemetryReading | None


class DashboardSnapshot(BaseModel):
    items: list[DashboardStation]


class TelemetryHistory(BaseModel):
    device_id: str
    items: list[TelemetryReading]


class AlertEvent(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    device_id: str
    level: AlertLevel
    water_level: float
    timestamp: UtcTimestamp


class AlertList(BaseModel):
    items: list[AlertEvent]


class WaterAlertSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    threshold_cm: Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)] | None


class WaterAlertConfiguration(WaterAlertSettings):
    email_configured: bool
