// TEST 3: ACS712 current sensor with NO current (screw terminals empty)
// ACS712: VCC = 5V, GND = GND, OUT = A0
// Serial Monitor: 9600 baud. "raw" should be steady. Write the raw value down (about 550 on our module).

void setup() {
  Serial.begin(9600);
}

void loop() {
  long sum = 0;
  for (int i = 0; i < 200; i++) {
    sum += analogRead(A0);
    delayMicroseconds(200);
  }
  float raw = sum / 200.0;
  float volts = raw * 5.0 / 1023.0;
  float amps = (volts - 2.5) / 0.185;
  Serial.print("raw: ");
  Serial.print(raw);
  Serial.print("   volts: ");
  Serial.print(volts, 3);
  Serial.print("   amps (offset only): ");
  Serial.println(amps, 3);
  delay(500);
}
