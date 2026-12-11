import json
from math import isfinite
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr, field_validator, model_validator

from app.core.enums import RainSensorHealth, WaterSensorHealth

MAX_PAYLOAD_BYTES = 4096
Measurement = Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]
Rssi = Annotated[int, Field(strict=True, ge=-(2**31), le=2**31 - 1)]
Uptime = Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)]


def _finite_float(value: str) -> float:
    number = float(value)
    if not isfinite(number):
        raise ValueError("JSON numbers must be finite")
    return number


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("JSON object contains a duplicate key")
        result[key] = value
    return result


def decode_payload(payload: bytes) -> dict:
    if len(payload) > MAX_PAYLOAD_BYTES:
        raise ValueError("Payload exceeds size limit")
    data = json.loads(
        payload.decode("utf-8"), parse_constant=_finite_float, parse_float=_finite_float,
        object_pairs_hook=_unique_object,
    )
    if not isinstance(data, dict):
        raise ValueError("Payload must be a JSON object")
    return data


class TelemetryPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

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


class StatusFields(BaseModel):
    # Defaults represent omitted fields. Validators run on supplied values only.
    model_config = ConfigDict(extra="ignore", validate_default=False)

    @field_validator("*", mode="before")
    @classmethod
    def reject_explicit_null(cls, value):
        if value is None:
            raise ValueError("Status fields cannot be explicitly null")
        return value


class SensorHealthPayload(StatusFields):
    water_level: WaterSensorHealth | None = None
    rain: RainSensorHealth | None = None


class StatusPayload(StatusFields):
    device_id: StrictStr | None = None
    online: StrictBool
    fw: StrictStr | None = None
    uptime_ms: Uptime | None = None
    rssi: Rssi | None = None
    sensors: SensorHealthPayload | None = None

    @field_validator("fw")
    @classmethod
    def validate_firmware_text(cls, value: str) -> str:
        value.encode("utf-8")
        if "\0" in value:
            raise ValueError("Firmware version cannot contain NUL")
        return value
