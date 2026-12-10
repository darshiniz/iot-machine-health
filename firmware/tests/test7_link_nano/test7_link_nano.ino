// TEST 7 (Nano side): serial link to the NodeMCU
// Nano D11 (TX) -> 10k -> NodeMCU D5, with 20k from NodeMCU D5 to GND. NodeMCU D6 -> Nano D10. GND joined.
// Sends a fake data line every 2 s. When the NodeMCU answers S0/S1/S2 the LEDs follow:
// green = S0, yellow = S1, red = S2. Use together with test7_link_nodemcu.

#include <SoftwareSerial.h>
SoftwareSerial link(10, 11);   // RX, TX
const int LEDS[3] = {3, 4, 6};
String rx = "";
unsigned long last = 0;

void setup() {
  Serial.begin(9600);
  link.begin(9600);
  for (int i = 0; i < 3; i++) pinMode(LEDS[i], OUTPUT);
}

void loop() {
  if (millis() - last > 2000) {
    last = millis();
    link.println("123,30.5,0.456,150");
    Serial.println("sent: 123,30.5,0.456,150");
  }
  while (link.available()) {
    char c = link.read();
    if (c == '\n') {
      rx.trim();
      Serial.print("received: ");
      Serial.println(rx);
      if (rx.length() >= 2 && rx.charAt(0) == 'S') {
        int code = rx.charAt(1) - '0';
        for (int i = 0; i < 3; i++) digitalWrite(LEDS[i], i == code ? HIGH : LOW);
      }
      rx = "";
    } else {
      rx += c;
    }
  }
}
