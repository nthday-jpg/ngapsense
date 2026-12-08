import pytest

from app.core import config


def test_process_environment_takes_priority(monkeypatch):
    config.ENV_FILE.write_text(
        "DATABASE_URL=postgresql+psycopg://file:password@localhost/file_db\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://env:password@localhost/env_db")
    assert config.get_database_url().database == "env_db"


def test_root_env_is_loaded_without_changing_process_environment(monkeypatch):
    monkeypatch.delenv("DATABASE_URL")
    config.ENV_FILE.write_text(
        "DATABASE_URL=postgresql+psycopg://file:p%40ss@localhost:5433/file_db\n",
        encoding="utf-8",
    )
    url = config.get_database_url()
    assert (url.database, url.port, url.password) == ("file_db", 5433, "p@ss")
    assert "DATABASE_URL" not in config.os.environ


def test_missing_configuration_has_clear_error(monkeypatch):
    monkeypatch.delenv("DATABASE_URL")
    with pytest.raises(RuntimeError, match="DATABASE_URL is required"):
        config.get_database_url()


@pytest.mark.parametrize(
    "value",
    [
        "",
        "   ",
        "unit-test-secret",
        "postgresql+psycopg://test:unit-test-secret@localhost:bad/test",
        "postgresql+psycopg://test:unit-test-secret@localhost:65536/test",
        "postgresql+psycopg://test:unit-test-secret@/test",
        "postgresql+psycopg://test:unit-test-secret@localhost",
        "sqlite:///unit-test-secret",
        "postgresql://test:unit-test-secret@localhost/test",
    ],
)
def test_invalid_configuration_does_not_expose_url(monkeypatch, value):
    monkeypatch.setenv("DATABASE_URL", value)
    with pytest.raises(RuntimeError, match="DATABASE_URL") as error:
        config.get_database_url()
    assert "unit-test-secret" not in str(error.value)


def test_empty_environment_does_not_fall_back_to_file(monkeypatch):
    config.ENV_FILE.write_text(
        "DATABASE_URL=postgresql+psycopg://file:password@localhost/file_db\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("DATABASE_URL", "")
    with pytest.raises(RuntimeError, match="DATABASE_URL is required"):
        config.get_database_url()


def test_mqtt_disabled_ignores_unused_broker_settings(monkeypatch):
    monkeypatch.setenv("MQTT_PORT", "bad")
    assert config.get_mqtt_config() == config.MqttConfig()


def test_mqtt_configuration_precedence_and_multiple_devices(monkeypatch):
    config.ENV_FILE.write_text(
        "MQTT_ENABLED=true\nMQTT_HOST=file-broker\nMQTT_PORT=8883\nMQTT_TLS=true\n"
        "MQTT_USERNAME=user\nMQTT_PASSWORD=private-password\nMQTT_TOPIC_ROOT=lab/ngapsense\n"
        "MQTT_ALLOWED_DEVICE_IDS=esp32-01, esp32-02, esp32-01\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("MQTT_ENABLED")
    monkeypatch.setenv("MQTT_HOST", "env-broker")
    settings = config.get_mqtt_config()
    assert settings.enabled and settings.tls
    assert (settings.host, settings.port, settings.topic_root) == ("env-broker", 8883, "lab/ngapsense")
    assert settings.allowed_device_ids == {"esp32-01", "esp32-02"}
    assert (settings.username, settings.password) == ("user", "private-password")
    assert "private-password" not in repr(settings)


@pytest.mark.parametrize(("name", "value", "field"), [
    ("MQTT_ENABLED", "maybe", "MQTT_ENABLED"),
    ("MQTT_HOST", "", "MQTT_HOST"),
    ("MQTT_HOST", "mqtt://private-password@broker:1883", "MQTT_HOST"),
    ("MQTT_PORT", "65536", "MQTT_PORT"),
    ("MQTT_TLS", "maybe", "MQTT_TLS"),
    ("MQTT_TOPIC_ROOT", "ngapsense/#", "MQTT_TOPIC_ROOT"),
    ("MQTT_ALLOWED_DEVICE_IDS", "", "MQTT_ALLOWED_DEVICE_IDS"),
    ("MQTT_ALLOWED_DEVICE_IDS", "esp32-01,+", "MQTT_ALLOWED_DEVICE_IDS"),
    ("MQTT_ALLOWED_DEVICE_IDS", "esp32-01,", "MQTT_ALLOWED_DEVICE_IDS"),
    ("MQTT_PASSWORD", "private-password", "MQTT_USERNAME"),
])
def test_mqtt_invalid_configuration_has_safe_errors(monkeypatch, name, value, field):
    monkeypatch.setenv("MQTT_ENABLED", "true")
    monkeypatch.setenv("MQTT_HOST", "broker")
    monkeypatch.setenv("MQTT_ALLOWED_DEVICE_IDS", "esp32-01")
    monkeypatch.setenv(name, value)
    with pytest.raises(RuntimeError, match=field) as error:
        config.get_mqtt_config()
    assert "private-password" not in str(error.value)
