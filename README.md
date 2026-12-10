# IoT Machine Health, Fault Detection and Maintenance System: Build Guide

Arduino Nano reads the sensors and runs the motor. NodeMCU ESP8266 sends the data over Wi-Fi.
A Python backend scores the machine health and a web dashboard shows the result.

```
Motor -> SW-420 / LM35 / ACS712 -> Arduino Nano -> (serial) -> NodeMCU ESP8266
      -> Wi-Fi -> Laptop (FastAPI + SQLite) -> Dashboard, alerts, maintenance log
                                            -> status goes back to the Nano LEDs
```

## 1. Folder contents

| File | What it is |
|---|---|
| `firmware/nano_main/nano_main.ino` | Nano program: sensors, motor, LEDs, data line |
| `firmware/nodemcu_gateway/nodemcu_gateway.ino` | NodeMCU program: Wi-Fi gateway |
| `backend/main.py` | Server: storage, health score, fault rules, alerts, maintenance |
| `backend/static/index.html` | Dashboard (opens in any browser) |
| `backend/simulate.py` | Fake data generator to test the dashboard without hardware |

## 2. Final wiring

Everything shares one common ground: Nano, NodeMCU, L298N, battery and all sensors.

**Sensors and outputs on the Nano**

| Part | Part pin | Nano pin |
|---|---|---|
| SW-420 | VCC / GND / DO | 5V / GND / D2 |
| LM35 (flat face toward you, legs down) | left / middle / right | 5V / A1 / GND |
| ACS712 | VCC / GND / OUT | 5V / GND / A0 |
| L298N | ENA / IN1 / IN2 | D9 / D7 / D8 |
| Green / yellow / red LED (each through 220 ohm to GND) | long leg | D3 / D4 / D6 |
| Buzzer (optional) | + | D12 |

**Nano to NodeMCU link (3 wires)**

| From | To | Note |
|---|---|---|
| Nano D11 | 10k resistor, then NodeMCU D5 | 20k resistor from NodeMCU D5 to GND (5V to 3.3V divider) |
| NodeMCU D6 | Nano D10 | Direct wire. Carries the status back for the LEDs. |
| NodeMCU GND | Nano GND | Required |

**Motor power (battery box with 2 x 18650, about 7.4 V)**

| From | To |
|---|---|
| Battery red (+) | one ACS712 screw terminal |
| Other ACS712 screw terminal | L298N 12V terminal |
| Battery black (-) | L298N GND, and a jumper from L298N GND to Nano GND |
| Motor wires | L298N OUT1 and OUT2 |
| Electrolytic capacitor | Across the L298N 12V and GND (stripe leg to GND) |
| ENA jumper on the L298N | **Remove it**, so PWM on D9 controls the speed |

Power the Nano and the NodeMCU from USB. Do not power them from the L298N.
Cover bare battery wire ends with tape. Never let + and - touch.

## 3. Order of work

Do the steps in this order and check each one before the next.

1. **Sensor tests** (done for the SW-420 and ACS712). Do the LM35 test now: it should read room temperature (about 25-35 C).
2. **Motor test.** Motor runs from the battery, PWM never above 200.
3. **ACS712 in series with the battery.** Run the motor, press a cloth lightly on the wheel, and the current should rise.
4. **Mount the sensors.** Glue or clamp the motor to the cardboard. Fix the SW-420 firmly on the gearbox and tape the LM35 flat against the motor can (cover its legs with tape so they cannot touch the metal).
5. **Upload `nano_main.ino` to the Nano** (Board: Arduino Nano, Processor: ATmega328P, try Old Bootloader if the upload fails). Open the Serial Monitor at 9600 baud. You should see the ACS712 zero offset (about 550 for your module), then a line every 2 seconds.
6. **Start the backend on your laptop** (section 4).
7. **Edit and upload `nodemcu_gateway.ino`** (section 5).
8. **Open the dashboard** and record the baseline (section 6).
9. **Do the fault demos** (section 7).
10. **Maintenance log and verification** (section 8).

## 4. Run the backend

1. Install Python 3.10 or newer.
2. In a terminal, open the `backend` folder and run:
   ```
   pip install -r requirements.txt
   python -m uvicorn main:app --host 0.0.0.0 --port 8000
   ```
