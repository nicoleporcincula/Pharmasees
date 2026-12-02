
#include <Arduino.h>
#include "HX711.h"
#include <BLEDevice.h>
#include <BLEServer.h>
#include <BLEUtils.h>
#include <BLE2902.h>
#include <math.h>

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

HX711* scales[3] = { &scale1, &scale2, &scale3 };

// ========================================
// LED CONNECTIONS
// ========================================

const int ledPins[3][3] = {
  {13, 14, 16},
  {17, 18, 19},
  {21, 27, 32}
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
const float STABLE_RANGE = 1.50;

const unsigned long STABLE_TIME = 1500;

// ========================================
// BLE
// ========================================

#define BLE_DEVICE_NAME "PharmaSees_ESP32"

#define SERVICE_UUID \
"12345678-1234-1234-1234-123456789abc"

#define CHARACTERISTIC_UUID \
"beb5483e-36e1-4688-b7f5-ea07361b26a8"

BLECharacteristic *bleCharacteristic = nullptr;

bool bleConnected = false;

// ========================================
// WEIGHT TRACKING
// ========================================

float lastStableWeight[3] = {0, 0, 0};
float candidateWeight[3] = {0, 0, 0};

int detectedCount[3] = {0, 0, 0};

bool candidateActive[3] = {false, false, false};

unsigned long candidateStart[3] = {0, 0, 0};

// ========================================
// SERIAL DISPLAY
// ========================================

void displayCounts() {

  Serial.print("P1: ");
  Serial.print(detectedCount[0]);

  Serial.print(" | P2: ");
  Serial.print(detectedCount[1]);

  Serial.print(" | P3: ");
  Serial.println(detectedCount[2]);
}

// ========================================
// SEND PLATFORM READING THROUGH BLE
// ========================================

void sendPlatformReading(int platform, float weight, int count) {

  // PLATFORM IS 1, 2, OR 3

  String message = "WEIGHT:";
  message += String(platform);
  message += ":";
  message += String(weight, 2);
  message += ":";
  message += String(count);

  Serial.println();
  Serial.print("BLE WEIGHT MESSAGE: ");
  Serial.println(message);

  if (bleConnected && bleCharacteristic != nullptr) {

    bleCharacteristic->setValue(message.c_str());
    bleCharacteristic->notify();

    Serial.println("WEIGHT SENT TO FLASK.");
  }
  else {

    Serial.println("BLE CLIENT NOT CONNECTED.");
    Serial.println("WEIGHT NOT SENT.");
  }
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
  Serial.println("TARING... REMOVE ALL ITEMS.");

  delay(3000);

  scale1.tare(20);
  scale2.tare(20);
  scale3.tare(20);

  for (int i = 0; i < 3; i++) {

    lastStableWeight[i] = 0;
    candidateWeight[i] = 0;

    detectedCount[i] = 0;

    candidateActive[i] = false;
    candidateStart[i] = 0;
  }

  Serial.println("TARE COMPLETE.");

  displayCounts();
}

// ========================================
// BLE COMMAND HANDLER
// ========================================

void processCommand(String command) {

  command.trim();

  Serial.print("COMMAND RECEIVED: ");
  Serial.println(command);

  // TURN OFF ALL LEDS

  if (command == "ALL_OFF") {

    turnOffAllLEDs();
    return;
  }

  // TARE COMMAND

  if (command == "T" || command == "t") {

    tareAll();
    return;
  }

  // REQUEST:COMPARTMENT:COUNTER
  // LED ONLY

  if (command.startsWith("REQUEST:")) {

    int firstColon = command.indexOf(':');
    int secondColon = command.indexOf(':', firstColon + 1);

    if (secondColon == -1) {
      Serial.println("INVALID REQUEST COMMAND.");
      return;
    }

    int compartment = command.substring(
      firstColon + 1, secondColon
    ).toInt();

    int counter = command.substring(
      secondColon + 1
    ).toInt();

    if (counter < 1 || counter > 3 ||
        compartment < 1 || compartment > 3) {

      Serial.println("INVALID REQUEST.");
      return;
    }

    activateLED(counter, compartment);

    Serial.print("LED ACTIVATED - COUNTER ");
    Serial.println(counter);

    return;
  }

  // LED:COUNTER:COMPARTMENT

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

  // OFF:COUNTER:COMPARTMENT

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

  Serial.println("UNKNOWN COMMAND.");
}

// ========================================
// MANUAL LED TEST THROUGH SERIAL MONITOR
// ========================================

void processSerialLEDTest(String command) {

  command.trim();

  // TESTLED:COUNTER:COMPARTMENT
  // Example: TESTLED:1:1

  if (command.startsWith("TESTLED:")) {

    int firstColon = command.indexOf(':');
    int secondColon = command.indexOf(':', firstColon + 1);

    if (secondColon == -1) {
      Serial.println("INVALID TESTLED COMMAND.");
      return;
    }

    int counter = command.substring(
      firstColon + 1, secondColon
    ).toInt();

    int compartment = command.substring(
      secondColon + 1
    ).toInt();

    if (counter < 1 || counter > 3 ||
        compartment < 1 || compartment > 3) {

      Serial.println("INVALID COUNTER OR COMPARTMENT.");
      return;
    }

    activateLED(counter, compartment);

    Serial.print("MANUAL LED TEST: COUNTER ");
    Serial.print(counter);
    Serial.print(" - COMPARTMENT ");
    Serial.println(compartment);

    return;
  }

  // TESTALL
  // Turns on all 9 LEDs using the existing timer.

  if (command == "TESTALL") {

    for (int counter = 1; counter <= 3; counter++) {

      for (int compartment = 1; compartment <= 3; compartment++) {

        activateLED(counter, compartment);
      }
    }

    Serial.println("ALL 9 LEDS ACTIVATED.");
    Serial.println("THE EXISTING 30-SECOND TIMER APPLIES.");

    return;
  }

  // TESTOFF:COUNTER:COMPARTMENT
  // Example: TESTOFF:2:3

  if (command.startsWith("TESTOFF:")) {

    int firstColon = command.indexOf(':');
    int secondColon = command.indexOf(':', firstColon + 1);

    if (secondColon == -1) {
      Serial.println("INVALID TESTOFF COMMAND.");
      return;
    }

    int counter = command.substring(
      firstColon + 1, secondColon
    ).toInt();

    int compartment = command.substring(
      secondColon + 1
    ).toInt();

    deactivateLED(counter, compartment);

    Serial.println("LED TURNED OFF.");

    return;
  }

  // TESTOFFALL

  if (command == "TESTOFFALL") {

    turnOffAllLEDs();

    Serial.println("ALL LEDS TURNED OFF.");

    return;
  }

  Serial.println("UNKNOWN LED TEST COMMAND.");
}

// ========================================
// BLE CALLBACKS
// ========================================

class ServerCallbacks : public BLEServerCallbacks {

  void onConnect(BLEServer *server) override {

    bleConnected = true;

    Serial.println("BLE CLIENT CONNECTED.");
  }

  void onDisconnect(BLEServer *server) override {

    bleConnected = false;

    Serial.println("BLE CLIENT DISCONNECTED.");

    BLEDevice::startAdvertising();
  }
};

class CharacteristicCallbacks
  : public BLECharacteristicCallbacks {

  void onWrite(BLECharacteristic *characteristic) override {

    String command = characteristic->getValue().c_str();

    if (command.length() > 0) {

      processCommand(command);
    }
  }
};

// ========================================
// WEIGHT DETECTION
// ========================================

void processPlatform(int platform, float weight) {

  float difference =
    weight - lastStableWeight[platform];

  // IGNORE INSIGNIFICANT WEIGHT CHANGES

  if (fabsf(difference) < CHANGE_THRESHOLD) {

    candidateActive[platform] = false;
    return;
  }

  // BEGIN STABILITY MONITORING

  if (!candidateActive[platform]) {

    candidateWeight[platform] = weight;
    candidateStart[platform] = millis();

    candidateActive[platform] = true;
    return;
  }

  // RESTART STABILITY TIMER IF WEIGHT FLUCTUATES

  if (fabsf(weight - candidateWeight[platform]) > STABLE_RANGE) {

    candidateWeight[platform] = weight;
    candidateStart[platform] = millis();

    return;
  }

  // WAIT FOR STABLE READING

  if (millis() - candidateStart[platform] < STABLE_TIME) {
    return;
  }

  // CONFIRM FINAL WEIGHT DIFFERENCE

  float finalDifference =
    weight - lastStableWeight[platform];

  if (fabsf(finalDifference) < CHANGE_THRESHOLD) {

    candidateActive[platform] = false;
    return;
  }

  float weightBefore =
    lastStableWeight[platform];

  float weightAfter = weight;

  int quantityChange =
    roundf(finalDifference / COIN_WEIGHT);

  if (quantityChange == 0) {

    candidateActive[platform] = false;
    return;
  }

  // UPDATE STABLE BASELINE

  lastStableWeight[platform] = weightAfter;

  candidateActive[platform] = false;

  // UPDATE DETECTED QUANTITY IN ESP32 MEMORY

  int newCount =
    detectedCount[platform] + quantityChange;

  if (newCount < 0) {
    newCount = 0;
  }

  detectedCount[platform] = newCount;

  // ========================================
  // DISPLAY DETECTION
  // ========================================

  Serial.println();
  Serial.println("================================");

  Serial.print("WEIGHT CHANGE DETECTED - PLATFORM ");
  Serial.println(platform + 1);

  Serial.print("WEIGHT BEFORE: ");
  Serial.println(weightBefore, 2);

  Serial.print("WEIGHT AFTER: ");
  Serial.println(weightAfter, 2);

  Serial.print("WEIGHT DIFFERENCE: ");
  Serial.println(finalDifference, 2);

  if (quantityChange > 0) {

    Serial.print("ITEMS ADDED (DETECTED): ");
    Serial.println(quantityChange);
  }

  if (quantityChange < 0) {

    Serial.print("ITEMS REMOVED (DETECTED): ");
    Serial.println(abs(quantityChange));
  }

  Serial.print("CURRENT DETECTED COUNT: ");
  Serial.println(detectedCount[platform]);

  Serial.println("DATABASE MEDICINE STOCK NOT MODIFIED.");

  Serial.println("================================");

  displayCounts();

  // ========================================
  // SEND WEIGHT TO FLASK DATABASE
  // ========================================

  sendPlatformReading(
    platform + 1,
    weightAfter,
    detectedCount[platform]
  );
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
  Serial.println("3 LOAD CELLS + 9 LEDS + BLE");
  Serial.println("WEIGHT DETECTION + DATABASE READINGS");
  Serial.println("MEDICINE STOCK UPDATES DISABLED.");

  // INITIALIZE LEDS

  for (int c = 0; c < 3; c++) {

    for (int p = 0; p < 3; p++) {

      pinMode(ledPins[c][p], OUTPUT);

      digitalWrite(ledPins[c][p], LOW);
    }
  }

  // INITIALIZE LOAD CELLS

  scale1.begin(DT1, SCK1);
  scale2.begin(DT2, SCK2);
  scale3.begin(DT3, SCK3);

  scale1.set_scale(CAL1);
  scale2.set_scale(CAL2);
  scale3.set_scale(CAL3);

  delay(1000);

  tareAll();

  // INITIALIZE BLE

  BLEDevice::init(BLE_DEVICE_NAME);

  BLEServer *server = BLEDevice::createServer();

  server->setCallbacks(new ServerCallbacks());

  BLEService *service =
    server->createService(SERVICE_UUID);

  bleCharacteristic =
    service->createCharacteristic(
      CHARACTERISTIC_UUID,
      BLECharacteristic::PROPERTY_WRITE |
      BLECharacteristic::PROPERTY_NOTIFY
    );

  bleCharacteristic->setCallbacks(
    new CharacteristicCallbacks()
  );

  bleCharacteristic->addDescriptor(
    new BLE2902()
  );

  service->start();

  BLEAdvertising *advertising =
    BLEDevice::getAdvertising();

  advertising->addServiceUUID(SERVICE_UUID);

  advertising->setScanResponse(true);

  BLEDevice::startAdvertising();

  Serial.println("BLE INITIALIZED.");
  Serial.println("DEVICE: PharmaSees_ESP32");
  Serial.println("REFERENCE: 6.00 GRAMS PER UNIT");
  Serial.println("STOCK-IN AUTHORIZATION: REMOVED");
  Serial.println("WEIGHT NOTIFICATIONS: ENABLED");
  Serial.println("SYSTEM READY.");
}

// ========================================
// LOOP
// ========================================

void loop() {

  checkLEDTimers();
  
    if (Serial.available()) {

    String serialCommand = Serial.readStringUntil('\n');

    processSerialLEDTest(serialCommand);
  }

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
