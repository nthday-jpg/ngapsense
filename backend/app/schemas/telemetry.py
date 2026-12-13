from datetime import datetime

from pydantic import BaseModel, ConfigDict, StrictBool, StrictFloat


class TelemetryMeasurements(BaseModel):
    water_level: StrictFloat | None
    rain_mm: StrictFloat | None
    rain_rate: StrictFloat | None
    rssi: int | None = None
    uptime_ms: int | None = None


class TelemetryPayload(TelemetryMeasurements):
    boot: StrictBool = False


class TelemetryData(TelemetryMeasurements):
    model_config = ConfigDict(from_attributes=True)

    device_id: str
    timestamp: datetime
