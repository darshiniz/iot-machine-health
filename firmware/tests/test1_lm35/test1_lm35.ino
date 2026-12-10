// TEST 1: LM35 temperature sensor
// LM35 (flat face toward you, legs down): left = 5V, middle = A1, right = GND
// Serial Monitor: 9600 baud. Expect room temperature (25-35 C). Pinch the sensor: it rises.

void setup() {
  Serial.begin(9600);
}

void loop() {
  long sum = 0;
  for (int i = 0; i < 50; i++) {
    sum += analogRead(A1);
    delay(2);
  }
  float volts = (sum / 50.0) * 5.0 / 1023.0;
  float tempC = volts * 100.0;
  Serial.print("Temp (C): ");
  Serial.println(tempC);
  delay(500);
}
