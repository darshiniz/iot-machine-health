// TEST 8: NodeMCU Wi-Fi and backend connection
// Edit the three lines below. The backend must be running on the laptop (python -m uvicorn main:app --host 0.0.0.0 --port 8000).
// Serial Monitor 115200 baud. Expect: "Connected", the NodeMCU IP, then "HTTP code: 200".

#include <ESP8266WiFi.h>
#include <ESP8266HTTPClient.h>
#include <WiFiClient.h>

const char* WIFI_SSID = "D Galaxy S26 Ultra";                       // 2.4 GHz network or phone hotspot
const char* WIFI_PASS = "dd120909";
const char* TEST_URL  = "http://192.168.1.50:8000/api/config";  // laptop IP

void setup() {
  Serial.begin(115200);
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  Serial.print("Connecting");
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
  }
  Serial.print("\nConnected. NodeMCU IP: ");
  Serial.println(WiFi.localIP());
}

void loop() {
  WiFiClient client;
  HTTPClient http;
  http.setTimeout(3000);
  if (http.begin(client, TEST_URL)) {
    int code = http.GET();
    Serial.print("HTTP code: ");
    Serial.println(code);
    if (code == 200) Serial.println(http.getString());
    http.end();
  }
  delay(3000);
}
