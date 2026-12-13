#ifndef WATER_SENSOR_H
#define WATER_SENSOR_H

#include <Arduino.h>

#define TRIG_PIN 5
#define ECHO_PIN 18

// Distance from the sensor (mounted at the top of the tank) to the bottom, in cm.
const float TOTAL_HEIGHT = 100.0;
// Speed of sound in air at ~20 C, in cm/us.
const float SOUND_SPEED_CM_PER_US = 0.0343;
const unsigned long ECHO_TIMEOUT_US = 30000UL;

// HC-SR04 usable measuring range. Readings outside it are treated as failures,
// not as valid water levels.
const float MIN_VALID_DISTANCE_CM = 2.0;
const float MAX_VALID_DISTANCE_CM = 400.0;

const float WATER_LEVEL_UNAVAILABLE = -1.0f;

inline void setupWaterSensor() {
  pinMode(TRIG_PIN, OUTPUT);
  pinMode(ECHO_PIN, INPUT);
  digitalWrite(TRIG_PIN, LOW);
}

// Returns the water level above the bottom of the tank, in cm.
inline float readWaterLevel() {
  digitalWrite(TRIG_PIN, LOW);
  delayMicroseconds(2);
  digitalWrite(TRIG_PIN, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);

  unsigned long duration = pulseIn(ECHO_PIN, HIGH, ECHO_TIMEOUT_US);
  float distance = (duration * SOUND_SPEED_CM_PER_US) / 2.0;
  if (distance < MIN_VALID_DISTANCE_CM || distance > MAX_VALID_DISTANCE_CM) {
    return WATER_LEVEL_UNAVAILABLE;
  }

  return max(0.0f, TOTAL_HEIGHT - distance);
}

#endif
