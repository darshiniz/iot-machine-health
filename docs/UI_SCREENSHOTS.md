# User Interface Screenshots

IoT-Based Machine Health, Fault Detection & Maintenance Management System.
The web interface has two views, both served by the FastAPI backend at `http://localhost:8000`:

- **Technician panel** (`/`): live readings, alarms, trends, baseline, maintenance and validation tabs.
- **Manager view** (`/manager`): plain-language summary, alerts, maintenance log and reports.

> **How these were captured.** Screenshots 3, 4, 5, 6 and 8–12 were taken in the built-in **Demonstration mode**
> (simulated data, no rig attached), which plays healthy, unbalance, misalignment, overload and overheating scenarios.
> Screenshot 7 was taken from the **physical rig** (motor `MOTOR_01`). Screenshots 1 and 2 show the interface itself.

## Technician panel

### 1. Landing page: system overview
![Landing page showing the system architecture](screenshots/01-landing-system-overview.png)

The opening sheet explains the system in one picture: the motor and sensors (SW-420 vibration, LM35 temperature,
ACS712 current) feed an Arduino Nano, which sends a reading every 2 s over a serial link to a NodeMCU ESP8266 gateway.
The gateway posts it over Wi-Fi to the server, and the status returns to the lamps and buzzer on the Nano.
The footer lists the warning and critical limits and the health bands (Normal 80 and up, Warning 50 to 79, Critical below 50).

### 2. Technician panel before the first reading
![Technician panel waiting for data](screenshots/02-technician-waiting-for-data.png)

The panel with no data yet: header with machine tag and data-link state, the alarm strip (vibration, temperature,
current, health, sensor fault, data link, baseline, service due), the tab bar, and the Shaking, Heat and Power use gauges.

### 3. Learning the healthy baseline
![Baseline recording in progress](screenshots/03-technician-learning-baseline.png)

While the baseline is recording, the system learns what normal looks like for this motor at this speed.
Gauges show "Not compared yet" and the Baseline alarm tile shows "recording now".

### 4. Healthy machine, rig view
![Rig view with health score 100 and status Normal](screenshots/04-technician-healthy-rig-view.png)

A live diagram of the rig (battery, ACS712, L298N, motor, gearbox, wheel) with the current, temperature and vibration
readings. The Machine health gauge shows 100 of 100, status Normal, with maintenance priority Low.

### 5. Measurements compared with the machine's own normal
![Table comparing each measurement with its baseline](screenshots/05-technician-measurements-vs-baseline.png)

Each sensor value is compared with the learned baseline for the current motor speed (mean ± standard deviation).
The bar shows how many "spreads" away from normal the value is; past 2.5 it is a Warning and past 6 it is Critical.
A 3-minute sparkline shows the trend.

### 6. Critical fault detected (misalignment scenario)
![Critical alarm with cause and advice](screenshots/06-technician-critical-fault.png)

The status changes to "Act now: something is wrong with the motor", names the likely cause
(shaft misalignment or bearing wear), shows what to do, and raises a Critical alarm. The Shaking and Power use
gauges move into the amber and red zones.

### 7. Event log and reliability statistics (physical rig)
![Event log and reliability panel](screenshots/07-technician-event-log-reliability.png)

Every status change is logged with its time, score and likely cause. The Reliability panel summarises running time,
time in Normal, faults detected, mean time to repair and running hours since the last service.
This capture is from the real rig and also shows the offline watchdog message when the data link drops.

## Manager view

### 8. Overview
![Manager overview with health score and action needed](screenshots/08-manager-overview.png)

A plain-language summary for non-technical staff: health score ring, a one-line verdict
("The motor is working too hard"), suggested actions, and tiles for healthy time, running time,
problems found and hours until the next service. Cards below show Shaking, Heat and Power use.

### 9. Health over time
![Health score trend chart](screenshots/09-manager-health-over-time.png)

The health score plotted against time with the 80 (healthy) and 50 (act now) thresholds, selectable over
15 minutes, 1 hour, 24 hours or 7 days, plus a Latest activity feed.

### 10. Alerts
![Alerts and problems found](screenshots/10-manager-alerts.png)

Alerts and faults with time, description and level, each with a "Mark as seen" action,
and a table of problems the system found with their status.

### 11. Maintenance
![Service schedule and repair log form](screenshots/11-manager-maintenance.png)

The service schedule (running hours left until the next service) and a form to log a repair or service:
who did it, what was done, parts replaced, cost and notes.

### 12. Reports
![Summary and download options](screenshots/12-manager-reports.png)

A summary of running time, healthy time and problems found, validation figures from test runs,
and downloads: a printable one-page report and CSV exports of readings, alerts and maintenance.
