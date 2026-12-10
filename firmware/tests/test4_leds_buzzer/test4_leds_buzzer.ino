// TEST 4: LEDs and buzzer
// Green LED = D3, yellow = D4, red = D6 (each through a 220 ohm resistor to GND)
// Buzzer (optional) = D12. Expect green, yellow, red one after another, then a short beep.

int leds[] = {3, 4, 6};
const int BUZZ = 12;

void setup() {
  for (int i = 0; i < 3; i++) pinMode(leds[i], OUTPUT);
  pinMode(BUZZ, OUTPUT);
}

void loop() {
  for (int i = 0; i < 3; i++) {
    digitalWrite(leds[i], HIGH);
    delay(500);
    digitalWrite(leds[i], LOW);
  }
  digitalWrite(BUZZ, HIGH);
  delay(150);
  digitalWrite(BUZZ, LOW);
  delay(500);
}