3. Open `http://localhost:8000` in the browser. The page opens with "Waiting for data".
4. Find the laptop's IP address (Windows: `ipconfig`, look for IPv4 under Wi-Fi). Example: `192.168.43.20`.
5. If Windows asks about the firewall, allow Python on **private networks**. Otherwise the NodeMCU cannot reach the server.

**Test without hardware.** In a second terminal in the same folder run `python simulate.py`. It records a baseline, then runs healthy, unbalance, overload and recovery phases, so you can see the whole dashboard working.

## 5. NodeMCU setup

1. Arduino IDE, File, Preferences, add this to "Additional boards manager URLs":
   `https://arduino.esp8266.com/stable/package_esp8266com_index.json`
2. Boards Manager, install **esp8266**. Select the board **NodeMCU 1.0 (ESP-12E Module)**.
3. Open `nodemcu_gateway.ino` and edit the three lines at the top:
   - `WIFI_SSID` and `WIFI_PASS`: use a **2.4 GHz** network or your phone hotspot.
   - `SERVER_URL`: `http://<your laptop IP>:8000/api/readings`
4. The laptop and the NodeMCU must be on the **same Wi-Fi network**.
5. Upload, then open the Serial Monitor at 115200 baud. You should see "Connected. NodeMCU IP: ..." and then a line for each reading sent.
6. Upload **with the Nano's D11 wire unplugged** if the upload fails, then plug it back in.

## 6. Record the baseline

The baseline is what "healthy" looks like for your motor. Without it, only the safety limits work.

1. Wheel with no extra weight, everything mounted firmly.
2. Run the motor for 3-5 minutes so it warms up (otherwise normal warming looks like a fault).
3. Dashboard, **Baseline** tab, **Start recording**. Leave the motor at the default speed for 3-5 minutes.
4. **Stop and save.** The table shows the mean and spread for vibration, temperature and current.

To use another speed, type `w` or `s` in the Nano's Serial Monitor to change PWM by 25, then record a baseline at that speed too.

## 7. Fault demonstrations

Do each one for about a minute and watch the Overview tab. Remove the fault between tests.

| Fault to create | How | Expected result |
|---|---|---|
| Unbalance | Stick clay or a coin on the wheel rim | Vibration rises, "Unbalance or loose mounting" |
| Loose mounting | Slightly loosen the motor clamp | Vibration rises |
| Overload | Press a cloth or rubber lightly on the wheel | Current rises, then temperature, "Excess load" or "Overload" |
| Overheating | Run under load for several minutes | Temperature rises, "Poor cooling or slow overheating" |
| Open circuit | Disconnect a motor wire for a few seconds | Current drops to 0 while driven |

Do not hold the wheel to stall the motor for more than 1-2 seconds.
Status changes need about 3 abnormal readings in a row (6 seconds), which avoids false alarms from noise.

## 8. Alerts, maintenance and verification

- **Local alerts:** green LED = Normal, yellow = Warning, red plus buzzer beeps = Critical. A blinking yellow LED means the Nano is not receiving status from the backend (check Wi-Fi and the NodeMCU D6 to Nano D10 wire).
- **Remote alerts (optional Telegram):** create a bot with @BotFather, get the chat id, then start the server with these set:
  - Windows: `set TELEGRAM_BOT_TOKEN=xxx` and `set TELEGRAM_CHAT_ID=yyy`
  - Linux or Mac: `export TELEGRAM_BOT_TOKEN=xxx TELEGRAM_CHAT_ID=yyy`
- **Maintenance:** after a fault, fix it (remove the clay, tighten the mount), then open the **Maintenance** tab and save a record. Run the motor for about a minute and press **Verify**. The system averages the last 10 readings: **Pass** if the health score is 80 or more with no Critical readings, otherwise **Fail**.

## 9. How the health score works (for the report)

1. The ESP sends vibration, temperature and current every 2 seconds.
2. Each value is compared with the baseline using a z-score (how many standard deviations away it is). Spread is never allowed below a floor, so tiny noise is ignored.
3. Penalties: vibration 40%, current 30%, temperature 30%. Score = 100 minus the weighted penalties.
4. Normal is 80-100, Warning 50-79, Critical below 50. Fixed safety limits also apply: temperature 45 C warning and 60 C critical, current above 1.5 A critical.
5. A change of status must hold for 3 of the last 5 readings.
6. Fault type comes from the pattern: vibration only = unbalance or loose mount, current plus temperature = overload or bearing friction, vibration plus current = misalignment or bearing wear, temperature only = poor cooling, no current while driven = open circuit.
7. Maintenance priority comes from the score and its trend: High, Medium or Low.

