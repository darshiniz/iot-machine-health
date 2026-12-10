/*
  IoT Machine Health Monitor - Arduino Nano (sensing + motor + local alerts)

  Reads: SW-420 vibration (pin changes/s), LM35 temperature, ACS712 current.
  Runs the motor through the L298N and sends one data line every 2 s to the
  NodeMCU:   vib,temp,current,pwm
  Receives status from the NodeMCU:  S0 = Normal, S1 = Warning, S2 = Critical

  Wiring (Nano):
    D2  SW-420 DO          A0  ACS712 OUT        A1  LM35 OUT
    D9  L298N ENA (PWM)    D7  L298N IN1         D8  L298N IN2
    D3  green LED (220R)   D4  yellow LED        D6  red LED
    D12 buzzer (optional)
    D11 (TX) -> 10k -> NodeMCU D5, with 20k from NodeMCU D5 to GND
    D10 (RX) <- NodeMCU D6
    GND common with NodeMCU, L298N, battery and all sensors

  USB serial monitor (9600 baud) commands:
    w = faster (+25)   s = slower (-25)   x = stop   g = go (PWM 150)
*/

#include <SoftwareSerial.h>

// ---------- Pins ----------
const uint8_t PIN_VIB  = 2;
const uint8_t PIN_ACS  = A0;
const uint8_t PIN_LM35 = A1;
const uint8_t PIN_ENA  = 9;
const uint8_t PIN_IN1  = 7;
const uint8_t PIN_IN2  = 8;
const uint8_t LED_G    = 3;
const uint8_t LED_Y    = 4;
const uint8_t LED_R    = 6;
const uint8_t PIN_BUZZ = 12;

SoftwareSerial link(10, 11);  // RX, TX

// ---------- Settings ----------
// Set to false if no working LM35 is connected. The temperature is then sent as 0 and the server
// (started with TEMP_SENSOR=off) ignores it and shows "Not fitted".
const bool  TEMP_FITTED = false;
const int   PWM_LIMIT   = 200;       // never exceed this (protects the TT motor on a 7.4 V pack)
const int   PWM_DEFAULT = 150;
const float ACS_SENS    = 0.185;     // V per A, 5A module (use 0.100 for 20A, 0.066 for 30A)
const float CURRENT_CUTOFF_A = 2.0;  // local safety: motor stops without any Wi-Fi or server
const unsigned long CUTOFF_HOLD_MS = 10000;
const unsigned long SEND_MS   = 2000;
const unsigned long STATUS_TIMEOUT_MS = 15000;

// ---------- State ----------
volatile unsigned int vibCount = 0;
int pwmLevel = PWM_DEFAULT;
float acsZero = 512.0;               // ADC value with no current, measured at start-up
int statusCode = -1;                 // -1 = unknown
unsigned long lastStatusMs = 0;
unsigned long lastSendMs = 0;
unsigned long cutoffUntilMs = 0;
int pwmBeforeCutoff = 150;
String rxLine = "";

void onVib() { vibCount++; }

// ---------- Motor ----------
void setMotor(int pwm) {
  pwm = constrain(pwm, 0, PWM_LIMIT);
  pwmLevel = pwm;
  digitalWrite(PIN_IN1, HIGH);
  digitalWrite(PIN_IN2, LOW);
  analogWrite(PIN_ENA, pwm);
}

// ---------- Sensors ----------
float readAcsRaw(int n) {
  long sum = 0;
  for (int i = 0; i < n; i++) {
    sum += analogRead(PIN_ACS);
    delayMicroseconds(100);
  }
  return sum / (float)n;
}

float readCurrentA() {
  float raw = readAcsRaw(300);              // ~35 ms = many PWM cycles, smooths the motor noise
  float amps = fabs(raw - acsZero) * 5.0 / 1023.0 / ACS_SENS;
  if (amps < 0.03) amps = 0.0;              // below the module's useful resolution
  return amps;
}

float readTempC() {
  long sum = 0;
  for (int i = 0; i < 64; i++) {
    sum += analogRead(PIN_LM35);
    delayMicroseconds(200);
  }
  float volts = (sum / 64.0) * 5.0 / 1023.0;
  return volts * 100.0;                     // LM35: 10 mV per degree C
}

