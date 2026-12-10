#include <math.h>
#include <string.h>

#include "config.h"
#include "wifi_connection.h"
#include "mqtt_connection.h"
#include "sensor_health.h"
#include "water_sensor.h"
#include "rain_sensor.h"
#include "servo_control.h"

WiFiClient netClient;
PubSubClient mqttClient(netClient);

unsigned long lastSensorRead = 0;
unsigned long lastTelemetry = 0;
unsigned long lastHealth = 0;
// Store every read attempt, including failures.
float waterLevel = WATER_LEVEL_NO_ECHO;

void onMqttMessage(char *topic, uint8_t *payload, unsigned int length) {
  char message[128];
  unsigned int copyLength = length < sizeof(message) - 1
                                ? length
                                : sizeof(message) - 1;
  memcpy(message, payload, copyLength);
  message[copyLength] = '\0';

  Serial.print("MQTT command on ");
  Serial.print(topic);
  Serial.print(": ");
  Serial.println(message);

  // Acknowledge receipt of the command.
  if (!mqttClient.publish(TOPIC_CMD_ACK, "{\"result\":\"received\"}")) {
    Serial.println("MQTT command ACK publish failed");
  }
}

void setup() {
  Serial.begin(115200);
  delay(100);

  setupWaterSensor();
  setupRainSensor();
  setupServoControl();
  setupWiFi();
  netClient.setConnectionTimeout(MQTT_TCP_CONNECT_TIMEOUT_MS);
  setupMqtt(mqttClient, onMqttMessage);
}

void loop() {
  bool wasConnected = mqttClient.connected();
  bool wifiConnected = ensureWiFi();
  if (wifiConnected && ensureMqtt(mqttClient)) {
    mqttClient.loop();
  }

  bool mqttConnected = wifiConnected && mqttClient.connected();
  unsigned long now = millis();
  bool sensorDue = now - lastSensorRead >= SENSOR_INTERVAL_MS;
  bool telemetryDue = now - lastTelemetry >= TELEMETRY_INTERVAL_MS;
  bool healthDue = mqttConnected &&
                   (!wasConnected || now - lastHealth >= HEALTH_INTERVAL_MS);

  // Consume the slot even when disconnected, both readings are invalid, or
  // publish fails.
  if (telemetryDue) {
    lastTelemetry = now;
  }

  if (sensorDue) {
    lastSensorRead = now;
    waterLevel = readWaterLevel();
    recordWaterReading(waterLevel, millis());
  }

  if (sensorDue || (telemetryDue && mqttConnected) || healthDue) {
    float rainTotal;
    float rainRate;
    bool rainAvailable = readRainSensor(rainTotal, rainRate);
    now = millis();

    if (sensorDue) {
      if (rainAvailable) {
        Serial.print("Rain: ");
        Serial.print(rainTotal, 2);
        Serial.print(" mm (");
        Serial.print(rainRate, 2);
        Serial.println(" mm/h)");
      } else {
        Serial.println("Rain: sensor error (contact stuck LOW)");
      }

      if (waterLevel == WATER_LEVEL_NO_ECHO) {
        Serial.println("Water level: sensor error (no echo)");
      } else if (waterLevel == WATER_LEVEL_OUT_OF_RANGE) {
        Serial.println("Water level: sensor error (out of range)");
      } else {
        Serial.print("Water level: ");
        Serial.print(waterLevel, 2);
        Serial.println(" cm");
      }
    }

    if (healthDue) {
      lastHealth = now;
      const char *waterStatus = waterHealthStatus(now);
      const char *rainStatus = rainHealthStatus();
      if (publishHealth(mqttClient, waterStatus, rainStatus, WiFi.RSSI(), now)) {
        Serial.print("Health report sent (QoS 0): water=");
        Serial.print(waterStatus);
        Serial.print(", rain=");
        Serial.println(rainStatus);
      } else {
        Serial.println("Health report publish failed");
      }
    }

    if (telemetryDue && mqttConnected) {
      bool waterAvailable = isfinite(waterLevel) && waterLevel >= 0.0f;
      if (!waterAvailable && !rainAvailable) {
        Serial.println("Telemetry skipped: no valid measurements");
      } else if (publishTelemetry(mqttClient, waterLevel, waterAvailable,
                                  rainTotal, rainRate, rainAvailable, WiFi.RSSI(),
                                  now)) {
        Serial.println("Telemetry sent (QoS 0)");
      } else {
        Serial.println("Telemetry publish failed");
      }
    }
  }

  delay(10);
}
