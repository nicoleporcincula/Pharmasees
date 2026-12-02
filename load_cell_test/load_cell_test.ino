
#include <Arduino.h>
#include "HX711.h"

// ========================================
// LOAD CELL CONNECTIONS
// ========================================

#define DT1 22
#define SCK1 23

#define DT2 34
#define SCK2 25

#define DT3 35
#define SCK3 26

HX711 scale1;
HX711 scale2;
HX711 scale3;

// ========================================
// LED CONNECTIONS
// ========================================

const int ledPins[3][3] = {
  {13, 14, 16},   // Counter 1
  {17, 18, 19},   // Counter 2
  {21, 27, 32}    // Counter 3
};

bool ledActive[3][3] = {false};
unsigned long ledStartTime[3][3] = {0};

const unsigned long LED_DURATION = 30000;

// ========================================
// CALIBRATION
// ========================================

float CAL1 = 790.67;
float CAL2 = 790.67;
float CAL3 = 790.67;

const float COIN_WEIGHT = 6.00;

// ========================================
// DETECTION SETTINGS
// ========================================

const float CHANGE_THRESHOLD = 3.00;
const float STABLE_RANGE = 0.50;

const unsigned long STABLE_TIME = 2000;

// ========================================
// TRACKING VARIABLES
// ========================================

float lastStableWeight[3] = {0, 0, 0};
float candidateWeight[3] = {0, 0, 0};

int coinCount[3] = {0, 0, 0};

bool candidateActive[3] = {false, false, false};

unsigned long candidateStart[3] = {0, 0, 0};

// ========================================
// SERIAL DISPLAY
// ========================================

void displayCounts() {

  Serial.print("P1: ");
  Serial.print(coinCount[0]);

  Serial.print(" | P2: ");
  Serial.print(coinCount[1]);

  Serial.print(" | P3: ");
  Serial.println(coinCount[2]);
}

// ========================================
// LED FUNCTIONS
// ========================================

void activateLED(int counter, int compartment) {

  int c = counter - 1;
  int p = compartment - 1;

  if (c < 0 || c >= 3 || p < 0 || p >= 3) {
    Serial.println("INVALID LED.");
    return;
  }

  digitalWrite(ledPins[c][p], HIGH);

  ledActive[c][p] = true;
  ledStartTime[c][p] = millis();
}

void deactivateLED(int counter, int compartment) {

  int c = counter - 1;
  int p = compartment - 1;

  if (c < 0 || c >= 3 || p < 0 || p >= 3) {
    Serial.println("INVALID LED.");
    return;
  }

  digitalWrite(ledPins[c][p], LOW);

  ledActive[c][p] = false;
}

void turnOffAllLEDs() {

  for (int c = 0; c < 3; c++) {

    for (int p = 0; p < 3; p++) {

      digitalWrite(ledPins[c][p], LOW);
      ledActive[c][p] = false;
    }
  }
}

void checkLEDTimers() {

  for (int c = 0; c < 3; c++) {

    for (int p = 0; p < 3; p++) {

      if (ledActive[c][p] &&
          millis() - ledStartTime[c][p] >= LED_DURATION) {

        digitalWrite(ledPins[c][p], LOW);
        ledActive[c][p] = false;
      }
    }
  }
}

// ========================================
// TARE
// ========================================

void tareAll() {

  Serial.println();
  Serial.println("TARING... REMOVE ALL COINS.");

  delay(3000);

  scale1.tare(20);
  scale2.tare(20);
  scale3.tare(20);

  for (int i = 0; i < 3; i++) {

    lastStableWeight[i] = 0;
    candidateWeight[i] = 0;

    coinCount[i] = 0;

    candidateActive[i] = false;
  }

  Serial.println("TARE COMPLETE.");

  displayCounts();
}

// ========================================
// SERIAL COMMANDS
// ========================================

