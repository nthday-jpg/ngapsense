from datetime import datetime
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Measurement = Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]


class TelemetryData(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    device_id: str
    timestamp: datetime
    water_level: Measurement | None
    rain_mm: Measurement | None
    rain_rate: Measurement | None
    rssi: Annotated[int, Field(strict=True, ge=-(2**31), le=2**31 - 1)] | None = None
    uptime_ms: Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)] | None = None

    @model_validator(mode="after")
    def validate_measurements(self) -> Self:
        if (self.rain_mm is None) != (self.rain_rate is None):
            raise ValueError("Rain fields must both be null or both contain measurements")
        if self.water_level is None and self.rain_mm is None:
            raise ValueError("At least one sensor measurement is required")
        return self