// ---------- Indicators ----------
void updateIndicators() {
  unsigned long now = millis();
  bool known = (statusCode >= 0) && (now - lastStatusMs < STATUS_TIMEOUT_MS);

  digitalWrite(LED_G, LOW);
  digitalWrite(LED_Y, LOW);
  digitalWrite(LED_R, LOW);
  digitalWrite(PIN_BUZZ, LOW);

  if (!known) {                             // no status from the backend: blink yellow
    if ((now / 500) % 2 == 0) digitalWrite(LED_Y, HIGH);
    return;
  }
  if (statusCode == 0) {
    digitalWrite(LED_G, HIGH);
  } else if (statusCode == 1) {
    digitalWrite(LED_Y, HIGH);
  } else {
    digitalWrite(LED_R, HIGH);
    if ((now % 1000) < 200) digitalWrite(PIN_BUZZ, HIGH);   // short beep every second
  }
}

void readStatusFromGateway() {
  while (link.available()) {
    char c = link.read();
    if (c == '\n') {
      rxLine.trim();
      if (rxLine.length() >= 2 && rxLine.charAt(0) == 'S') {
        int code = rxLine.charAt(1) - '0';
        if (code >= 0 && code <= 2) {
          statusCode = code;
          lastStatusMs = millis();
        }
      }
      rxLine = "";
    } else if (rxLine.length() < 12) {
      rxLine += c;
    }
  }
}

void handleUsbCommands() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == 'w') setMotor(pwmLevel + 25);
    else if (c == 's') setMotor(pwmLevel - 25);
    else if (c == 'x') setMotor(0);
    else if (c == 'g') setMotor(PWM_DEFAULT);
    if (c == 'w' || c == 's' || c == 'x' || c == 'g') {
      Serial.print("PWM = ");
      Serial.println(pwmLevel);
    }
  }
}

void setup() {
  Serial.begin(9600);
  link.begin(9600);

  pinMode(PIN_VIB, INPUT);
  pinMode(PIN_ENA, OUTPUT);
  pinMode(PIN_IN1, OUTPUT);
  pinMode(PIN_IN2, OUTPUT);
  pinMode(LED_G, OUTPUT);
  pinMode(LED_Y, OUTPUT);
  pinMode(LED_R, OUTPUT);
  pinMode(PIN_BUZZ, OUTPUT);

  setMotor(0);                              // motor OFF while we measure the zero-current offset
  delay(500);
  float z = 0;
  for (int i = 0; i < 4; i++) z += readAcsRaw(500);
  acsZero = z / 4.0;
  Serial.print("ACS712 zero offset (raw): ");
  Serial.println(acsZero);

  attachInterrupt(digitalPinToInterrupt(PIN_VIB), onVib, CHANGE);

  // quick LED self-test
  digitalWrite(LED_G, HIGH); delay(250); digitalWrite(LED_G, LOW);
  digitalWrite(LED_Y, HIGH); delay(250); digitalWrite(LED_Y, LOW);
  digitalWrite(LED_R, HIGH); delay(250); digitalWrite(LED_R, LOW);

  setMotor(PWM_DEFAULT);
  lastSendMs = millis();
  Serial.println("Running. Commands: w s x g");
}

void loop() {
  handleUsbCommands();
  if (cutoffUntilMs && (long)(millis() - cutoffUntilMs) >= 0) { cutoffUntilMs = 0; setMotor(pwmBeforeCutoff); }
  readStatusFromGateway();
  updateIndicators();

  unsigned long now = millis();
  if (now - lastSendMs >= SEND_MS) {
    unsigned long elapsed = now - lastSendMs;
    lastSendMs = now;

    noInterrupts();
    unsigned int c = vibCount;
    vibCount = 0;
    interrupts();
    float vibRate = c * 1000.0 / elapsed;   // pin changes per second

    float t = TEMP_FITTED ? readTempC() : 0.0;
    float a = readCurrentA();

    if (a > CURRENT_CUTOFF_A && cutoffUntilMs == 0) {      // stall or short: stop, retry after the hold time
      pwmBeforeCutoff = pwmLevel; setMotor(0); cutoffUntilMs = now + CUTOFF_HOLD_MS;
      Serial.println("SAFETY: overcurrent, motor stopped");
    }

    // one CSV line: vib,temp,current,pwm
    link.print(vibRate, 0);
    link.print(',');
    link.print(t, 1);
    link.print(',');
    link.print(a, 3);
    link.print(',');
    link.println(pwmLevel);

    Serial.print("vib=");  Serial.print(vibRate, 0);
    Serial.print("  temp="); Serial.print(t, 1);
    Serial.print("  cur=");  Serial.print(a, 3);
    Serial.print("  pwm=");  Serial.print(pwmLevel);
    Serial.print("  status="); Serial.println(statusCode);
  }
}