void processSerialCommand() {

  if (!Serial.available()) {
    return;
  }

  String command = Serial.readStringUntil('\n');
  command.trim();

  if (command == "T" || command == "t") {

    tareAll();
    return;
  }

  if (command == "ALL_OFF") {

    turnOffAllLEDs();
    return;
  }

  if (command.startsWith("LED:")) {

    int firstColon = command.indexOf(':');
    int secondColon = command.indexOf(':', firstColon + 1);

    if (secondColon == -1) {
      return;
    }

    int counter = command.substring(
      firstColon + 1, secondColon
    ).toInt();

    int compartment = command.substring(
      secondColon + 1
    ).toInt();

    activateLED(counter, compartment);
    return;
  }

  if (command.startsWith("OFF:")) {

    int firstColon = command.indexOf(':');
    int secondColon = command.indexOf(':', firstColon + 1);

    if (secondColon == -1) {
      return;
    }

    int counter = command.substring(
      firstColon + 1, secondColon
    ).toInt();

    int compartment = command.substring(
      secondColon + 1
    ).toInt();

    deactivateLED(counter, compartment);
    return;
  }
}

// ========================================
// INSERTION / REMOVAL DETECTION
// ========================================

void processPlatform(int platform, float weight) {

  float difference =
    weight - lastStableWeight[platform];

  // No significant weight change
  if (fabsf(difference) < CHANGE_THRESHOLD) {

    candidateActive[platform] = false;
    return;
  }

  // Begin stability monitoring
  if (!candidateActive[platform]) {

    candidateWeight[platform] = weight;
    candidateStart[platform] = millis();

    candidateActive[platform] = true;
    return;
  }

  // Check whether reading remains near
  // the candidate weight
  if (fabsf(weight - candidateWeight[platform])
      <= STABLE_RANGE) {

    // Wait until stable for 2 seconds
    if (millis() - candidateStart[platform]
        >= STABLE_TIME) {

      float finalDifference =
        weight - lastStableWeight[platform];

      if (fabsf(finalDifference) >= CHANGE_THRESHOLD) {

        int quantityChange =
          roundf(finalDifference / COIN_WEIGHT);

        // Ignore changes smaller than one
        // estimated coin
        if (quantityChange != 0) {

          int newCount =
            coinCount[platform] + quantityChange;

          // Prevent negative count
          if (newCount < 0) {
            newCount = 0;
          }

          coinCount[platform] = newCount;

          // Update reference weight
          lastStableWeight[platform] = weight;

          // Print only when count changes
          displayCounts();
        }
        else {

          // Update baseline for small changes
          lastStableWeight[platform] = weight;
        }
      }

      candidateActive[platform] = false;
    }

  }
  else {

    // Reading fluctuated beyond stable range.
    // Restart stability monitoring.
    candidateWeight[platform] = weight;
    candidateStart[platform] = millis();
  }
}

// ========================================
// SETUP
// ========================================

void setup() {

  Serial.begin(115200);
  Serial.setTimeout(50);

  delay(1000);

  Serial.println();
  Serial.println("PHARMASEES");
  Serial.println("3 LOAD CELLS + 9 LEDS");

  // Initialize LEDs
  for (int c = 0; c < 3; c++) {

    for (int p = 0; p < 3; p++) {

      pinMode(ledPins[c][p], OUTPUT);

      digitalWrite(ledPins[c][p], LOW);
    }
  }

  // Initialize load cells
  scale1.begin(DT1, SCK1);
  scale2.begin(DT2, SCK2);
  scale3.begin(DT3, SCK3);

  scale1.set_scale(CAL1);
  scale2.set_scale(CAL2);
  scale3.set_scale(CAL3);

  delay(1000);

  tareAll();

  Serial.println("SYSTEM READY.");
}

// ========================================
// LOOP
// ========================================

void loop() {

  processSerialCommand();

  checkLEDTimers();

  float weight1 = 0;
  float weight2 = 0;
  float weight3 = 0;

  if (scale1.is_ready()) {
    weight1 = scale1.get_units(5);
  }

  if (scale2.is_ready()) {
    weight2 = scale2.get_units(5);
  }

  if (scale3.is_ready()) {
    weight3 = scale3.get_units(5);
  }

  processPlatform(0, weight1);
  processPlatform(1, weight2);
  processPlatform(2, weight3);

  delay(500);
}
