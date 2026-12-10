// TEST 5: Motor through the L298N (no current sensor yet)
// L298N: ENA = D9 (ENA jumper REMOVED), IN1 = D7, IN2 = D8, motor on OUT1/OUT2
// Battery + to L298N 12V, battery - to L298N GND, L298N GND joined to Nano GND.
// Switch the battery on AFTER uploading. Motor speeds up in steps. Never goes above PWM 200.

const int ENA = 9;
const int IN1 = 7;
const int IN2 = 8;

void setup() {
  Serial.begin(9600);
  pinMode(ENA, OUTPUT);
  pinMode(IN1, OUTPUT);
  pinMode(IN2, OUTPUT);
  digitalWrite(IN1, HIGH);
  digitalWrite(IN2, LOW);
  analogWrite(ENA, 0);
}

void loop() {
  for (int s = 0; s <= 200; s += 50) {
    analogWrite(ENA, s);
    Serial.print("PWM: ");
    Serial.println(s);
    delay(3000);
  }
  analogWrite(ENA, 0);
  Serial.println("stopped");
  delay(3000);
}
