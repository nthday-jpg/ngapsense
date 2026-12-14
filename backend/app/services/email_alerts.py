import logging
import smtplib
import ssl
from collections.abc import Sequence
from email.message import EmailMessage
from queue import Empty, Full, Queue
from threading import Event, Thread

from httpx import Client, HTTPStatusError, RequestError
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.core.config import BrevoConfig, SmtpConfig
from app.core.enums import AlertLevel
from app.models.tables import User
from app.services.water_alerts import WaterAlertTransition

logger = logging.getLogger(__name__)
EMAIL_TIMEOUT = 5
LEVEL_LABELS = {AlertLevel.WATCH: "Theo dõi", AlertLevel.WARNING: "Cảnh báo", AlertLevel.DANGER: "Nguy hiểm"}


def send_alert(config: BrevoConfig | SmtpConfig, engine: Engine, alert: WaterAlertTransition) -> None:
    with Session(engine) as db:
        recipients = db.scalars(select(User.email).where(User.email != "").distinct()).all()
    if not recipients:
        logger.info("No email recipients configured for water alerts")
        return

    level = LEVEL_LABELS[alert.level]
    subject = f"NgậpSense: {level}"
    content = (
        f"Trạm: {alert.device_id}\n"
        f"Mức cảnh báo: {level}\n"
        f"Mực nước: {alert.water_level_cm:g} cm\n"
        f"Ngưỡng tương ứng: {alert.crossed_threshold_cm:g} cm\n"
        f"Thời điểm nhận số đo (UTC): {alert.timestamp.isoformat()}\n"
    )
    if isinstance(config, BrevoConfig):
        _send_brevo(config, recipients, subject, content)
        return

    with smtplib.SMTP("smtp.gmail.com", 587, timeout=EMAIL_TIMEOUT) as smtp:
        smtp.starttls(context=ssl.create_default_context())
        smtp.login(config.username, config.password)
        for recipient in recipients:
            try:
                message = EmailMessage()
                message["Subject"] = subject
                message["From"] = config.username
                message["To"] = recipient
                message.set_content(content)
                smtp.send_message(message, to_addrs=[recipient])
            except Exception:
                logger.warning("Could not send alert to a recipient")


def _send_brevo(config: BrevoConfig, recipients: Sequence[str], subject: str, content: str) -> None:
    with Client(headers={"api-key": config.api_key}, timeout=EMAIL_TIMEOUT, follow_redirects=False) as client:
        for recipient in recipients:
            try:
                response = client.post("https://api.brevo.com/v3/smtp/email", json={
                    "sender": {"email": config.sender, "name": "NgậpSense"},
                    "to": [{"email": recipient}],
                    "subject": subject,
                    "textContent": content,
                })
                response.raise_for_status()
            except HTTPStatusError as error:
                logger.warning("Brevo rejected an alert email (HTTP %s)", error.response.status_code)
            except RequestError as error:
                logger.warning("Could not reach Brevo to send an alert email (%s)", type(error).__name__)


class EmailAlerts:
    """Best-effort email delivery off the MQTT network thread."""

    def __init__(self, config: BrevoConfig | SmtpConfig, engine: Engine) -> None:
        self.config = config
        self.engine = engine
        self._pending: Queue[WaterAlertTransition] = Queue(maxsize=100)
        self._stop = Event()
        self._worker = Thread(target=self._run, name="email-alerts", daemon=True)

    def start(self) -> None:
        self._worker.start()

    def stop(self) -> None:
        self._stop.set()
        self._worker.join(timeout=EMAIL_TIMEOUT)

    def enqueue(self, alert: WaterAlertTransition) -> None:
        try:
            self._pending.put_nowait(alert)
        except Full:
            logger.warning("Email alert queue full; alert for %s was not emailed", alert.device_id)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                alert = self._pending.get(timeout=0.25)
            except Empty:
                continue
            try:
                send_alert(self.config, self.engine, alert)
            except Exception as error:
                # Delivery errors may include credentials or addresses.
                logger.warning("Could not email alert for %s (%s)", alert.device_id, type(error).__name__)
