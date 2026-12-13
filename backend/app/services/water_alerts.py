from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.enums import AlertLevel
from app.models.tables import DEFAULT_DANGER_CM, DEFAULT_WATCH_CM, DEFAULT_WARNING_CM, Alert, Station, WaterAlertRule
from app.schemas.stations import WaterAlertSettings, WaterThresholds

ALERT_LEVELS = (AlertLevel.WATCH, AlertLevel.WARNING, AlertLevel.DANGER)
DEFAULT_THRESHOLDS = {"watch_cm": DEFAULT_WATCH_CM, "warning_cm": DEFAULT_WARNING_CM, "danger_cm": DEFAULT_DANGER_CM}


@dataclass(frozen=True)
class WaterAlertTransition:
    device_id: str
    level: Literal["normal"] | AlertLevel
    water_level_cm: float
    timestamp: datetime
    crossed_threshold_cm: float | None = None


def get_settings(db: Session, device_id: str) -> WaterAlertSettings:
    if db.get(Station, device_id) is None:
        raise HTTPException(404, "Station not found")
    rule = db.get(WaterAlertRule, device_id)
    if rule is None:
        return WaterAlertSettings(**DEFAULT_THRESHOLDS)
    return WaterAlertSettings.model_validate(rule)


def set_thresholds(db: Session, device_id: str, thresholds: WaterThresholds) -> WaterAlertSettings:
    with db.begin():
        if db.get(Station, device_id, with_for_update={"key_share": True}) is None:
            raise HTTPException(404, "Station not found")
        rule = db.get(WaterAlertRule, device_id)
        if rule is None:
            rule = WaterAlertRule(device_id=device_id, current_level=0)
            db.add(rule)
        rule.watch_cm = thresholds.watch_cm
        rule.warning_cm = thresholds.warning_cm
        rule.danger_cm = thresholds.danger_cm
        return WaterAlertSettings.model_validate(rule)


def evaluate_readings(
    db: Session, readings: Mapping[str, float], timestamp: datetime,
) -> dict[str, WaterAlertTransition]:
    # FOR NO KEY UPDATE serializes evaluation and threshold edits, including rule creation.
    db.execute(
        select(Station.device_id).where(Station.device_id.in_(readings))
        .order_by(Station.device_id).with_for_update(key_share=True)
    ).all()
    rules = {
        rule.device_id: rule
        for rule in db.scalars(select(WaterAlertRule).where(WaterAlertRule.device_id.in_(readings)))
    }
    transitions: dict[str, WaterAlertTransition] = {}
    for device_id, water_level in readings.items():
        rule = rules.get(device_id)
        if rule is None:
            rule = WaterAlertRule(device_id=device_id, current_level=0, **DEFAULT_THRESHOLDS)
            db.add(rule)
        transition = _evaluate_rule(db, rule, water_level, timestamp)
        if transition is not None:
            transitions[device_id] = transition
    return transitions


def classify_level(water_level: float, watch_cm: float, warning_cm: float, danger_cm: float) -> int:
    if water_level >= danger_cm:
        return 3
    if water_level >= warning_cm:
        return 2
    if water_level >= watch_cm:
        return 1
    return 0


def _evaluate_rule(
    db: Session, rule: WaterAlertRule, water_level: float, timestamp: datetime,
) -> WaterAlertTransition | None:
    thresholds = (rule.watch_cm, rule.warning_cm, rule.danger_cm)
    level = classify_level(water_level, *thresholds)
    previous = rule.current_level
    if level == previous:
        return None
    rule.current_level = level
    if level > previous:
        alert_level = ALERT_LEVELS[level - 1]
        db.add(Alert(device_id=rule.device_id, water_level=water_level, timestamp=timestamp, level=alert_level))
        return WaterAlertTransition(rule.device_id, alert_level, water_level, timestamp, thresholds[level - 1])
    return WaterAlertTransition(rule.device_id, ALERT_LEVELS[level - 1] if level else "normal", water_level, timestamp)
