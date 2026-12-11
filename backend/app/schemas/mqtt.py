from typing import Annotated, Self

from pydantic import BaseModel, Field, StrictBool, StrictStr, model_validator

from app.core.enums import RainSensorHealth, WaterSensorHealth

MAX_PAYLOAD_BYTES = 4096
Measurement = Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]
Rssi = Annotated[int, Field(strict=True, ge=-(2**31), le=2**31 - 1)]
Uptime = Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)]


class TelemetryPayload(BaseModel):
    device_id: StrictStr | None = None
    water_level: Measurement | None
    rain_mm: Measurement | None
    rain_rate: Measurement | None
    rssi: Rssi | None = None
    uptime_ms: Uptime | None = None

    @model_validator(mode="after")
    def validate_measurements(self) -> Self:
        if (self.rain_mm is None) != (self.rain_rate is None):
            raise ValueError("Rain fields must both be null or both contain measurements")
        if self.water_level is None and self.rain_mm is None:
            raise ValueError("At least one sensor measurement is required")
        return self


class SensorHealthPayload(BaseModel):
    water_level: WaterSensorHealth | None = None
    rain: RainSensorHealth | None = None


class StatusPayload(BaseModel):
    device_id: StrictStr | None = None
    online: StrictBool
    fw: Annotated[StrictStr, Field(pattern=r"^[^\x00]*$")] | None = None
    uptime_ms: Uptime | None = None
    rssi: Rssi | None = None
    sensors: SensorHealthPayload | None = None
