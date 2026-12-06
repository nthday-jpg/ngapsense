from enum import StrEnum


class WaterSensorHealth(StrEnum):
    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"
    ERROR = "ERROR"


class RainSensorHealth(StrEnum):
    HEALTHY = "HEALTHY"
    ERROR = "ERROR"


class AlertLevel(StrEnum):
    WATCH = "watch"
    WARNING = "warning"
    DANGER = "danger"
