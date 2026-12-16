import socket
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app import mqtt
from app.core import config
from app.db import session
from app.services import chatbot, email_alerts

REGISTRATION_KEY = "test-registration-key-for-ngapsense"


@pytest.fixture(autouse=True)
def isolated_database_config(monkeypatch):
    engine_getter = session.get_engine
    for name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL", "CHATBOT_DATABASE_URL", "BREVO_API_KEY", "BREVO_SENDER_EMAIL"):
        monkeypatch.setattr(config, name, "")
    monkeypatch.setattr(config, "REGISTRATION_KEY", REGISTRATION_KEY)
    monkeypatch.setattr(config, "MQTT_HOST", "broker.emqx.io")
    monkeypatch.setattr(config, "MQTT_PORT", 1883)
    monkeypatch.setattr(config, "MQTT_TOPIC_ROOT", "ngapsense")
    client = Mock()
    client.publish.return_value.rc = mqtt.mqtt.MQTT_ERR_SUCCESS
    monkeypatch.setattr(mqtt.mqtt, "Client", Mock(return_value=client))
    monkeypatch.setattr(email_alerts, "Client", Mock(side_effect=AssertionError("Unexpected Brevo connection")))
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]
        monkeypatch.setattr(config, "DATABASE_URL", f"postgresql+psycopg://test@127.0.0.1:{port}/test?connect_timeout=2&sslmode=disable")
        yield
    for get_engine in (engine_getter, session.get_chatbot_engine):
        if get_engine.cache_info().currsize:
            get_engine().dispose()
        get_engine.cache_clear()


@pytest.fixture
def registration_key():
    return REGISTRATION_KEY


@pytest.fixture
def chatbot_inference(monkeypatch):
    monkeypatch.setattr(config, "LLM_BASE_URL", "https://inference.example.invalid/v1")
    monkeypatch.setattr(config, "LLM_API_KEY", "fixture-llm-key")
    monkeypatch.setattr(config, "LLM_MODEL", "fixture-model")
    monkeypatch.setattr(config, "CHATBOT_DATABASE_URL", "postgresql://ngapsense_chatbot@127.0.0.1/test")
    infer = Mock()
    original_client = chatbot.OpenAI

    def mock_client(**options):
        client = original_client(**options)

        def complete(**request):
            assert request["model"] == "fixture-model" and request["max_completion_tokens"] > 0
            return SimpleNamespace(choices=[SimpleNamespace(
                message=SimpleNamespace(content=infer(**request)),
            )])

        client.chat.completions.create = complete
        return client

    monkeypatch.setattr(chatbot, "OpenAI", mock_client)
    return infer
