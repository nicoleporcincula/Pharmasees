#include <Arduino.h>
#include <BLEDevice.h>
#include <BLEServer.h>
#include <BLEUtils.h>
#include <BLE2902.h>

#define DEVICE_NAME "PharmaSees_ESP32"

#define SERVICE_UUID "12345678-1234-1234-1234-123456789abc"
#define CHARACTERISTIC_UUID "beb5483e-36e1-4688-b7f5-ea07361b26a8"

const int ledPins[3][3] = {
  {13, 14, 16},
  {17, 18, 19},
  {21, 22, 23}
};

bool ledActive[3][3] = {false};
unsigned long ledStartTime[3][3] = {0};

const unsigned long LED_DURATION = 30000;

BLECharacteristic *pCharacteristic;

void turnOnLED(int compartment, int counter) {
  ledActive[compartment][counter] = true;
  ledStartTime[compartment][counter] = millis();
  digitalWrite(ledPins[compartment][counter], HIGH);
}

void turnOffLED(int compartment, int counter) {
  ledActive[compartment][counter] = false;
  digitalWrite(ledPins[compartment][counter], LOW);
}

void sendBLE(String message) {
  pCharacteristic->setValue(message.c_str());
  pCharacteristic->notify();
  Serial.println("BLE SENT: " + message);
}

void processCommand(String command) {
  command.trim();

  Serial.println("PROCESSING: " + command);

  int firstColon = command.indexOf(':');
  int secondColon = command.indexOf(':', firstColon + 1);

  if (firstColon < 0 || secondColon < 0) {
    Serial.println("INVALID COMMAND");
    return;
  }

  String action = command.substring(0, firstColon);

  int compartment = command.substring(firstColon + 1, secondColon).toInt();
  int counter = command.substring(secondColon + 1).toInt();

  if (compartment < 1 || compartment > 3 || counter < 1 || counter > 3) {
    sendBLE("ERROR:INVALID_REQUEST");
    return;
  }

  int c = compartment - 1;
  int k = counter - 1;

  if (action == "REQUEST") {
    turnOnLED(c, k);
    Serial.println("LED ACTIVATED");
    sendBLE("LED_ON:" + String(compartment) + ":" + String(counter));
  }
  else if (action == "OFF") {
    turnOffLED(c, k);
    Serial.println("LED DEACTIVATED");
    sendBLE("LED_OFF:" + String(compartment) + ":" + String(counter));
  }
  else if (action == "CANCEL") {
    turnOffLED(c, k);
    Serial.println("LED CANCELLED");
    sendBLE("LED_CANCELLED:" + String(compartment) + ":" + String(counter));
  }
  else {
    Serial.println("UNKNOWN COMMAND");
  }
}

class MyCallbacks : public BLECharacteristicCallbacks {
  void onWrite(BLECharacteristic *pChar) override {
    String command = pChar->getValue();
    Serial.println("BLE RECEIVED: " + command);
    processCommand(command);
  }
};

class MyServerCallbacks : public BLEServerCallbacks {
  void onDisconnect(BLEServer *pServer) override {
    BLEDevice::startAdvertising();
    Serial.println("BLE DISCONNECTED - ADVERTISING AGAIN");
  }
};

void setup() {
  Serial.begin(115200);

  for (int compartment = 0; compartment < 3; compartment++) {
    for (int counter = 0; counter < 3; counter++) {
      pinMode(ledPins[compartment][counter], OUTPUT);
      digitalWrite(ledPins[compartment][counter], LOW);
    }
  }

  BLEDevice::init(DEVICE_NAME);

  BLEServer *pServer = BLEDevice::createServer();
  pServer->setCallbacks(new MyServerCallbacks());

  BLEService *pService = pServer->createService(SERVICE_UUID);

  pCharacteristic = pService->createCharacteristic(
    CHARACTERISTIC_UUID,
    BLECharacteristic::PROPERTY_WRITE |
    BLECharacteristic::PROPERTY_WRITE_NR |
    BLECharacteristic::PROPERTY_NOTIFY
  );

  pCharacteristic->addDescriptor(new BLE2902());
  pCharacteristic->setCallbacks(new MyCallbacks());

  pService->start();

  BLEAdvertising *pAdvertising = BLEDevice::getAdvertising();
  pAdvertising->addServiceUUID(SERVICE_UUID);
  pAdvertising->setScanResponse(true);
  pAdvertising->start();

  Serial.println("PharmaSees LED Controller Ready");
}

void loop() {
  for (int compartment = 0; compartment < 3; compartment++) {
    for (int counter = 0; counter < 3; counter++) {
      if (ledActive[compartment][counter]) {
        if (millis() - ledStartTime[compartment][counter] >= LED_DURATION) {
          turnOffLED(compartment, counter);
          Serial.print("LED TIMEOUT: Compartment ");
          Serial.print(compartment + 1);
          Serial.print(" Counter ");
          Serial.println(counter + 1);
        }
      }
    }
  }

  delay(10);
}