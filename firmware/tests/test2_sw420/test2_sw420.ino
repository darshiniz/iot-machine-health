// TEST 2: SW-420 vibration sensor
// SW-420: VCC = 5V, GND = GND, DO = D2
// Serial Monitor: 9600 baud. Still table = 0. Tap the table = number jumps.

volatile unsigned int count = 0;

void onChange() {
  count++;
}

void setup() {
  Serial.begin(9600);
  pinMode(2, INPUT);
  attachInterrupt(digitalPinToInterrupt(2), onChange, CHANGE);
}

void loop() {
  noInterrupts();
  unsigned int c = count;
  count = 0;
  interrupts();
  Serial.print("Pin changes per second: ");
  Serial.println(c);
  delay(1000);
}
