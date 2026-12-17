"""Configuration shared by the backend and its command-line tools."""

import os
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[3] / ".env")

DEMO_PREFIX = "demo-esp32-"
ONLINE_WINDOW = timedelta(seconds=15)
DATABASE_URL = os.getenv("DATABASE_URL", "")
REGISTRATION_KEY = os.getenv("REGISTRATION_KEY", "")
MQTT_HOST = os.getenv("MQTT_HOST", "broker.emqx.io")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
MQTT_TOPIC_ROOT = os.getenv("MQTT_TOPIC_ROOT", "ngapsense")
BREVO_API_KEY = os.getenv("BREVO_API_KEY", "")
BREVO_SENDER_EMAIL = os.getenv("BREVO_SENDER_EMAIL", "")
CHATBOT_DATABASE_URL = os.getenv("CHATBOT_DATABASE_URL", "")
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "")
