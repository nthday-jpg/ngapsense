import logging

from httpx import Client, HTTPError
from sqlalchemy import Engine, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core import config
from app.core.enums import AlertLevel
from app.models.tables import User
from app.services.water_alerts import WaterAlertTransition

logger = logging.getLogger(__name__)
LEVEL_LABELS = {AlertLevel.WATCH: "Theo dõi", AlertLevel.WARNING: "Cảnh báo", AlertLevel.DANGER: "Nguy hiểm"}


def send_alert(engine: Engine, alert: WaterAlertTransition) -> None:
    try:
        with Session(engine) as db:
            recipients = db.scalars(select(User.email).where(User.email != "")).all()
    except SQLAlchemyError as error:
        logger.warning("Could not load alert recipients (%s)", type(error).__name__)
        return

    if not recipients:
        return

    level = LEVEL_LABELS[alert.level]
    content = (
        f"Trạm: {alert.device_id}\n"
        f"Mức cảnh báo: {level}\n"
        f"Mực nước: {alert.water_level_cm:g} cm\n"
        f"Ngưỡng tương ứng: {alert.crossed_threshold_cm:g} cm\n"
        f"Thời điểm nhận số đo (UTC): {alert.timestamp.isoformat()}\n"
    )
    with Client(headers={"api-key": config.BREVO_API_KEY}, timeout=5) as client:
        for recipient in recipients:
            try:
                client.post("https://api.brevo.com/v3/smtp/email", json={
                    "sender": {"email": config.BREVO_SENDER_EMAIL, "name": "NgậpSense"},
                    "to": [{"email": recipient}],
                    "subject": f"NgậpSense: {level}",
                    "textContent": content,
                }).raise_for_status()
            except HTTPError as error:
                logger.warning("Could not send alert email (%s)", type(error).__name__)
