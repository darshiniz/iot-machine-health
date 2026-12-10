/*
  IoT Machine Health Monitor - NodeMCU ESP8266 (Wi-Fi gateway)

  Robust version: adds an API key header and holds up to 20 readings while Wi-Fi or the server is
  down, then resends them with their true age (age_s). A basic copy is in firmware/fallback/.
  NOT YET COMPILED OR TESTED ON HARDWARE. If anything misbehaves, flash the fallback sketch.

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
const char* WIFI_SSID  = "ds26ultra";        // must be a 2.4 GHz network / phone hotspot
const char* WIFI_PASS  = "dd120909";
const char* SERVER_URL = "http://10.241.28.179:8000/api/readings";   // laptop IP, port 8000
// ====================================

const char* API_KEY    = "";    // same value as the API_KEY set when starting the server (leave "" if none)
const char* DEVICE_ID = "MOTOR_01";

// Readings that could not be sent are kept here and resent later with their age in seconds.
const uint8_t QMAX = 20;
struct Held { float vib, temp, cur; int pwm; unsigned long ms; };
Held q[QMAX];
uint8_t qn = 0;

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

bool parseLine(char* line, float &vib, float &temp, float &cur, int &pwm) {
  char* p = strtok(line, ",");           if (!p) return false; vib = atof(p);
  p = strtok(NULL, ",");                 if (!p) return false; temp = atof(p);
  p = strtok(NULL, ",");                 if (!p) return false; cur = atof(p);
  p = strtok(NULL, ",");                 if (!p) return false; pwm = atoi(p);
  return true;
}

// Send one reading. age_s > 0 marks a reading that was held back. Returns status 0..2, 3 = sent OK
// but no status in reply, -1 = failed (keep it for later).
int sendReading(float vib, float temp, float cur, int pwm, unsigned long age_s) {
  char json[200];
  snprintf(json, sizeof(json),
           "{\"device_id\":\"%s\",\"vib\":%.1f,\"temp_c\":%.1f,\"current_a\":%.3f,\"pwm\":%d,\"age_s\":%lu}",
           DEVICE_ID, vib, temp, cur, pwm, age_s);
  WiFiClient client;
  HTTPClient http;
  http.setTimeout(3000);
  if (!http.begin(client, SERVER_URL)) return -1;
  http.addHeader("Content-Type", "application/json");
  if (API_KEY[0]) http.addHeader("X-API-Key", API_KEY);
  int code = http.POST((uint8_t*)json, strlen(json));
  int status = -1;
  if (code == 200) {
    String body = http.getString();
    int i = body.indexOf("\"status_code\":");
    status = (i >= 0) ? body.charAt(i + 14) - '0' : 3;
    Serial.print("Sent: "); Serial.println(json);
  } else {
    Serial.print("POST failed, HTTP code "); Serial.println(code);
  }
  http.end();
  return status;
}

void holdReading(float vib, float temp, float cur, int pwm) {
  if (qn == QMAX) { for (uint8_t i = 1; i < QMAX; i++) q[i - 1] = q[i]; qn = QMAX - 1; }  // drop the oldest
  q[qn++] = {vib, temp, cur, pwm, millis()};
}

void flushHeld() {                        // oldest first, a few at a time so the live reading is not delayed
  uint8_t sent = 0;
  while (qn > 0 && sent < 3) {
    int st = sendReading(q[0].vib, q[0].temp, q[0].cur, q[0].pwm, (millis() - q[0].ms) / 1000);
    if (st < 0) return;
    for (uint8_t i = 1; i < qn; i++) q[i - 1] = q[i];
    qn--; sent++;
  }
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) {
    // keep collecting readings while offline so nothing is lost
    while (nano.available()) {
      char c = nano.read();
      if (c == '\n') {
        lineBuf[lineLen] = 0; float v, t, a; int pw;
        if (lineLen > 4 && parseLine(lineBuf, v, t, a, pw)) holdReading(v, t, a, pw);
        lineLen = 0;
      } else if (c != '\r' && lineLen < sizeof(lineBuf) - 1) lineBuf[lineLen++] = c;
    }
    connectWifi();
    return;
  }

  while (nano.available()) {
    char c = nano.read();
    if (c == '\n') {
      lineBuf[lineLen] = 0;
      if (lineLen > 4) {
        float v, t, a; int pw;
        if (parseLine(lineBuf, v, t, a, pw)) {
          int st = sendReading(v, t, a, pw, 0);
          if (st < 0) holdReading(v, t, a, pw);
          else {
            if (st <= 2) { nano.print("S"); nano.println(st); }
            if (qn > 0) flushHeld();
          }
        }
      }
      lineLen = 0;
    } else if (c != '\r' && lineLen < sizeof(lineBuf) - 1) {
      lineBuf[lineLen++] = c;
    }
  }
}
