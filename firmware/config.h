#ifndef CONFIG_H
#define CONFIG_H

// WiFi configuration for the Wokwi simulator.
// For real hardware, replace these with your own network credentials.
#define WIFI_SSID "Wokwi-GUEST"
#define WIFI_PASSWORD ""
#define WIFI_CHANNEL 6  // Wokwi-GUEST runs on channel 6; use 0 for a real AP
#define WIFI_RETRY_INTERVAL_MS 10000UL

// Public EMQX test broker (no authentication).
// Do NOT send private or sensitive data through this broker.
#define MQTT_HOST "broker.emqx.io"
#define MQTT_PORT 1883
#define MQTT_RETRY_INTERVAL_MS 5000UL
#define MQTT_TCP_CONNECT_TIMEOUT_MS 1500UL
#define MQTT_SOCKET_TIMEOUT_S 2
#define MQTT_PACKET_BUFFER_SIZE 512

// Change this to a unique value. Topics on a public broker are visible to
// everyone, so a unique device ID avoids collisions with other projects.
#define DEVICE_ID "esp32-01-7f3a9c"

#define TOPIC_ROOT      "ngapsense"
#define TOPIC_TELEMETRY TOPIC_ROOT "/" DEVICE_ID "/telemetry"
#define TOPIC_STATUS    TOPIC_ROOT "/" DEVICE_ID "/status"
#define TOPIC_CMD       TOPIC_ROOT "/" DEVICE_ID "/cmd"
#define TOPIC_CMD_ACK   TOPIC_ROOT "/" DEVICE_ID "/cmd/ack"

#define SENSOR_INTERVAL_MS 1000UL
#define TELEMETRY_INTERVAL_MS 5000UL
#define HEARTBEAT_INTERVAL_MS 30000UL

#define SERVO_PIN 25
#define SERVO_BUTTON_PIN 26
#define SERVO_CLOSED_ANGLE 0
#define SERVO_OPEN_ANGLE 180
#define SERVO_BUTTON_DEBOUNCE_MS 30UL

#define ALERT_LED_PIN 32
#define LED_BLINK_INTERVAL_MS 500UL
#define BUZZER_PIN 27
#define BUZZER_FREQUENCY_HZ 2000
#define BUZZER_DURATION_MS 500UL
#define BUZZER_PERIOD_MS 5000UL
// Use the ESP32's second LEDC channel group, separate from the servo.
#define BUZZER_PWM_CHANNEL 8
#define BUZZER_PWM_RESOLUTION_BITS 8

#endif