## 10. Limitations to mention

- The SW-420 gives a trigger count, not vibration amplitude or frequency. It shows more or less vibration but not the exact level.
- The LM35 measures the motor surface temperature, which lags the winding temperature.
- The ACS712 5A module is coarse for a small motor (about 0.03 A resolution) and noisy under PWM.
- Thresholds are learned for this small DC motor. Industrial machines need their own baselines and industrial sensors.
- Status is rule and statistics based. A trained model (for example Isolation Forest) is a possible extension.

## 11. Troubleshooting

| Problem | Check |
|---|---|
| Dashboard shows "Server unreachable" | Backend is not running, or wrong address |
| NodeMCU prints "POST failed, HTTP code -1" | Wrong `SERVER_URL`, firewall blocking port 8000, or different Wi-Fi network |
| NodeMCU never connects | Name or password wrong, or the network is 5 GHz only |
| NodeMCU prints nothing from the Nano | D11 to D5 wire or the common ground is loose; check the divider |
| Nano resets when the motor starts | Capacitor polarity, battery ground not joined to the Nano ground |
| Vibration always near maximum | Turn the SW-420 blue dial down, check the mounting is firm |
| Current always 0 | ACS712 not in series with the battery wire, or the motor is off |
| Status always Normal | No baseline saved, or the values never leave the normal range |
| Warning right after the motor starts | The baseline was recorded when the motor was cold. Warm it up and record again. |

## 12. Presentation features (dashboard v2)

**Start screen.** Opens on the first visit in a browser session. Click the logo to show it again.

**Light and dark theme.** Button in the header. The choice is remembered on that device.

**Demo mode (no hardware needed).** Press *Start demo*. The server learns a baseline for a few seconds, then
you play the scenarios yourself with the buttons: Healthy, Early warning, Unbalance, Misalignment, Overload,
Overheating. *Fix and verify* logs a maintenance record, returns the motor to normal and runs the
post-maintenance check automatically. Demo data uses its own device name (DEMO_MOTOR), so your real baseline
and readings are never touched. Press *Stop demo* to return to the real machine.

**Phone alerts.** Press *Alerts: off* in the header to turn on pop-ups, a beep and vibration on that device while
the page is open. For alerts when the page is closed, use Telegram:
1. In Telegram, open @BotFather, send /newbot, follow the steps and copy the token.
2. Send any message to your new bot, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy the number after `"chat":{"id":`.
3. Before starting the server set the two variables, then start it as usual.
   - Windows (Command Prompt): `set TELEGRAM_BOT_TOKEN=...` and `set TELEGRAM_CHAT_ID=...`
   - Mac/Linux: `export TELEGRAM_BOT_TOKEN=...` and `export TELEGRAM_CHAT_ID=...`

**Exports.** Reports tab: CSV downloads of readings, faults and alerts, and maintenance records; and a printable
one-page condition report (open it, then Print and Save as PDF).

## 13. Running the live demo

**Same Wi-Fi (the hardware).** Connect the laptop, the NodeMCU and any phones to the same 2.4 GHz Wi-Fi or the same
phone hotspot. Start the server with `--host 0.0.0.0`, find the laptop's IP address (Windows: `ipconfig`, look for
IPv4), put `http://<that IP>:8000/api/readings` in `nodemcu_gateway.ino` as SERVER_URL, and open
`http://<that IP>:8000` on the phone. Allow Python through the Windows firewall if asked (private networks).

**Public link for your professor (free Cloudflare quick tunnel).**
1. Install cloudflared. Windows: `winget install --id Cloudflare.cloudflared`. Mac: `brew install cloudflared`.
2. With the server running, open a second terminal and run `cloudflared tunnel --url http://localhost:8000`.
3. After a few seconds it prints a link like `https://random-words.trycloudflare.com`. Send that link to your professor.
4. The link works while your laptop, the server and that terminal stay on. A new link is created every time.
Keep the NodeMCU pointing at the laptop's Wi-Fi IP, not at the public link.
Anyone with the link can see the dashboard and use its buttons, so share it only for the demo and close the
terminal afterwards.

