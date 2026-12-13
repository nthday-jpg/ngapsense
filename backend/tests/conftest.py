import smtplib
import socket
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from openai import omit

from app import mqtt
from app.core import config
from app.core.auth import create_access_token
from app.db import session
from app.services import chatbot

JWT_SECRET = "test-jwt-secret-for-ngapsense-automated-local-tests-and-fixtures-only"
REGISTRATION_KEY = "test-registration-key-for-ngapsense"


@pytest.fixture(autouse=True)
def isolated_database_config(monkeypatch, tmp_path):
    engine_getter = session.get_engine
    # Tests never use a developer's real .env or database credentials.
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setenv("JWT_SECRET", JWT_SECRET)
    monkeypatch.setenv("REGISTRATION_KEY", REGISTRATION_KEY)
    for name in tuple(config.os.environ):
        if name.startswith(("MQTT_", "SMTP_", "LLM_", "CHATBOT_")):
            monkeypatch.delenv(name)
    client = Mock()
    client.loop_start.return_value = mqtt.mqtt.MQTT_ERR_SUCCESS
    client.socket.return_value = None
    monkeypatch.setattr(mqtt.mqtt, "Client", Mock(return_value=client))
    monkeypatch.setattr(smtplib, "SMTP", Mock(side_effect=AssertionError("Unexpected SMTP connection")))
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]
        monkeypatch.setenv("DATABASE_URL", f"postgresql+psycopg://test:unit-test-secret@127.0.0.1:{port}/test")
        try:
            yield
        finally:
            if engine_getter.cache_info().currsize:
                engine_getter().dispose()
            engine_getter.cache_clear()


@pytest.fixture
def admin_headers():
    return {"Authorization": f"Bearer {create_access_token(1, JWT_SECRET)}"}


@pytest.fixture
def registration_key():
    return REGISTRATION_KEY


@pytest.fixture
def chatbot_inference(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://inference.example.invalid/v1")
    monkeypatch.setenv("LLM_API_KEY", "fixture-llm-key")
    monkeypatch.setenv("LLM_MODEL", "fixture-model")
    monkeypatch.setenv("CHATBOT_DATABASE_URL", "postgresql+psycopg://ngapsense_chatbot@127.0.0.1/test")
    infer = Mock()
    original_client = chatbot.OpenAI

    def mock_client(**options):
        assert options["timeout"] == 10 and options["max_retries"] == 0
        assert options["http_client"].follow_redirects is False
        client = original_client(**options)

        def complete(**request):
            expected_temperature = omit if config.os.environ.get("LLM_TEMPERATURE_ZERO") == "false" else 0
            assert request["temperature"] == expected_temperature and request["stream"] is False
            assert request["model"] == "fixture-model" and request["max_completion_tokens"] > 0
            content = infer(**request)
            return SimpleNamespace(choices=[SimpleNamespace(
                finish_reason="stop", message=SimpleNamespace(content=content),
            )])

        client.chat.completions.create = complete
        return client

    monkeypatch.setattr(chatbot, "OpenAI", mock_client)
    return infer
