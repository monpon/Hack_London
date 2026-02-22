/*
  Arduino Uno - Quiz Game Controller
  Receives MQTT messages to control:
  - Servo motor (camera rotation) on pin 5
  - LEDs:
    * Yellow (pins 6,7): blinking in lock_in state
    * Red (pins 13,12): stable if wrong answer
    * Green (pins 10,11): stable if correct, blinking when finished
    * White (pins 8,9): stable in question, blinking in options
  
  MQTT Topic: arduino/state
  Message format (JSON):
  {
    "servo_angle": 0-180,
    "leds": {
      "6": "blinking|stable|off",
      "7": "blinking|stable|off",
      "8": "blinking|stable|off",
      "9": "blinking|stable|off",
      "10": "blinking|stable|off",
      "11": "blinking|stable|off",
      "12": "blinking|stable|off",
      "13": "blinking|stable|off"
    },
    "state": "question|options|lock_in|result|finished"
  }
*/

#include <WiFi.h>
#include <PubSubClient.h>
#include <Servo.h>
#include <ArduinoJson.h>

// WiFi credentials (update these)
const char* ssid = "YOUR_WIFI_SSID";
const char* password = "YOUR_WIFI_PASSWORD";

// MQTT broker
const char* mqtt_server = "broker.hivemq.com";
const int mqtt_port = 1883;
const char* mqtt_topic = "arduino/state";

WiFiClient espClient;
PubSubClient client(espClient);
Servo servo;

// LED pins
const int LED_YELLOW_1 = 6;
const int LED_YELLOW_2 = 7;
const int LED_WHITE_1 = 8;
const int LED_WHITE_2 = 9;
const int LED_GREEN_1 = 10;
const int LED_GREEN_2 = 11;
const int LED_RED_1 = 12;
const int LED_RED_2 = 13;
const int SERVO_PIN = 5;

// LED state tracking
unsigned long lastBlinkTime = 0;
bool blinkState = false;
const unsigned long BLINK_INTERVAL = 500; // 500ms for blinking

// Current LED states
String ledStates[14] = {"off"}; // Index = pin number

void setup() {
  Serial.begin(115200);
  
  // Initialize pins
  pinMode(LED_YELLOW_1, OUTPUT);
  pinMode(LED_YELLOW_2, OUTPUT);
  pinMode(LED_WHITE_1, OUTPUT);
  pinMode(LED_WHITE_2, OUTPUT);
  pinMode(LED_GREEN_1, OUTPUT);
  pinMode(LED_GREEN_2, OUTPUT);
  pinMode(LED_RED_1, OUTPUT);
  pinMode(LED_RED_2, OUTPUT);
  
  servo.attach(SERVO_PIN);
  servo.write(0);
  
  // Connect WiFi
  WiFi.begin(ssid, password);
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
  }
  Serial.println("\nWiFi connected");
  
  // Connect MQTT
  client.setServer(mqtt_server, mqtt_port);
  client.setCallback(mqttCallback);
  reconnectMQTT();
}

void loop() {
  if (!client.connected()) {
    reconnectMQTT();
  }
  client.loop();
  
  // Handle blinking LEDs
  unsigned long now = millis();
  if (now - lastBlinkTime >= BLINK_INTERVAL) {
    lastBlinkTime = now;
    blinkState = !blinkState;
    updateLEDs();
  }
}

void reconnectMQTT() {
  while (!client.connected()) {
    Serial.print("Connecting to MQTT...");
    if (client.connect("ArduinoQuizController")) {
      Serial.println("connected");
      client.subscribe(mqtt_topic);
    } else {
      Serial.print("failed, rc=");
      Serial.print(client.state());
      Serial.println(" retrying in 5 seconds");
      delay(5000);
    }
  }
}

void mqttCallback(char* topic, byte* payload, unsigned int length) {
  payload[length] = '\0';
  String message = String((char*)payload);
  Serial.println("Received: " + message);
  
  // Parse JSON
  StaticJsonDocument<512> doc;
  DeserializationError error = deserializeJson(doc, message);
  
  if (error) {
    Serial.println("JSON parse error");
    return;
  }
  
  // Update servo
  if (doc.containsKey("servo_angle")) {
    int angle = doc["servo_angle"];
    servo.write(angle);
    Serial.println("Servo: " + String(angle));
  }
  
  // Update LED states
  if (doc.containsKey("leds")) {
    JsonObject leds = doc["leds"];
    for (int pin = 6; pin <= 13; pin++) {
      if (leds.containsKey(String(pin))) {
        ledStates[pin] = leds[String(pin)].as<String>();
      }
    }
    updateLEDs();
  }
}

void updateLEDs() {
  // Update each LED based on its state
  updateLED(LED_YELLOW_1, ledStates[LED_YELLOW_1]);
  updateLED(LED_YELLOW_2, ledStates[LED_YELLOW_2]);
  updateLED(LED_WHITE_1, ledStates[LED_WHITE_1]);
  updateLED(LED_WHITE_2, ledStates[LED_WHITE_2]);
  updateLED(LED_GREEN_1, ledStates[LED_GREEN_1]);
  updateLED(LED_GREEN_2, ledStates[LED_GREEN_2]);
  updateLED(LED_RED_1, ledStates[LED_RED_1]);
  updateLED(LED_RED_2, ledStates[LED_RED_2]);
}

void updateLED(int pin, String state) {
  if (state == "stable") {
    digitalWrite(pin, HIGH);
  } else if (state == "blinking") {
    digitalWrite(pin, blinkState ? HIGH : LOW);
  } else { // "off"
    digitalWrite(pin, LOW);
  }
}