## 14. Production-readiness features (v3)

### Data lifecycle (what happens to the data over time)
| Data | Kept | What happens afterwards |
|---|---|---|
| Raw readings (every 2 s) | `RAW_DAYS` = 7 days | Written to a gzip CSV in `archive/`, then deleted |
| 1-minute averages | `ROLLUP_DAYS` = 365 days | Deleted after a year |
| Faults, alarms, maintenance, validation runs | Forever | Tiny, never deleted |

A background job runs every hour (and on demand from Data and reports). Raw data is about 3.5 MB/day, so the database settles near 25-30 MB however long it runs. Same idea as an Azure Blob lifecycle policy: hot data, then a cheaper archive tier, then deletion. Change the numbers with environment variables.

### Failure handling
- **Wi-Fi or server down:** the NodeMCU holds up to 20 readings and resends them with their true age (`age_s`).
- **No data for 20 s (`OFFLINE_AFTER`):** a "Data link" alarm is raised and shown in red.
- **Impossible readings** (temperature outside -5..125 C, a jump over 15 C in a few seconds, current above 6 A): stored as "Sensor fault", never scored, so a loose wire does not look like a machine fault.
- **Overcurrent:** the Nano stops the motor by itself above 2 A for 10 s, with no Wi-Fi needed.
- **Fallback firmware:** `firmware/fallback/nodemcu_gateway_basic` is the simple gateway if the robust one misbehaves.
- The firmware changes are not compiled or tested yet. Test them on the hardware before the demo.

### Security
Set before starting the server:
```
export API_KEY=some-long-secret     # NodeMCU must send it (set the same API_KEY in the .ino)
export ADMIN_PIN=4321               # without the PIN, the dashboard is view only
```
Set `ADMIN_PIN` before sharing the tunnel link, otherwise anyone with the link can start, stop and delete things.

### Validation (proof that it works)
Open the Validation tab. Start a healthy control run for 10-15 minutes (false alarms should be 0). Then do a fault run (coin on the wheel, light pressure on the tyre, cloth around the motor), return to normal, and repeat 3 times per fault. The tab reports detection rate and average time to first alarm. Put that table in the report.

### Architecture and scaling note
Ingest, scoring, storage and dashboard are separate functions behind a REST API with a device id on every row. Moving to many machines means swapping SQLite for PostgreSQL/TimescaleDB, and the store/queue for MQTT. The scoring logic does not change.

### Viva answers
- *How long does the data live?* 7 days raw, 1 year averaged, events forever. Cleanup is automatic.
- *What if the network drops?* The gateway buffers and resends with timestamps; the dashboard shows the link as lost.
- *What if a sensor breaks?* It is flagged as a sensor fault, not scored as a machine fault.
- *How do you know it works?* The Validation tab: measured detection rate, delay and false alarms.
- *Why not a fixed threshold?* The baseline is per machine and per speed, so a limit is relative to that machine's normal.

## 15. Two dashboards
- `http://localhost:8000/` is the **technician panel** (alarm lamps, baseline, validation, storage).
- `http://localhost:8000/manager` is the **manager and worker dashboard**: website style, plain language, health ring, service countdown, alerts feed, reports. Share this link (through the tunnel) with managers and professors. Each page links to the other.

## 16. Running without a temperature sensor
If the LM35 is missing or faulty:
1. In `firmware/nano_main/nano_main.ino` keep `const bool TEMP_FITTED = false;` (set it to `true` when a working LM35 is connected).
2. Start the server with `TEMP_SENSOR=off`:
   - Windows PowerShell: `$env:TEMP_SENSOR="off"; python -m uvicorn main:app --host 0.0.0.0 --port 8000`
   - Mac / Linux: `TEMP_SENSOR=off python -m uvicorn main:app --host 0.0.0.0 --port 8000`
3. Temperature then shows as "Not fitted", health is scored from vibration (57%) and current (43%), and no temperature alarms or sensor-fault alerts are raised. The temperature column in CSV exports is 0 and should be ignored.
The demonstration mode still simulates temperature.

## Screenshots
See [UI screenshots with descriptions](docs/UI_SCREENSHOTS.md).

