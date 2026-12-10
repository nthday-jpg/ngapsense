import logging
import smtplib
import ssl
from email.message import EmailMessage
from queue import Empty, Full, Queue
from threading import Event, Thread

from app.core.config import SmtpConfig
from app.services.water_alerts import WaterThresholdCrossing

logger = logging.getLogger(__name__)
SMTP_TIMEOUT = 5


def send_alert(config: SmtpConfig, alert: WaterThresholdCrossing) -> None:
    message = EmailMessage()
    message["Subject"] = "NgậpSense: Mực nước vượt ngưỡng"
    message["From"] = config.sender
    message["To"] = config.recipient
    message.set_content(
        f"Trạm: {alert.device_id}\n"
        f"Mực nước: {alert.water_level_cm:g} cm\n"
        f"Ngưỡng cảnh báo: {alert.threshold_cm:g} cm\n"
        f"Thời điểm nhận số đo (UTC): {alert.timestamp.isoformat()}\n"
    )
    tls = ssl.create_default_context()
    if config.security == "ssl":
        connection = smtplib.SMTP_SSL(config.host, config.port, timeout=SMTP_TIMEOUT, context=tls)
    else:
        connection = smtplib.SMTP(config.host, config.port, timeout=SMTP_TIMEOUT)
    with connection as smtp:
        if config.security == "starttls":
            smtp.starttls(context=tls)
        if config.username is not None:
            smtp.login(config.username, config.password)
        smtp.send_message(message)


class EmailAlerts:
    """Best-effort SMTP delivery off the MQTT network thread."""

    def __init__(self, config: SmtpConfig) -> None:
        self.config = config
        self._pending: Queue[WaterThresholdCrossing] = Queue(maxsize=100)
        self._stop = Event()
        self._worker = Thread(target=self._run, name="smtp-alerts", daemon=True)

    def start(self) -> None:
        self._worker.start()

    def stop(self) -> None:
        self._stop.set()
        self._worker.join(timeout=SMTP_TIMEOUT)

    def enqueue(self, alert: WaterThresholdCrossing) -> None:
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
                send_alert(self.config, alert)
            except (OSError, ValueError) as error:
                # SMTP replies and errors may include credentials or addresses.
                logger.warning("Could not email alert for %s (%s)", alert.device_id, type(error).__name__)
