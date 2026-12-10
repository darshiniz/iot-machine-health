// TEST 6: Motor + current + vibration + temperature together
// Needs: Test 1-5 wiring, plus the ACS712 screw terminals in series with the battery + wire.
// The ACS712 zero is measured at start-up with the motor OFF, so leave the motor stopped for the first 3 seconds.
// Serial Monitor 9600 baud. Write down the numbers at PWM 100, 150, 200.
// Then press a cloth lightly on the wheel: current should rise. Stick clay on the wheel: vibration should rise.

const int ENA = 9;
const int IN1 = 7;
const int IN2 = 8;
const float ACS_SENS = 0.185;   // 5A module
float zero = 512.0;
volatile unsigned int vibCount = 0;

void onVib() { vibCount++; }

float rawAvg(int n) {
  long s = 0;
  for (int i = 0; i < n; i++) { s += analogRead(A0); delayMicroseconds(100); }
  return s / (float)n;
}

float tempC() {
  long s = 0;
  for (int i = 0; i < 64; i++) { s += analogRead(A1); delayMicroseconds(200); }
  return (s / 64.0) * 5.0 / 1023.0 * 100.0;
}

void setup() {
  Serial.begin(9600);
  pinMode(ENA, OUTPUT);
  pinMode(IN1, OUTPUT);
  pinMode(IN2, OUTPUT);
  pinMode(2, INPUT);
  digitalWrite(IN1, HIGH);
  digitalWrite(IN2, LOW);
  analogWrite(ENA, 0);
  delay(3000);
  zero = (rawAvg(500) + rawAvg(500) + rawAvg(500) + rawAvg(500)) / 4.0;
  Serial.print("ACS712 zero (raw): ");
  Serial.println(zero);
  attachInterrupt(digitalPinToInterrupt(2), onVib, CHANGE);
}

void loop() {
  int levels[] = {0, 100, 150, 200};
  for (int i = 0; i < 4; i++) {
    analogWrite(ENA, levels[i]);
    delay(2000);                          // let the speed settle
    for (int t = 0; t < 4; t++) {
      noInterrupts(); vibCount = 0; interrupts();
      float amps = fabs(rawAvg(300) - zero) * 5.0 / 1023.0 / ACS_SENS;
      delay(950);
      noInterrupts(); unsigned int v = vibCount; interrupts();
      Serial.print("PWM ");   Serial.print(levels[i]);
      Serial.print("  current (A): "); Serial.print(amps, 3);
      Serial.print("  vibration/s: "); Serial.print(v);
      Serial.print("  temp (C): ");    Serial.println(tempC(), 1);
    }
  }
  analogWrite(ENA, 0);
  Serial.println("--- stopped, repeating in 5 s ---");
  delay(5000);
}
