"""Print telemetry and status for one device without running FastAPI."""

import os
from uuid import uuid4

import paho.mqtt.client as mqtt
from dotenv import dotenv_values

from app.core.config import ENV_FILE, MQTT_DEVICE_ID_MAX_LENGTH, MQTT_TOPIC_SEGMENT, get_mqtt_config


def on_connect(client, _userdata, _flags, reason_code, _properties):
    if reason_code != 0:
        print(f"MQTT connection failed: {reason_code}")
        return
    result, _ = client.subscribe(client.user_data_get())
    if result != mqtt.MQTT_ERR_SUCCESS:
        print(f"MQTT subscribe request failed: {result}")


def on_subscribe(_client, _userdata, _mid, reason_codes, _properties):
    print("MQTT SUBACK:", ", ".join(map(str, reason_codes)))


def on_message(_client, _userdata, message):
    print(f"[{message.topic}, retained={message.retain}] {message.payload.decode('utf-8', errors='replace')}")


def main():
    config = get_mqtt_config()
    device_id = os.getenv("MQTT_DEVICE_ID")
    if device_id is None:
        device_id = dotenv_values(ENV_FILE).get("MQTT_DEVICE_ID") or "esp32-01-7f3a9c"
    if len(device_id) > MQTT_DEVICE_ID_MAX_LENGTH or device_id in {".", ".."} or not MQTT_TOPIC_SEGMENT.fullmatch(device_id):
        raise SystemExit("Set a single valid MQTT_DEVICE_ID.")
    prefix = f"{config.topic_root}/{device_id}"
    topics = [(f"{prefix}/telemetry", 0), (f"{prefix}/status", 1)]
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"ngapsense-debug-{uuid4().hex}", userdata=topics)
    if config.username is not None:
        client.username_pw_set(config.username, config.password)
    if config.tls:
        client.tls_set()
    client.on_connect = on_connect
    client.on_subscribe = on_subscribe
    client.on_message = on_message
    client.connect(config.host, config.port, keepalive=60)
    try:
        client.loop_forever()
    except KeyboardInterrupt:
        pass
    finally:
        client.disconnect()


if __name__ == "__main__":
    main()
