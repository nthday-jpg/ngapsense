from datetime import datetime

from pydantic import BaseModel, ConfigDict, StrictFloat


class TelemetryData(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    device_id: str
    timestamp: datetime
    water_level: StrictFloat | None
    rain_mm: StrictFloat | None
    rain_rate: StrictFloat | None
    rssi: int | None = None
    uptime_ms: int | None = None
