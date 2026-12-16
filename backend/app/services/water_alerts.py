from dataclasses import dataclass
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.enums import AlertLevel
from app.models.tables import Alert, Station, WaterAlertRule
from app.schemas.stations import WaterAlertSettings

LEVELS = (AlertLevel.NORMAL, AlertLevel.WATCH, AlertLevel.WARNING, AlertLevel.DANGER)


@dataclass(frozen=True)
class WaterAlertTransition:
    device_id: str
    level: AlertLevel
    water_level_cm: float
    timestamp: datetime
    crossed_threshold_cm: float | None


def get_settings(db: Session, device_id: str) -> WaterAlertSettings:
    if db.get(Station, device_id) is None:
        raise HTTPException(404, "Station not found")
    rule = db.get(WaterAlertRule, device_id)
    return WaterAlertSettings.model_validate(rule) if rule else WaterAlertSettings()


def set_thresholds(
    db: Session, device_id: str, watch_cm: float, warning_cm: float, danger_cm: float,
) -> WaterAlertSettings:
    if not 0 < watch_cm < warning_cm < danger_cm < float("inf"):
        raise HTTPException(422, "Thresholds must satisfy 0 < watch_cm < warning_cm < danger_cm")
    if db.get(Station, device_id) is None:
        raise HTTPException(404, "Station not found")

    rule = db.get(WaterAlertRule, device_id)
    if rule is None:
        rule = WaterAlertRule(device_id=device_id, current_level=0)
        db.add(rule)
    rule.watch_cm = watch_cm
    rule.warning_cm = warning_cm
    rule.danger_cm = danger_cm
    settings = WaterAlertSettings.model_validate(rule)
    db.commit()
    return settings


def evaluate_reading(
    db: Session, device_id: str, water_level: float | None, timestamp: datetime, *, boot: bool = False,
) -> WaterAlertTransition | None:
    if water_level is None:
        return None
    rule = db.get(WaterAlertRule, device_id)
    if rule is None:
        rule = WaterAlertRule(device_id=device_id, **WaterAlertSettings().model_dump())
        db.add(rule)

    thresholds = (rule.watch_cm, rule.warning_cm, rule.danger_cm)
    level = sum(water_level >= threshold for threshold in thresholds)
    previous = rule.current_level
    if level == previous and not boot:
        return None

    rule.current_level = level
    threshold = None
    if level > previous:
        threshold = thresholds[level - 1]
        db.add(Alert(device_id=device_id, level=LEVELS[level], water_level=water_level, timestamp=timestamp))
    return WaterAlertTransition(device_id, LEVELS[level], water_level, timestamp, threshold)
