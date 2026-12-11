from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.enums import AlertLevel
from app.models.tables import Alert, Station, WaterAlertRule
from app.services.stations import StationDataNotFound


@dataclass(frozen=True)
class WaterThresholdCrossing:
    device_id: str
    water_level_cm: float
    threshold_cm: float
    timestamp: datetime


def get_threshold(db: Session, device_id: str) -> float | None:
    if db.get(Station, device_id) is None:
        raise StationDataNotFound("Station not found")
    rule = db.get(WaterAlertRule, device_id)
    return rule.threshold_cm if rule is not None else None


def set_threshold(db: Session, device_id: str, threshold_cm: float | None) -> None:
    with db.begin():
        # Serialize rule creation and edits for the same station.
        if db.get(Station, device_id, with_for_update=True) is None:
            raise StationDataNotFound("Station not found")
        rule = db.get(WaterAlertRule, device_id, with_for_update=True)
        if threshold_cm is None:
            if rule is not None:
                db.delete(rule)
        elif rule is None:
            db.add(WaterAlertRule(device_id=device_id, threshold_cm=threshold_cm))
        elif rule.threshold_cm != threshold_cm:
            rule.threshold_cm = threshold_cm
            rule.above_threshold = False


def evaluate_reading(
    db: Session, device_id: str, water_level: float | None, timestamp: datetime,
) -> WaterThresholdCrossing | None:
    if water_level is None:
        return None
    rule = db.get(WaterAlertRule, device_id, with_for_update=True)
    if rule is None:
        return None
    return _evaluate_rule(db, rule, water_level, timestamp)


def evaluate_readings(db: Session, readings: Mapping[str, float], timestamp: datetime) -> None:
    """Evaluate one batch of demo readings with a single rule query."""
    rules = db.scalars(
        select(WaterAlertRule).where(WaterAlertRule.device_id.in_(readings))
        .order_by(WaterAlertRule.device_id).with_for_update()
    )
    for rule in rules:
        _evaluate_rule(db, rule, readings[rule.device_id], timestamp)


def _evaluate_rule(
    db: Session, rule: WaterAlertRule, water_level: float, timestamp: datetime,
) -> WaterThresholdCrossing | None:
    device_id = rule.device_id

    above = water_level > rule.threshold_cm
    if above == rule.above_threshold:
        return None
    rule.above_threshold = above
    if not above:
        return None

    db.add(Alert(device_id=device_id, water_level=water_level, timestamp=timestamp, level=AlertLevel.WARNING))
    return WaterThresholdCrossing(device_id, water_level, rule.threshold_cm, timestamp)
