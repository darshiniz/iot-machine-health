/*
  IoT Machine Health Monitor - NodeMCU ESP8266 (Wi-Fi gateway)

  Receives a line from the Nano:  vib,temp,current,pwm
  POSTs it as JSON to the backend, then sends the returned status back to the
  Nano as  S0 / S1 / S2  (Normal / Warning / Critical) for the local LEDs.

  Wiring (NodeMCU):
    D5 (RX)  <- Nano D11 through the 10k / 20k divider (5V -> 3.3V)
    D6 (TX)  -> Nano D10 (direct wire, 3.3V is fine for the Nano input)
    GND      -> Nano GND
  Board: "NodeMCU 1.0 (ESP-12E Module)" in Arduino IDE (ESP8266 package).
*/

#include <ESP8266WiFi.h>
#include <ESP8266HTTPClient.h>
#include <WiFiClient.h>
#include <SoftwareSerial.h>

// ====== EDIT THESE THREE LINES ======
const char* WIFI_SSID  = "YOUR_WIFI_NAME";        // must be a 2.4 GHz network / phone hotspot
const char* WIFI_PASS  = "YOUR_WIFI_PASSWORD";
const char* SERVER_URL = "http://192.168.1.50:8000/api/readings";   // laptop IP, port 8000
// ====================================

const char* DEVICE_ID = "MOTOR_01";

SoftwareSerial nano(D5, D6);   // RX, TX

char lineBuf[64];
uint8_t lineLen = 0;

void connectWifi() {
  Serial.print("Connecting to Wi-Fi");
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 20000) {
    delay(400);
    Serial.print(".");
  }
  if (WiFi.status() == WL_CONNECTED) {
    Serial.print("\nConnected. NodeMCU IP: ");
    Serial.println(WiFi.localIP());
  } else {
    Serial.println("\nWi-Fi failed (check name, password, 2.4 GHz). Will retry.");
  }
}

void setup() {
  Serial.begin(115200);
  nano.begin(9600);
  delay(200);
  connectWifi();
}

// Parse "vib,temp,current,pwm" and post it. Returns status code 0..2, or -1 on failure.
int postReading(char* line) {
  char* p = strtok(line, ",");
  if (!p) return -1;
  float vib = atof(p);
  p = strtok(NULL, ",");  if (!p) return -1;
  float temp = atof(p);
  p = strtok(NULL, ",");  if (!p) return -1;
  float cur = atof(p);
  p = strtok(NULL, ",");  if (!p) return -1;
  int pwm = atoi(p);

  char json[160];
  snprintf(json, sizeof(json),
           "{\"device_id\":\"%s\",\"vib\":%.1f,\"temp_c\":%.1f,\"current_a\":%.3f,\"pwm\":%d}",
           DEVICE_ID, vib, temp, cur, pwm);

  WiFiClient client;
  HTTPClient http;
  http.setTimeout(3000);
  if (!http.begin(client, SERVER_URL)) return -1;
  http.addHeader("Content-Type", "application/json");
  int code = http.POST((uint8_t*)json, strlen(json));
  int status = -1;
  if (code == 200) {
    String body = http.getString();
    int i = body.indexOf("\"status_code\":");
    if (i >= 0) status = body.charAt(i + 14) - '0';
    Serial.print("Sent: ");
    Serial.print(json);
    Serial.print("  -> ");
    Serial.println(body);
  } else {
    Serial.print("POST failed, HTTP code ");
    Serial.println(code);
  }
  http.end();
  return status;
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) {
    connectWifi();
    return;
  }

  while (nano.available()) {
    char c = nano.read();
    if (c == '\n') {
      lineBuf[lineLen] = 0;
      if (lineLen > 4) {
        int st = postReading(lineBuf);
        if (st >= 0 && st <= 2) {
          nano.print("S");
          nano.println(st);
        }
      }
      lineLen = 0;
    } else if (c != '\r' && lineLen < sizeof(lineBuf) - 1) {
      lineBuf[lineLen++] = c;
    }
  }
}
