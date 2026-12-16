from datetime import datetime

from pydantic import BaseModel, ConfigDict


class TelemetryMeasurements(BaseModel):
    water_level: float | None = None
    rain_mm: float | None = None
    rain_rate: float | None = None
    rssi: int | None = None
    uptime_ms: int | None = None


class TelemetryPayload(TelemetryMeasurements):
    boot: bool = False


class TelemetryData(TelemetryMeasurements):
    model_config = ConfigDict(from_attributes=True)

    device_id: str
    timestamp: datetime
