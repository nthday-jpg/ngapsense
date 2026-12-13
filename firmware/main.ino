#include <string.h>

#include "config.h"
#include "wifi_connection.h"
#include "mqtt_connection.h"
#include "water_sensor.h"
#include "rain_sensor.h"
#include "servo_control.h"
#include "led_control.h"
#include "buzzer_control.h"
#include "mqtt_commands.h"

WiFiClient netClient;
PubSubClient mqttClient(netClient);

unsigned long lastSensorRead = 0;
unsigned long lastTelemetry = 0;
unsigned long lastHeartbeat = 0;
float waterLevel = WATER_LEVEL_UNAVAILABLE;
bool bootPending = true;

void onMqttMessage(char *topic, uint8_t *payload, unsigned int length) {
  if (strcmp(topic, TOPIC_CMD) == 0) {
    handleMqttCommand(mqttClient, payload, length);
  }
}

void setup() {
  Serial.begin(115200);
  delay(100);

  setupWaterSensor();
  setupRainSensor();
  setupServoControl();
  setupLed();
  setupBuzzer();
  setupWiFi();
  netClient.setConnectionTimeout(MQTT_TCP_CONNECT_TIMEOUT_MS);
  setupMqtt(mqttClient, onMqttMessage);
}

void loop() {
  publishBuzzerAckIfFinished(mqttClient);
  bool wasConnected = mqttClient.connected();
  bool wifiConnected = ensureWiFi();
  if (wifiConnected && ensureMqtt(mqttClient)) {
    mqttClient.loop();
  }

  bool mqttConnected = wifiConnected && mqttClient.connected();
  unsigned long now = millis();
  updateLed(now);
  updateBuzzer(now);
  if (mqttConnected && !wasConnected) {
    lastHeartbeat = now;  // The retained announcement was just sent.
  }
  if (mqttConnected && now - lastHeartbeat >= HEARTBEAT_INTERVAL_MS) {
    lastHeartbeat = now;
    if (!mqttClient.publish(TOPIC_STATUS, ONLINE_STATUS, true)) {
      Serial.println("MQTT heartbeat publish failed");
    }
  }

  if (now - lastSensorRead >= SENSOR_INTERVAL_MS) {
    lastSensorRead = now;
    waterLevel = readWaterLevel();
  }

  if (now - lastTelemetry >= TELEMETRY_INTERVAL_MS) {
    lastTelemetry = now;
    if (mqttConnected) {
      float rainTotal;
      float rainRate;
      readRainSensor(rainTotal, rainRate);
      nlohmann::json telemetry = {
          {"water_level", waterLevel == WATER_LEVEL_UNAVAILABLE
                              ? nlohmann::json(nullptr)
                              : nlohmann::json(waterLevel)},
          {"rain_mm", rainTotal},
          {"rain_rate", rainRate},
          {"rssi", WiFi.RSSI()},
          {"uptime_ms", millis()},
      };
      const bool reportsBoot = bootPending && waterLevel != WATER_LEVEL_UNAVAILABLE;
      if (reportsBoot) {
        telemetry["boot"] = true;
      }
      const std::string payload = telemetry.dump();
      if (mqttClient.publish(TOPIC_TELEMETRY, payload.c_str(), false)) {
        if (reportsBoot) {
          bootPending = false;
        }
        Serial.printf("MQTT telemetry sent: %s\n", payload.c_str());
      } else {
        Serial.println("Telemetry publish failed");
      }
    }
  }

  delay(10);
}
