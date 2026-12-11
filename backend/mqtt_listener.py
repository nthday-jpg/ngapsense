"""Print telemetry and status for one device without running FastAPI."""

import os
from pathlib import Path
from uuid import uuid4

import paho.mqtt.client as mqtt
from dotenv import load_dotenv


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
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    root = os.getenv("MQTT_TOPIC_ROOT", "ngapsense")
    device_id = os.getenv("MQTT_DEVICE_ID", "esp32-01-7f3a9c")
    if not root or not device_id or any(char in f"{root}/{device_id}" for char in "+#\0") or "/" in device_id:
        raise SystemExit("Set a valid MQTT_TOPIC_ROOT and a single MQTT_DEVICE_ID.")
    topics = [(f"{root}/{device_id}/telemetry", 0), (f"{root}/{device_id}/status", 1)]
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"ngapsense-debug-{uuid4().hex}", userdata=topics)
    username = os.getenv("MQTT_USERNAME")
    if username:
        client.username_pw_set(username, os.getenv("MQTT_PASSWORD") or None)
    if os.getenv("MQTT_TLS", "false").lower() == "true":
        client.tls_set()
    client.on_connect = on_connect
    client.on_subscribe = on_subscribe
    client.on_message = on_message
    client.connect(os.getenv("MQTT_HOST", "broker.emqx.io"), int(os.getenv("MQTT_PORT", "1883")), keepalive=60)
    try:
        client.loop_forever()
    except KeyboardInterrupt:
        pass
    finally:
        client.disconnect()


if __name__ == "__main__":
    main()
