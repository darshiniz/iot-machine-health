// TEST 7 (NodeMCU side): serial link from the Nano
// Prints every line received from the Nano (Serial Monitor 115200 baud),
// and answers with S0, S1, S2 in turn so the Nano LEDs change.
// Board: NodeMCU 1.0 (ESP-12E Module)

#include <SoftwareSerial.h>
SoftwareSerial nano(D5, D6);   // RX, TX
String rx = "";
int code = 0;

void setup() {
  Serial.begin(115200);
  nano.begin(9600);
  Serial.println("Waiting for the Nano...");
}

void loop() {
  while (nano.available()) {
    char c = nano.read();
    if (c == '\n') {
      rx.trim();
      Serial.print("from Nano: ");
      Serial.println(rx);
      nano.print("S");
      nano.println(code);
      Serial.print("replied S");
      Serial.println(code);
      code = (code + 1) % 3;
      rx = "";
    } else {
      rx += c;
    }
  }
}
