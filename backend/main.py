"""
IoT Machine Health backend (FastAPI + SQLite)

Run:  python -m uvicorn main:app --host 0.0.0.0 --port 8000
Open: http://localhost:8000
"""
import os
import csv
import io
import gzip
import hmac
import html
import json
import time
import random
import sqlite3
import threading
import urllib.request
import urllib.parse
from collections import deque
from contextlib import closing
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Request
from datetime import datetime
from fastapi.responses import FileResponse, Response, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

BASE = Path(__file__).parent
DB_PATH = os.getenv("DB_PATH", str(BASE / "data.db"))

# ---------- Thresholds (override with environment variables) ----------
TEMP_WARN = float(os.getenv("TEMP_WARN", "45"))        # deg C
TEMP_CRIT = float(os.getenv("TEMP_CRIT", "60"))
CURRENT_CRIT = float(os.getenv("CURRENT_CRIT", "1.5"))  # A, stall / overload limit for the TT motor
TEMP_FITTED = os.getenv("TEMP_SENSOR", "on").lower() not in ("off", "0", "no", "false")  # set TEMP_SENSOR=off if no temperature sensor is fitted
W_VIB, W_CUR, W_TEMP = (0.4, 0.3, 0.3) if TEMP_FITTED else (0.57, 0.43, 0.0)   # health score weights
STD_FLOOR = {"vib": 30.0, "temp": 2.0, "cur": 0.05}      # minimum spread so tiny noise is not "abnormal"
STD_REL = {"vib": 0.10, "temp": 0.0, "cur": 0.10}        # minimum spread as a fraction of the mean
PERSIST_WINDOW = 5                                       # readings used to confirm a status change
PERSIST_NEEDED = 3

TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT = os.getenv("TELEGRAM_CHAT_ID", "")

STATUS_NAMES = ["Normal", "Warning", "Critical"]

MACHINE = {
    "id": os.getenv("MACHINE_ID", "MOTOR_01"),
    "name": os.getenv("MACHINE_NAME", "DC gear motor test rig"),
    "type": os.getenv("MACHINE_TYPE", "TT gear motor, driven through an L298N driver"),
    "location": os.getenv("MACHINE_LOCATION", "Project lab"),
    "controller": "Arduino Nano (sensing) + NodeMCU ESP8266 (Wi-Fi gateway)",
    "sensors": [
        {"name": "Vibration", "part": "SW-420", "unit": "changes / s"},
        {"name": "Temperature", "part": "LM35DZ", "unit": "deg C"},
        {"name": "Current", "part": "ACS712 5A", "unit": "A"},
    ],
    "sample_interval_s": 2,
}
START_TIME = time.time()

# Data lifecycle: raw readings are kept RAW_DAYS, 1-minute averages ROLLUP_DAYS, faults and maintenance forever.
RAW_DAYS = float(os.getenv("RAW_DAYS", "7"))
ROLLUP_DAYS = float(os.getenv("ROLLUP_DAYS", "365"))
ARCHIVE_DIR = os.getenv("ARCHIVE_DIR", str(BASE / "archive"))     # set to "off" to skip the CSV archive
OFFLINE_AFTER = float(os.getenv("OFFLINE_AFTER", "20"))          # seconds without data before an offline alert
SERVICE_INTERVAL_H = float(os.getenv("SERVICE_INTERVAL_H", "50"))  # running hours between services
# Security: both are optional. Empty means open, which is fine on a private lab network.
API_KEY = os.getenv("API_KEY", "")          # the NodeMCU must send this in the X-API-Key header
ADMIN_PIN = os.getenv("ADMIN_PIN", "")      # without it the dashboard is view-only when set

app = FastAPI(title="IoT Machine Health")
_recent = {}                      # device_id -> deque of raw status codes
_recording = {"active": False, "device": None, "started": 0.0, "samples": []}
_lock = threading.Lock()


# ---------- Database ----------
def conn():
    c = sqlite3.connect(DB_PATH, timeout=10)
    c.row_factory = sqlite3.Row
    return c


def init_db():
    with closing(conn()) as c:
        c.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS readings(
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, device_id TEXT,
            vib REAL, temp REAL, current REAL, pwm INTEGER,
            score REAL, status TEXT, fault TEXT);
        CREATE INDEX IF NOT EXISTS idx_readings_ts ON readings(device_id, ts);
        CREATE TABLE IF NOT EXISTS baselines(
            device_id TEXT, bucket INTEGER, n INTEGER,
            vib_mean REAL, vib_std REAL, temp_mean REAL, temp_std REAL,
            cur_mean REAL, cur_std REAL, created REAL,
            PRIMARY KEY(device_id, bucket));
        CREATE TABLE IF NOT EXISTS faults(
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, device_id TEXT,
            fault_type TEXT, severity TEXT, score REAL, resolved_ts REAL);
        CREATE TABLE IF NOT EXISTS alerts(
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, device_id TEXT,
            status TEXT, message TEXT, acknowledged INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS maintenance(
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, device_id TEXT,
            technician TEXT, action TEXT, parts TEXT, cost REAL, notes TEXT,
            before_score REAL, after_score REAL, result TEXT);
        CREATE TABLE IF NOT EXISTS readings_1m(
            device_id TEXT, minute INTEGER, n INTEGER,
            vib_avg REAL, vib_max REAL, temp_avg REAL, temp_max REAL, cur_avg REAL, cur_max REAL,
            score_avg REAL, score_min REAL, worst INTEGER,
            PRIMARY KEY(device_id, minute));
        CREATE TABLE IF NOT EXISTS counters(
            device_id TEXT, key TEXT, value REAL DEFAULT 0, PRIMARY KEY(device_id, key));
        CREATE TABLE IF NOT EXISTS experiments(
            id INTEGER PRIMARY KEY AUTOINCREMENT, device_id TEXT, kind TEXT, note TEXT,
            start_ts REAL, end_ts REAL, detected_ts REAL, detected_status TEXT,
            false_alarms INTEGER DEFAULT 0, source TEXT);
        CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
        """)
        c.commit()


init_db()


# ---------- Models ----------
class Reading(BaseModel):
    device_id: str = "MOTOR_01"
    vib: float
    temp_c: float
    current_a: float
    pwm: int = 0
    age_s: float = 0.0     # how old this reading is (the gateway sets it when it resends buffered data)


class MaintenanceIn(BaseModel):
    device_id: str = "MOTOR_01"
    technician: str = ""
    action: str
    parts: str = ""
    cost: float = 0.0
    notes: str = ""


# ---------- Security, counters, meta ----------
_offline = {}                     # device_id -> True while no data is arriving


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def require_key(request: Request):
    if API_KEY and not _same(request.headers.get("x-api-key", ""), API_KEY):
        raise HTTPException(401, "Missing or wrong API key")


def is_admin(request: Request) -> bool:
    return (not ADMIN_PIN) or _same(request.headers.get("x-admin-pin", ""), ADMIN_PIN)


def require_admin(request: Request):
    if not is_admin(request):
        raise HTTPException(403, "This is a view-only link. Unlock the controls with the PIN to make changes.")


def bump(c, device, key, v):
    c.execute("INSERT INTO counters(device_id,key,value) VALUES(?,?,?) "
              "ON CONFLICT(device_id,key) DO UPDATE SET value=value+excluded.value", (device, key, v))


def counters_of(c, device):
    return {r["key"]: r["value"] for r in c.execute("SELECT key,value FROM counters WHERE device_id=?", (device,))}


def meta_get(c, key, default=None):
    r = c.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return r["value"] if r else default


def meta_set(c, key, value):
    c.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
              (key, str(value)))


# ---------- Scoring ----------
def bucket_of(pwm: int) -> int:
    return int((pwm + 25) // 50 * 50)


def clamp(x, lo=0.0, hi=1.0):
    return max(lo, min(hi, x))


def eff_std(std, mean, key):
    return max(std or 0.0, STD_REL[key] * abs(mean), STD_FLOOR[key])


def get_baseline(c, device, pwm):
    """Baseline for this PWM bucket, else the nearest bucket that has one."""
    rows = c.execute("SELECT * FROM baselines WHERE device_id=?", (device,)).fetchall()
    if not rows:
        return None, False
    b = bucket_of(pwm)
    exact = [r for r in rows if r["bucket"] == b]
    if exact:
        return exact[0], True
    return min(rows, key=lambda r: abs(r["bucket"] - b)), False


def classify_fault(zv, zt, zc, cur, pwm, base_cur_mean):
    vh = zv >= 2.5
    th = zt >= 2.5
    ch = zc >= 2.5
    if cur >= CURRENT_CRIT:
        return "Stall or severe overload (current above limit)"
    if pwm >= 100 and base_cur_mean and cur < 0.3 * base_cur_mean:
        return "Open circuit, loose wire or stalled supply (no current while driven)"
    if vh and ch:
        return "Shaft misalignment or bearing wear"
    if ch and th:
        return "Overload or bearing friction"
    if vh:
        return "Unbalance or loose mounting"
    if th:
        return "Poor cooling or slow overheating"
    if ch:
        return "Excess mechanical load"
    return ""


def evaluate(c, r: Reading):
    """Return (raw_code 0..2, score, fault, baseline_missing, info)."""
    base, exact = get_baseline(c, r.device_id, r.pwm)
    code_abs = 0
    if r.temp_c >= TEMP_CRIT or r.current_a >= CURRENT_CRIT:
        code_abs = 2
    elif r.temp_c >= TEMP_WARN:
        code_abs = 1

    if base is None:
        fault = classify_fault(0, 0, 0, r.current_a, r.pwm, None) if code_abs else ""
        score = {0: 100.0, 1: 70.0, 2: 30.0}[code_abs]
        return code_abs, score, fault, True, {}

    zv = (r.vib - base["vib_mean"]) / eff_std(base["vib_std"], base["vib_mean"], "vib")
    zt = (r.temp_c - base["temp_mean"]) / eff_std(base["temp_std"], base["temp_mean"], "temp")
    zc = (r.current_a - base["cur_mean"]) / eff_std(base["cur_std"], base["cur_mean"], "cur")

    fv = clamp((max(zv, 0) - 1) / 2)          # only higher-than-normal vibration is bad
    ft = clamp((max(zt, 0) - 1) / 2)          # only hotter-than-normal is bad
    fc = clamp((abs(zc) - 1) / 2)             # current too high OR too low is bad
    score = 100.0 * (1 - (W_VIB * fv + W_CUR * fc + W_TEMP * ft))

    code = 2 if score < 50 else (1 if score < 80 else 0)
    if max(zv, zt, abs(zc)) >= 6:        # extreme deviation from normal: Critical, score kept consistent
        code = 2
        score = min(score, 49.0)
    code = max(code, code_abs)
    if code_abs == 2:
        score = min(score, 40.0)

    fault = classify_fault(zv, zt, zc, r.current_a, r.pwm, base["cur_mean"]) if code >= 1 else ""
    return code, round(score, 1), fault, (not exact), {"zv": zv, "zt": zt, "zc": zc}


def confirm_status(device, raw):
    """Persistence rule: a worse status needs 3 of the last 5 readings."""
    dq = _recent.setdefault(device, deque(maxlen=PERSIST_WINDOW))
    dq.append(raw)
    if sum(1 for x in dq if x == 2) >= PERSIST_NEEDED:
        return 2
    if sum(1 for x in dq if x >= 1) >= PERSIST_NEEDED:
        return 1
    return 0


# ---------- Alerts ----------
def send_telegram(text):
    if not (TELEGRAM_TOKEN and TELEGRAM_CHAT):
        return
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
        data = urllib.parse.urlencode({"chat_id": TELEGRAM_CHAT, "text": text}).encode()
        urllib.request.urlopen(url, data=data, timeout=5)
    except Exception:
        pass


def handle_events(c, r, final, score, fault, now=None):
    """Log faults and alerts when the confirmed status changes."""
    now = now or time.time()
    last = c.execute("SELECT status FROM readings WHERE device_id=? ORDER BY id DESC LIMIT 1 OFFSET 1",
                     (r.device_id,)).fetchone()
    prev = STATUS_NAMES.index(last["status"]) if last and last["status"] in STATUS_NAMES else 0
    name = STATUS_NAMES[final]

    if final >= 1 and fault:
        open_f = c.execute("SELECT id FROM faults WHERE device_id=? AND fault_type=? AND resolved_ts IS NULL",
                           (r.device_id, fault)).fetchone()
        if not open_f:
            c.execute("INSERT INTO faults(ts,device_id,fault_type,severity,score) VALUES(?,?,?,?,?)",
                      (now, r.device_id, fault, name, score))
    if final == 0:
        c.execute("UPDATE faults SET resolved_ts=? WHERE device_id=? AND resolved_ts IS NULL",
                  (now, r.device_id))

    if final != prev:
        if final > prev:
            msg = f"{r.device_id}: status {name} (score {score:.0f})" + (f" - {fault}" if fault else "")
        else:
            msg = f"{r.device_id}: status improved to {name} (score {score:.0f})"
        c.execute("INSERT INTO alerts(ts,device_id,status,message) VALUES(?,?,?,?)",
                  (now, r.device_id, name, msg))
        threading.Thread(target=send_telegram, args=(msg,), daemon=True).start()
        if final > prev:                      # tie the alert to a running validation experiment
            exp = c.execute("SELECT * FROM experiments WHERE device_id=? AND end_ts IS NULL "
                            "ORDER BY id DESC LIMIT 1", (r.device_id,)).fetchone()
            if exp and exp["kind"] == "control":
                c.execute("UPDATE experiments SET false_alarms=false_alarms+1 WHERE id=?", (exp["id"],))
            elif exp and exp["detected_ts"] is None and exp["detected_status"] != "Already in alarm":
                c.execute("UPDATE experiments SET detected_ts=?, detected_status=? WHERE id=?",
                          (now, name, exp["id"]))


# ---------- API ----------
@app.get("/api/config")
def config():
    return {"temp_warn": TEMP_WARN, "temp_crit": TEMP_CRIT, "current_crit": CURRENT_CRIT}


def sensor_fault_reason(r, good):
    """Return a sentence if a reading is physically impossible (usually a loose or disconnected wire)."""
    if not (-5.0 <= r.temp_c <= 125.0):
        return "Temperature reading is impossible, check the LM35 wiring"
    if good is not None and abs(r.temp_c - good["temp"]) > 15.0 and r.pwm >= 0:
        return "Temperature jumped by more than 15 C between readings, check the LM35 connection"
    if r.current_a > 6.0:
        return "Current reading is out of range, check the ACS712 wiring"
    if r.vib < 0 or r.vib > 20000:
        return "Vibration reading is out of range, check the SW-420 wiring"
    return ""


def account(c, r, prev, now, key):
    """Add running time to the per-status counters (they survive the raw-data cleanup)."""
    if r.pwm <= 0 or not prev:
        return
    dt = now - prev["ts"]
    if 0 < dt <= 10:
        bump(c, r.device_id, "run_s", dt)
        bump(c, r.device_id, {"Normal": "normal_s", "Warning": "warning_s", "Critical": "critical_s"}.get(key, "fault_s"), dt)


def ingest(r: Reading):
    """Store one reading, score it and raise faults and alerts. Used by the hardware endpoint and by demo mode."""
    now = time.time() - max(0.0, min(r.age_s, 3600.0))
    if not TEMP_FITTED and r.device_id != DEMO_DEV:
        r.temp_c = 0.0                         # no temperature sensor: value is ignored and shown as "Not fitted"
    with _lock, closing(conn()) as c:
        prev = c.execute("SELECT ts,status FROM readings WHERE device_id=? ORDER BY id DESC LIMIT 1",
                         (r.device_id,)).fetchone()
        good = c.execute("SELECT ts,temp,score FROM readings WHERE device_id=? AND status NOT IN ('Baseline','Sensor fault') "
                         "ORDER BY id DESC LIMIT 1", (r.device_id,)).fetchone()
        reason = sensor_fault_reason(r, good if (good and now - good["ts"] < 60) else None)
        if reason:
            score = good["score"] if good else 100.0
            c.execute("INSERT INTO readings(ts,device_id,vib,temp,current,pwm,score,status,fault) "
                      "VALUES(?,?,?,?,?,?,?,?,?)",
                      (now, r.device_id, r.vib, r.temp_c, r.current_a, r.pwm, score, "Sensor fault", reason))
            if not prev or prev["status"] != "Sensor fault":
                msg = f"{r.device_id}: sensor fault, {reason}"
                c.execute("INSERT INTO alerts(ts,device_id,status,message) VALUES(?,?,?,?)",
                          (now, r.device_id, "Warning", msg))
                threading.Thread(target=send_telegram, args=(msg,), daemon=True).start()
            account(c, r, prev, now, "fault")
            c.commit()
            return {"status": "Sensor fault", "status_code": 1, "score": score, "fault": reason,
                    "sensor_fault": True}
        if _recording["active"] and _recording["device"] == r.device_id:
            _recording["samples"].append((bucket_of(r.pwm), r.vib, r.temp_c, r.current_a))
            c.execute("INSERT INTO readings(ts,device_id,vib,temp,current,pwm,score,status,fault) "
                      "VALUES(?,?,?,?,?,?,?,?,?)",
                      (now, r.device_id, r.vib, r.temp_c, r.current_a, r.pwm, 100, "Baseline", ""))
            c.commit()
            return {"status": "Baseline", "status_code": 0, "score": 100, "fault": "",
                    "recording": True, "samples": len(_recording["samples"])}

        raw, score, fault, missing, _ = evaluate(c, r)
        final = confirm_status(r.device_id, raw)
        c.execute("INSERT INTO readings(ts,device_id,vib,temp,current,pwm,score,status,fault) "
                  "VALUES(?,?,?,?,?,?,?,?,?)",
                  (now, r.device_id, r.vib, r.temp_c, r.current_a, r.pwm, score,
                   STATUS_NAMES[final], fault))
        account(c, r, prev, now, STATUS_NAMES[final])
        handle_events(c, r, final, score, fault, now)
        c.commit()
    return {"status": STATUS_NAMES[final], "status_code": final, "score": score,
            "fault": fault, "baseline_missing": missing}


@app.post("/api/readings", dependencies=[Depends(require_key)])
def post_reading(r: Reading):
    return ingest(r)


def priority_from(c, device):
    rows = c.execute("SELECT score, status FROM readings WHERE device_id=? AND status NOT IN ('Baseline','Sensor fault') "
                     "ORDER BY id DESC LIMIT 30", (device,)).fetchall()
    if not rows:
        return {"level": "None", "text": "No data yet", "slope": 0.0}
    scores = [r["score"] for r in reversed(rows)]
    status = rows[0]["status"]
    n = len(scores)
    slope = 0.0
    if n >= 5:
        xm = (n - 1) / 2
        ym = sum(scores) / n
        den = sum((i - xm) ** 2 for i in range(n))
        slope = sum((i - xm) * (s - ym) for i, s in enumerate(scores)) / den if den else 0.0
    latest = scores[-1]
    if status == "Critical" or latest < 50:
        return {"level": "High", "text": "High - inspect immediately", "slope": slope}
    if status == "Warning" or (latest < 90 and slope < -0.3):
        return {"level": "Medium", "text": "Medium - plan maintenance within 24 hours", "slope": slope}
    return {"level": "Low", "text": "Low - routine inspection", "slope": slope}


def why_of_latest(c, device, row):
    """Deviation of each sensor from its healthy baseline and how many score points it costs."""
    if row is None:
        return None
    base, exact = get_baseline(c, device, row["pwm"])
    if base is None:
        return None
    zv = (row["vib"] - base["vib_mean"]) / eff_std(base["vib_std"], base["vib_mean"], "vib")
    zt = (row["temp"] - base["temp_mean"]) / eff_std(base["temp_std"], base["temp_mean"], "temp")
    zc = (row["current"] - base["cur_mean"]) / eff_std(base["cur_std"], base["cur_mean"], "cur")
    pts = {"vib": 100 * W_VIB * clamp((max(zv, 0) - 1) / 2),
           "temp": 100 * W_TEMP * clamp((max(zt, 0) - 1) / 2),
           "cur": 100 * W_CUR * clamp((abs(zc) - 1) / 2)}
    return {"bucket": base["bucket"], "exact": bool(exact),
            "vib": {"mean": base["vib_mean"], "std": eff_std(base["vib_std"], base["vib_mean"], "vib"),
                    "z": round(zv, 2), "pts": round(pts["vib"], 1)},
            "temp": {"mean": base["temp_mean"], "std": eff_std(base["temp_std"], base["temp_mean"], "temp"),
                     "z": round(zt, 2), "pts": round(pts["temp"], 1)},
            "cur": {"mean": base["cur_mean"], "std": eff_std(base["cur_std"], base["cur_mean"], "cur"),
                    "z": round(zc, 2), "pts": round(pts["cur"], 1)}}


def trend_of(c, device):
    """Straight-line trend of the health score over the last few minutes, and when it would cross the limits."""
    rows = c.execute("SELECT ts,score FROM readings WHERE device_id=? AND status NOT IN ('Baseline','Sensor fault') "
                     "ORDER BY id DESC LIMIT 90", (device,)).fetchall()
    if len(rows) < 20:
        return None
    xs = [r["ts"] for r in reversed(rows)]
    ys = [r["score"] for r in reversed(rows)]
    if xs[-1] - xs[0] < 40:
        return None
    xm, ym = sum(xs) / len(xs), sum(ys) / len(ys)
    den = sum((x - xm) ** 2 for x in xs)
    slope = sum((x - xm) * (y - ym) for x, y in zip(xs, ys)) / den if den else 0.0   # points per second
    per_min = slope * 60
    latest = ys[-1]
    out = {"slope_per_min": round(per_min, 2), "to_warning_min": None, "to_critical_min": None}
    if per_min < -0.3:
        if latest >= 80:
            out["to_warning_min"] = round((latest - 80) / -per_min, 1)
        if latest >= 50:
            out["to_critical_min"] = round((latest - 50) / -per_min, 1)
    return out


@app.get("/api/live")
def live(device_id: str = "MOTOR_01"):
    with closing(conn()) as c:
        row = c.execute("SELECT * FROM readings WHERE device_id=? ORDER BY id DESC LIMIT 1",
                        (device_id,)).fetchone()
        nb = c.execute("SELECT COUNT(*) n FROM baselines WHERE device_id=?", (device_id,)).fetchone()["n"]
        total = c.execute("SELECT COUNT(*) n FROM readings WHERE device_id=?", (device_id,)).fetchone()["n"]
        pr = priority_from(c, device_id)
        al = c.execute("SELECT id,ts,status,message,acknowledged FROM alerts WHERE device_id=? ORDER BY id DESC LIMIT 1",
                       (device_id,)).fetchone()
        unacked = c.execute("SELECT COUNT(*) n FROM alerts WHERE device_id=? AND acknowledged=0 AND status!='Normal'",
                            (device_id,)).fetchone()["n"]
        why = why_of_latest(c, device_id, row)
        trend = trend_of(c, device_id)
    out = {"has_data": row is not None, "baselines": nb, "total_readings": total,
           "priority": pr, "recording": _recording["active"], "server_time": time.time(),
           "latest_alert": dict(al) if al else None, "unacked": unacked, "why": why, "trend": trend,
           "offline": bool(_offline.get(device_id))}
    if row:
        out["reading"] = {k: row[k] for k in row.keys()}
        out["age_s"] = time.time() - row["ts"]
    return out


@app.get("/api/history")
def history(device_id: str = "MOTOR_01", minutes: int = 15, limit: int = 1200):
    since = time.time() - minutes * 60 if minutes > 0 else 0
    with closing(conn()) as c:
        rows = c.execute("SELECT ts,vib,temp,current,pwm,score,status FROM readings "
                         "WHERE device_id=? AND ts>=? ORDER BY id DESC LIMIT ?",
                         (device_id, since, limit)).fetchall()
    return [dict(r) for r in reversed(rows)]


@app.get("/api/faults")
def faults(device_id: str = "MOTOR_01", limit: int = 50):
    with closing(conn()) as c:
        rows = c.execute("SELECT * FROM faults WHERE device_id=? ORDER BY id DESC LIMIT ?",
                         (device_id, limit)).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/alerts")
def alerts(device_id: str = "MOTOR_01", limit: int = 50):
    with closing(conn()) as c:
        rows = c.execute("SELECT * FROM alerts WHERE device_id=? ORDER BY id DESC LIMIT ?",
                         (device_id, limit)).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/alerts/{alert_id}/ack", dependencies=[Depends(require_admin)])
def ack_alert(alert_id: int):
    with closing(conn()) as c:
        c.execute("UPDATE alerts SET acknowledged=1 WHERE id=?", (alert_id,))
        c.commit()
    return {"ok": True}


# ---------- Baseline ----------
@app.get("/api/baseline")
def baseline_info(device_id: str = "MOTOR_01"):
    with closing(conn()) as c:
        rows = c.execute("SELECT * FROM baselines WHERE device_id=? ORDER BY bucket", (device_id,)).fetchall()
    return {"recording": _recording["active"], "samples": len(_recording["samples"]),
            "started": _recording["started"], "baselines": [dict(r) for r in rows]}


@app.post("/api/baseline/start", dependencies=[Depends(require_admin)])
def baseline_start(device_id: str = "MOTOR_01"):
    with _lock:
        _recording.update(active=True, device=device_id, started=time.time(), samples=[])
    return {"ok": True}


@app.post("/api/baseline/stop", dependencies=[Depends(require_admin)])
def baseline_stop():
    with _lock, closing(conn()) as c:
        if not _recording["active"]:
            raise HTTPException(400, "Baseline recording is not running")
        device = _recording["device"]
        groups = {}
        for b, v, t, i in _recording["samples"]:
            groups.setdefault(b, []).append((v, t, i))
        saved = []
        for b, vals in groups.items():
            if len(vals) < 5:
                continue
            n = len(vals)

            def stats(idx):
                xs = [x[idx] for x in vals]
                m = sum(xs) / n
                sd = (sum((x - m) ** 2 for x in xs) / max(n - 1, 1)) ** 0.5
                return m, sd

            vm, vs = stats(0)
            tm, ts_ = stats(1)
            cm, cs = stats(2)
            c.execute("INSERT OR REPLACE INTO baselines VALUES(?,?,?,?,?,?,?,?,?,?)",
                      (device, b, n, vm, vs, tm, ts_, cm, cs, time.time()))
            saved.append(b)
        c.commit()
        _recording.update(active=False, samples=[])
        _recent.pop(device, None)
    if not saved:
        raise HTTPException(400, "Not enough samples (need at least 5 readings at one speed). Record longer.")
    return {"ok": True, "buckets_saved": saved}


@app.post("/api/baseline/clear", dependencies=[Depends(require_admin)])
def baseline_clear(device_id: str = "MOTOR_01"):
    with closing(conn()) as c:
        c.execute("DELETE FROM baselines WHERE device_id=?", (device_id,))
        c.commit()
    _recent.pop(device_id, None)
    return {"ok": True}


# ---------- Maintenance ----------
@app.get("/api/maintenance")
def maintenance_list(device_id: str = "MOTOR_01"):
    with closing(conn()) as c:
        rows = c.execute("SELECT * FROM maintenance WHERE device_id=? ORDER BY id DESC", (device_id,)).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/maintenance", dependencies=[Depends(require_admin)])
def maintenance_add(m: MaintenanceIn):
    with closing(conn()) as c:
        last = c.execute("SELECT score FROM readings WHERE device_id=? AND status NOT IN ('Baseline','Sensor fault') "
                         "ORDER BY id DESC LIMIT 1", (m.device_id,)).fetchone()
        before = last["score"] if last else None
        cur = c.execute("INSERT INTO maintenance(ts,device_id,technician,action,parts,cost,notes,before_score) "
                        "VALUES(?,?,?,?,?,?,?,?)",
                        (time.time(), m.device_id, m.technician, m.action, m.parts, m.cost, m.notes, before))
        run_now = counters_of(c, m.device_id).get("run_s", 0.0)
        c.execute("INSERT INTO counters(device_id,key,value) VALUES(?,?,?) "
                  "ON CONFLICT(device_id,key) DO UPDATE SET value=excluded.value", (m.device_id, "maint_mark", run_now))
        c.commit()
        _recent.pop(m.device_id, None)       # start the status history fresh after maintenance
        return {"id": cur.lastrowid, "before_score": before}


@app.post("/api/maintenance/{mid}/verify", dependencies=[Depends(require_admin)])
def maintenance_verify(mid: int):
    with closing(conn()) as c:
        m = c.execute("SELECT * FROM maintenance WHERE id=?", (mid,)).fetchone()
        if not m:
            raise HTTPException(404, "Maintenance record not found")
        rows = c.execute("SELECT score,status FROM readings WHERE device_id=? AND ts>? AND status NOT IN ('Baseline','Sensor fault') "
                         "ORDER BY id DESC LIMIT 10", (m["device_id"], m["ts"])).fetchall()
        if len(rows) < 5:
            raise HTTPException(400, f"Need at least 5 readings after the maintenance (have {len(rows)}). "
                                     "Run the motor for a minute and try again.")
        avg = sum(r["score"] for r in rows) / len(rows)
        bad = any(r["status"] == "Critical" for r in rows)
        result = "Pass" if (avg >= 80 and not bad) else "Fail"
        c.execute("UPDATE maintenance SET after_score=?, result=? WHERE id=?", (round(avg, 1), result, mid))
        c.commit()
    return {"after_score": round(avg, 1), "result": result, "readings_used": len(rows)}


@app.get("/api/priority")
def priority(device_id: str = "MOTOR_01"):
    with closing(conn()) as c:
        return priority_from(c, device_id)


@app.post("/api/reset_data", dependencies=[Depends(require_admin)])
def reset_data(device_id: str = "MOTOR_01"):
    """Clear readings, faults and alerts (keeps baselines and maintenance records)."""
    with closing(conn()) as c:
        for t in ("readings", "faults", "alerts"):
            c.execute(f"DELETE FROM {t} WHERE device_id=?", (device_id,))
        c.commit()
    _recent.pop(device_id, None)
    return {"ok": True}


# ---------- Machine info ----------
@app.get("/api/machine")
def machine_info(device_id: str = "MOTOR_01"):
    with closing(conn()) as c:
        total = c.execute("SELECT COUNT(*) n FROM readings WHERE device_id=?", (device_id,)).fetchone()["n"]
        nb = c.execute("SELECT COUNT(*) n FROM baselines WHERE device_id=?", (device_id,)).fetchone()["n"]
    return {**MACHINE, "temp_warn": TEMP_WARN, "temp_crit": TEMP_CRIT, "current_crit": CURRENT_CRIT,
            "total_readings": total, "baselines": nb, "server_uptime_s": time.time() - START_TIME,
            "telegram": bool(TELEGRAM_TOKEN and TELEGRAM_CHAT), "raw_days": RAW_DAYS, "rollup_days": ROLLUP_DAYS,
            "offline_after_s": OFFLINE_AFTER, "service_interval_h": SERVICE_INTERVAL_H,
            "api_key": bool(API_KEY), "admin_pin": bool(ADMIN_PIN), "temp_fitted": TEMP_FITTED}


# ---------- Exports and report ----------
def _iso(ts):
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds") if ts else ""


def _cell(v):
    """Stop spreadsheet programs from running text that starts with = + - @ as a formula."""
    v = "" if v is None else v
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@"):
        return "'" + v
    return v


def _csv(header, rows, filename):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows(rows)
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@app.get("/api/export/readings.csv")
def export_readings(device_id: str = "MOTOR_01", minutes: int = 0):
    since = time.time() - minutes * 60 if minutes > 0 else 0
    with closing(conn()) as c:
        rows = c.execute("SELECT ts,vib,temp,current,pwm,score,status,fault FROM readings "
                         "WHERE device_id=? AND ts>=? ORDER BY id", (device_id, since)).fetchall()
    return _csv(["time", "vibration_changes_per_s", "temperature_c", "current_a", "pwm", "health_score",
                 "status", "fault"],
                [[_iso(r["ts"]), round(r["vib"], 1), round(r["temp"], 2), round(r["current"], 3), r["pwm"],
                  r["score"], r["status"], _cell(r["fault"])] for r in rows],
                f"{device_id}_readings.csv")


@app.get("/api/export/events.csv")
def export_events(device_id: str = "MOTOR_01"):
    with closing(conn()) as c:
        f = c.execute("SELECT * FROM faults WHERE device_id=?", (device_id,)).fetchall()
        a = c.execute("SELECT * FROM alerts WHERE device_id=?", (device_id,)).fetchall()
    rows = [(r["ts"], ["fault", _iso(r["ts"]), r["severity"], _cell(r["fault_type"]),
                       _iso(r["resolved_ts"]) if r["resolved_ts"] else "open"]) for r in f]
    rows += [(r["ts"], ["alert", _iso(r["ts"]), r["status"], _cell(r["message"]),
                        "acknowledged" if r["acknowledged"] else ""]) for r in a]
    rows.sort(key=lambda x: x[0])
    return _csv(["type", "time", "severity", "description", "resolved_or_ack"], [x[1] for x in rows],
                f"{device_id}_events.csv")


@app.get("/api/export/maintenance.csv")
def export_maintenance(device_id: str = "MOTOR_01"):
    with closing(conn()) as c:
        rows = c.execute("SELECT * FROM maintenance WHERE device_id=? ORDER BY id", (device_id,)).fetchall()
    return _csv(["time", "technician", "action", "parts", "cost", "notes", "score_before", "score_after",
                 "result"],
                [[_iso(r["ts"]), _cell(r["technician"]), _cell(r["action"]), _cell(r["parts"]), r["cost"],
                  _cell(r["notes"]), r["before_score"], r["after_score"], r["result"] or ""] for r in rows],
                f"{device_id}_maintenance.csv")


@app.get("/report", response_class=HTMLResponse)
def report(device_id: str = "MOTOR_01", minutes: int = 0):
    """Printable condition report. Use the browser's Print > Save as PDF."""
    e = html.escape
    since = time.time() - minutes * 60 if minutes > 0 else 0
    with closing(conn()) as c:
        rd = c.execute("SELECT ts,vib,temp,current,score,status FROM readings WHERE device_id=? AND ts>=? "
                       "AND status NOT IN ('Baseline','Sensor fault') ORDER BY id", (device_id, since)).fetchall()
        fl = c.execute("SELECT * FROM faults WHERE device_id=? ORDER BY id DESC LIMIT 30", (device_id,)).fetchall()
        al = c.execute("SELECT status,COUNT(*) n FROM alerts WHERE device_id=? GROUP BY status", (device_id,)).fetchall()
        mt = c.execute("SELECT * FROM maintenance WHERE device_id=? ORDER BY id DESC LIMIT 30", (device_id,)).fetchall()
        nb = c.execute("SELECT COUNT(*) n FROM baselines WHERE device_id=?", (device_id,)).fetchone()["n"]
        pr = priority_from(c, device_id)
    n = len(rd)
    if n:
        scores = [r["score"] for r in rd]
        last = rd[-1]
        counts = {k: sum(1 for r in rd if r["status"] == k) for k in STATUS_NAMES}
        stats = [("Readings in period", n), ("Period", f"{_iso(rd[0]['ts'])} to {_iso(last['ts'])}"),
                 ("Current status", f"{last['status']} (score {last['score']:.0f})"),
                 ("Average health score", f"{sum(scores) / n:.1f}"), ("Lowest health score", f"{min(scores):.0f}"),
                 ("Peak temperature", f"{max(r['temp'] for r in rd):.1f} deg C"),
                 ("Peak current", f"{max(r['current'] for r in rd):.2f} A"),
                 ("Peak vibration", f"{max(r['vib'] for r in rd):.0f} changes/s"),
                 ("Time in Normal / Warning / Critical",
                  " / ".join(f"{counts[k] * 100 // n}%" for k in STATUS_NAMES)),
                 ("Maintenance priority", pr["text"])]
        step = max(1, n // 300)
        pts = rd[::step]
        poly = " ".join(f"{i * 700 / max(len(pts) - 1, 1):.1f},{130 - s['score'] * 1.3:.1f}"
                        for i, s in enumerate(pts))
        chart = (f'<svg viewBox="0 0 700 130" width="100%" height="130" preserveAspectRatio="none"><rect width="700" height="130" fill="#f6f8fb"/>'
                 f'<line x1="0" x2="700" y1="{130 - 80 * 1.3}" y2="{130 - 80 * 1.3}" stroke="#d99100" stroke-dasharray="5 4"/>'
                 f'<line x1="0" x2="700" y1="{130 - 50 * 1.3}" y2="{130 - 50 * 1.3}" stroke="#d64541" stroke-dasharray="5 4"/>'
                 f'<polyline fill="none" stroke="#1f4e9c" stroke-width="2" points="{poly}"/></svg>')
    else:
        stats, chart = [("Readings in period", 0)], "<p>No readings recorded yet.</p>"

    def rows_html(items, cols):
        if not items:
            return '<tr><td colspan="%d">None recorded</td></tr>' % len(cols)
        return "".join("<tr>" + "".join(f"<td>{e(str(x))}</td>" for x in it) + "</tr>" for it in items)

    fault_rows = rows_html([(_iso(r["ts"]), r["fault_type"], r["severity"],
                             "Resolved " + _iso(r["resolved_ts"]) if r["resolved_ts"] else "Open") for r in fl], range(4))
    maint_rows = rows_html([(_iso(r["ts"]), r["technician"], r["action"], r["parts"],
                             "" if r["before_score"] is None else round(r["before_score"]),
                             "" if r["after_score"] is None else round(r["after_score"]),
                             r["result"] or "Not verified") for r in mt], range(7))
    alert_txt = ", ".join(f"{r['n']} {r['status']}" for r in al) or "none"
    stat_rows = "".join(f"<tr><th>{e(str(k))}</th><td>{e(str(v))}</td></tr>" for k, v in stats)
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>Condition report - {e(device_id)}</title>
<style>body{{font:14px/1.5 system-ui,Segoe UI,Arial,sans-serif;color:#1c2430;max-width:820px;margin:24px auto;padding:0 16px}}
h1{{font-size:22px;margin:0}}h2{{font-size:15px;margin:26px 0 8px;border-bottom:2px solid #1f4e9c;padding-bottom:4px}}
table{{width:100%;border-collapse:collapse}}th,td{{text-align:left;padding:6px 8px;border-bottom:1px solid #dde3ea;vertical-align:top}}
th{{width:42%;color:#55606e;font-weight:600}}.muted{{color:#6b7684}}button{{padding:8px 16px;font:inherit;cursor:pointer}}
@media print{{button{{display:none}}}}</style></head><body>
<button onclick="window.print()">Print / Save as PDF</button>
<h1>Machine condition report</h1>
<p class="muted">{e(MACHINE['name'])} &middot; {e(device_id)} &middot; generated {e(_iso(time.time()))}</p>
<h2>Machine</h2><table><tr><th>Type</th><td>{e(MACHINE['type'])}</td></tr>
<tr><th>Monitoring hardware</th><td>{e(MACHINE['controller'])}</td></tr>
<tr><th>Sensors</th><td>{e(', '.join(s['name'] + ' (' + s['part'] + ')' for s in MACHINE['sensors']))}</td></tr>
<tr><th>Limits</th><td>Temperature warning {TEMP_WARN:.0f} C, critical {TEMP_CRIT:.0f} C; current critical {CURRENT_CRIT} A</td></tr>
<tr><th>Healthy baseline recorded</th><td>{'Yes' if nb else 'No'}</td></tr></table>
<h2>Summary</h2><table>{stat_rows}</table>
<h2>Health score over the period</h2>{chart}
<p class="muted">Dashed lines: 80 (Warning below) and 50 (Critical below).</p>
<h2>Faults detected</h2><table><tr><th>Time</th><th>Fault</th><th>Severity</th><th>State</th></tr>{fault_rows}</table>
<p class="muted">Alerts raised: {e(alert_txt)}</p>
<h2>Maintenance and verification</h2><table><tr><th>Time</th><th>Technician</th><th>Action</th><th>Parts</th><th>Before</th><th>After</th><th>Result</th></tr>{maint_rows}</table>
</body></html>"""


# ---------- Demo mode ----------
# Plays realistic fault scenarios for a presentation. It uses its own device id (DEMO_MOTOR),
# so real baselines and readings from the hardware are never touched.
DEMO_DEV = "DEMO_MOTOR"
DEMO_MODES = {          # key: (label, vibration, temperature, current)
    "healthy": ("Healthy", 600, 34.0, 0.45),
    "early": ("Early warning", 780, 35.0, 0.47),
    "unbalance": ("Unbalance", 1100, 34.5, 0.47),
    "misalignment": ("Misalignment", 1000, 38.0, 0.80),
    "overload": ("Overload", 650, 44.0, 0.95),
    "overheat": ("Overheating", 610, 52.0, 0.50),
}
_demo = {"active": False, "ready": False, "stop": False, "mode": "healthy", "phase": "", "fix": None,
         "snap": False, "last_verify": None}
_demo_thread = None


def _demo_reading(vib, temp, cur):
    return Reading(device_id=DEMO_DEV, vib=max(0.0, random.gauss(vib, vib * 0.03 + 8)),
                   temp_c=random.gauss(temp, 0.15), current_a=max(0.0, random.gauss(cur, 0.015)), pwm=150)


def _demo_loop():
    try:
        with _lock, closing(conn()) as c:
            for t in ("readings", "faults", "alerts", "baselines", "maintenance", "experiments", "counters", "readings_1m"):
                c.execute(f"DELETE FROM {t} WHERE device_id=?", (DEMO_DEV,))
            c.commit()
        _recent.pop(DEMO_DEV, None)
        _, hv, ht, hc = DEMO_MODES["healthy"]
        _demo.update(phase="Learning the healthy baseline", ready=False)
        with _lock:
            _recording.update(active=True, device=DEMO_DEV, started=time.time(), samples=[])
        for _ in range(35):
            if _demo["stop"]:
                break
            ingest(_demo_reading(hv, ht, hc))
            time.sleep(0.15)
        try:
            baseline_stop()
        except HTTPException:
            pass
        vib, temp, cur = hv, ht, hc
        _demo["ready"] = True
        experiment_start(DEMO_DEV, "control", "Healthy run after the baseline", "demo")
        while not _demo["stop"]:
            label, tv, tt, tc = DEMO_MODES[_demo["mode"]]
            if _demo["snap"]:
                vib, temp, cur, _demo["snap"] = hv, ht, hc, False
            vib += (tv - vib) * 0.35
            cur += (tc - cur) * 0.35
            temp += (tt - temp) * 0.12
            ingest(_demo_reading(vib, temp, cur))
            _demo["phase"] = f"Live: {label}"
            fix = _demo["fix"]
            if fix:
                _demo["phase"] = "Maintenance done, verifying health"
                fix["left"] -= 1
                if fix["left"] <= 0:
                    try:
                        _demo["last_verify"] = maintenance_verify(fix["id"])
                    except HTTPException as ex:
                        _demo["last_verify"] = {"error": str(ex.detail)}
                    _demo["fix"] = None
            time.sleep(1.0)
    finally:
        with _lock:
            if _recording["active"] and _recording["device"] == DEMO_DEV:
                _recording.update(active=False, samples=[])
        _demo.update(active=False, ready=False, phase="", fix=None)


def _demo_state():
    return {"active": _demo["active"], "ready": _demo["ready"], "mode": _demo["mode"], "phase": _demo["phase"],
            "device_id": DEMO_DEV, "fixing": bool(_demo["fix"]), "last_verify": _demo["last_verify"],
            "modes": [{"key": k, "label": v[0]} for k, v in DEMO_MODES.items()]}


@app.get("/api/demo")
def demo_status():
    return _demo_state()


@app.post("/api/demo/start", dependencies=[Depends(require_admin)])
def demo_start():
    global _demo_thread
    if _recording["active"] and _recording["device"] != DEMO_DEV:
        raise HTTPException(409, "A real baseline recording is running. Stop it first.")
    if _demo["active"]:
        return _demo_state()
    _demo.update(active=True, ready=False, stop=False, mode="healthy", fix=None, snap=False,
                 last_verify=None, phase="Starting")
    _demo_thread = threading.Thread(target=_demo_loop, daemon=True)
    _demo_thread.start()
    return _demo_state()


@app.post("/api/demo/stop", dependencies=[Depends(require_admin)])
def demo_stop():
    _demo["stop"] = True
    if _demo_thread and _demo_thread.is_alive():
        _demo_thread.join(timeout=4)
    return _demo_state()


@app.post("/api/demo/mode/{mode}", dependencies=[Depends(require_admin)])
def demo_mode(mode: str):
    if mode not in DEMO_MODES:
        raise HTTPException(404, "Unknown scenario")
    if not (_demo["active"] and _demo["ready"]):
        raise HTTPException(400, "Demo is still learning the baseline. Wait a few seconds.")
    if mode != _demo["mode"]:
        experiment_start(DEMO_DEV, DEMO_KIND[mode], "Scenario button in demo mode", "demo")
    _demo.update(mode=mode, fix=None)
    return _demo_state()


@app.post("/api/demo/fix", dependencies=[Depends(require_admin)])
def demo_fix():
    if not (_demo["active"] and _demo["ready"]):
        raise HTTPException(400, "Demo is not ready yet.")
    m = maintenance_add(MaintenanceIn(device_id=DEMO_DEV, technician="Demo technician",
                                      action="Corrected the fault (balanced the wheel, tightened the mounting)",
                                      parts="None", cost=0.0, notes="Created by demo mode"))
    experiment_start(DEMO_DEV, "control", "Back to normal after maintenance", "demo")
    _demo.update(mode="healthy", snap=True, fix={"id": m["id"], "left": 10}, last_verify=None)
    return _demo_state()



# ---------- Data lifecycle: rollups, retention, archive ----------
def rollup_range(c, start_min, end_min):
    """Average raw readings into 1-minute rows for the whole minutes [start_min, end_min)."""
    c.execute("""INSERT OR REPLACE INTO readings_1m
        SELECT device_id, CAST(ts/60 AS INTEGER), COUNT(*),
               AVG(vib), MAX(vib), AVG(temp), MAX(temp), AVG(current), MAX(current),
               AVG(score), MIN(score),
               MAX(CASE status WHEN 'Critical' THEN 2 WHEN 'Warning' THEN 1 WHEN 'Sensor fault' THEN 1 ELSE 0 END)
        FROM readings WHERE ts>=? AND ts<? AND status!='Baseline'
        GROUP BY device_id, CAST(ts/60 AS INTEGER)""", (start_min * 60, end_min * 60))


def rollup_pass(c, now=None):
    now_min = int((now or time.time()) // 60)
    last = meta_get(c, "last_rolled")
    start = max(0, int(last) - 10) if last is not None else 0
    rollup_range(c, start, now_min)
    meta_set(c, "last_rolled", now_min - 1)


def lifecycle_run():
    """Roll up, archive and delete old data. Safe to run at any time."""
    now = time.time()
    deleted = rolled_deleted = 0
    archive_file = None
    with _lock, closing(conn()) as c:
        rollup_pass(c, now)
        cutoff = int((now - RAW_DAYS * 86400) // 60 * 60)           # whole minutes only
        n = c.execute("SELECT COUNT(*) n FROM readings WHERE ts<?", (cutoff,)).fetchone()["n"]
        if n:
            if ARCHIVE_DIR.lower() != "off":
                os.makedirs(ARCHIVE_DIR, exist_ok=True)
                archive_file = os.path.join(ARCHIVE_DIR, "readings_before_" +
                                            datetime.fromtimestamp(cutoff).strftime("%Y%m%d_%H%M") + ".csv.gz")
                with gzip.open(archive_file, "at", newline="") as f:
                    w = csv.writer(f)
                    if f.tell() == 0:
                        w.writerow(["time", "device", "vibration", "temperature_c", "current_a", "pwm",
                                    "score", "status", "fault"])
                    for r in c.execute("SELECT ts,device_id,vib,temp,current,pwm,score,status,fault "
                                       "FROM readings WHERE ts<? ORDER BY id", (cutoff,)):
                        w.writerow([_iso(r["ts"]), r["device_id"], r["vib"], r["temp"], r["current"], r["pwm"],
                                    r["score"], r["status"], r["fault"]])
            deleted = c.execute("DELETE FROM readings WHERE ts<?", (cutoff,)).rowcount
        rolled_deleted = c.execute("DELETE FROM readings_1m WHERE minute<?",
                                   (int((now - ROLLUP_DAYS * 86400) // 60),)).rowcount
        info = {"ts": now, "deleted_raw": deleted, "deleted_rollups": rolled_deleted, "archive": archive_file}
        meta_set(c, "last_cleanup", json.dumps(info))
        c.commit()
    if deleted > 5000:                                              # give the disk space back
        try:
            v = sqlite3.connect(DB_PATH, isolation_level=None, timeout=30)
            v.execute("VACUUM")
            v.close()
        except Exception:
            pass
    return info


@app.get("/api/storage")
def storage():
    with closing(conn()) as c:
        cnt = {t: c.execute(f"SELECT COUNT(*) n FROM {t}").fetchone()["n"]
               for t in ("readings", "readings_1m", "faults", "alerts", "maintenance", "experiments")}
        span = c.execute("SELECT MIN(ts) a, MAX(ts) b FROM readings").fetchone()
        last = meta_get(c, "last_cleanup")
        devices = c.execute("SELECT COUNT(DISTINCT device_id) n FROM readings").fetchone()["n"] or 1
    size = sum(os.path.getsize(f) for f in (DB_PATH, DB_PATH + "-wal") if os.path.exists(f))
    bytes_row = (size / cnt["readings"]) if cnt["readings"] > 2000 else 130.0
    per_day = 86400 / MACHINE["sample_interval_s"] * bytes_row / 1e6
    steady = RAW_DAYS * per_day + ROLLUP_DAYS * 1440 * 110 * devices / 1e6
    archive_n = len(os.listdir(ARCHIVE_DIR)) if os.path.isdir(ARCHIVE_DIR) else 0
    return {"counts": cnt, "db_mb": round(size / 1e6, 2), "oldest_raw": span["a"], "newest_raw": span["b"],
            "raw_days": RAW_DAYS, "rollup_days": ROLLUP_DAYS, "archive_dir": ARCHIVE_DIR, "archive_files": archive_n,
            "mb_per_day_raw": round(per_day, 1), "steady_state_mb": round(steady, 0),
            "last_cleanup": json.loads(last) if last else None}


@app.post("/api/storage/cleanup", dependencies=[Depends(require_admin)])
def storage_cleanup():
    return lifecycle_run()


@app.get("/api/history_rollup")
def history_rollup(device_id: str = "MOTOR_01", minutes: int = 1440, points: int = 900):
    """1-minute averages (grouped further if the range is long) for the long-range trend views."""
    now_min = int(time.time() // 60)
    since = now_min - minutes if minutes > 0 else 0
    with closing(conn()) as c:
        first = c.execute("SELECT MIN(minute) m FROM readings_1m WHERE device_id=? AND minute>=?",
                          (device_id, since)).fetchone()["m"]
        if first is None:
            return []
        step = max(1, -(-(now_min - first + 1) // points))
        rows = c.execute("""SELECT (minute/?)*? AS m, AVG(vib_avg) vib, AVG(temp_avg) temp, AVG(cur_avg) current,
                                   MIN(score_min) score, MAX(worst) worst
                            FROM readings_1m WHERE device_id=? AND minute>=? GROUP BY m ORDER BY m""",
                         (step, step, device_id, since)).fetchall()
    return [{"ts": r["m"] * 60, "vib": r["vib"], "temp": r["temp"], "current": r["current"],
             "score": r["score"], "worst": r["worst"]} for r in rows]


# ---------- Reliability numbers ----------
@app.get("/api/kpi")
def kpi(device_id: str = "MOTOR_01"):
    with closing(conn()) as c:
        k = counters_of(c, device_id)
        run = k.get("run_s", 0.0)
        faults = c.execute("SELECT COUNT(*) n, SUM(resolved_ts IS NULL) open_n, "
                           "AVG(CASE WHEN resolved_ts IS NOT NULL THEN resolved_ts-ts END) mttr "
                           "FROM faults WHERE device_id=?", (device_id,)).fetchone()
        lm = c.execute("SELECT ts,result FROM maintenance WHERE device_id=? ORDER BY id DESC LIMIT 1",
                       (device_id,)).fetchone()
        mcount = c.execute("SELECT COUNT(*) n FROM maintenance WHERE device_id=?", (device_id,)).fetchone()["n"]
    since = (run - k.get("maint_mark", 0.0)) / 3600
    return {"run_h": run / 3600, "normal_pct": (k.get("normal_s", 0) / run * 100) if run else None,
            "warning_pct": (k.get("warning_s", 0) / run * 100) if run else None,
            "critical_pct": (k.get("critical_s", 0) / run * 100) if run else None,
            "faults": faults["n"], "open_faults": faults["open_n"] or 0,
            "mttr_s": faults["mttr"], "mtbf_h": (run / 3600 / faults["n"]) if faults["n"] else None,
            "maintenance_count": mcount, "last_maintenance": dict(lm) if lm else None,
            "since_service_h": since, "service_interval_h": SERVICE_INTERVAL_H,
            "service_due_in_h": SERVICE_INTERVAL_H - since, "service_due": since >= SERVICE_INTERVAL_H}


# ---------- Validation experiments ----------
EXP_KINDS = {
    "control": "Healthy control run",
    "unbalance": "Unbalance (weight added to the wheel)",
    "overload": "Overload (light friction on the wheel)",
    "loose": "Loose mounting",
    "misalign": "Misalignment or bearing wear",
    "overheat": "Overheating (reduced cooling)",
    "early": "Developing fault",
}
DEMO_KIND = {"healthy": "control", "early": "early", "unbalance": "unbalance", "misalignment": "misalign",
             "overload": "overload", "overheat": "overheat"}


class ExperimentIn(BaseModel):
    device_id: str = "MOTOR_01"
    kind: str
    note: str = ""


def experiment_start(device, kind, note="", source="manual"):
    now = time.time()
    with _lock, closing(conn()) as c:
        c.execute("UPDATE experiments SET end_ts=? WHERE device_id=? AND end_ts IS NULL", (now, device))
        last = c.execute("SELECT status FROM readings WHERE device_id=? ORDER BY id DESC LIMIT 1", (device,)).fetchone()
        carry = kind != "control" and last is not None and last["status"] in ("Warning", "Critical")
        cur = c.execute("INSERT INTO experiments(device_id,kind,note,start_ts,source,detected_status) VALUES(?,?,?,?,?,?)",
                        (device, kind, note, now, source, "Already in alarm" if carry else None))
        c.commit()
    warn = ""
    if carry:
        warn = "The machine was already in " + last["status"] + " when this run started, so this run is not timed. Return to a healthy state between runs."
    return {"id": cur.lastrowid, "warning": warn}


@app.post("/api/experiments/start", dependencies=[Depends(require_admin)])
def experiment_start_api(e: ExperimentIn):
    if e.kind not in EXP_KINDS:
        raise HTTPException(400, "Unknown run type")
    return experiment_start(e.device_id, e.kind, e.note)


@app.post("/api/experiments/{eid}/end", dependencies=[Depends(require_admin)])
def experiment_end(eid: int):
    with _lock, closing(conn()) as c:
        c.execute("UPDATE experiments SET end_ts=? WHERE id=? AND end_ts IS NULL", (time.time(), eid))
        c.commit()
    return {"ok": True}


@app.get("/api/experiments")
def experiments(device_id: str = "MOTOR_01"):
    now = time.time()
    with closing(conn()) as c:
        rows = c.execute("SELECT * FROM experiments WHERE device_id=? ORDER BY id DESC LIMIT 100", (device_id,)).fetchall()
    out, delays, fault_runs, detected = [], [], 0, 0
    ctrl_runs, ctrl_s, false_alarms = 0, 0.0, 0
    for r in rows:
        end = r["end_ts"] or now
        d = (r["detected_ts"] - r["start_ts"]) if r["detected_ts"] else None
        out.append({"id": r["id"], "kind": r["kind"], "label": EXP_KINDS.get(r["kind"], r["kind"]), "note": r["note"],
                    "start_ts": r["start_ts"], "end_ts": r["end_ts"], "duration_s": end - r["start_ts"],
                    "detected_status": r["detected_status"], "delay_s": d, "false_alarms": r["false_alarms"],
                    "source": r["source"], "open": r["end_ts"] is None})
        if r["kind"] == "control":
            ctrl_runs += 1
            ctrl_s += end - r["start_ts"]
            false_alarms += r["false_alarms"]
        elif r["detected_status"] == "Already in alarm":
            pass                                   # started while already in alarm: shown, but not timed
        elif r["end_ts"] is not None or r["detected_ts"]:
            fault_runs += 1
            if d is not None:
                detected += 1
                delays.append(d)
    return {"kinds": EXP_KINDS, "runs": out,
            "summary": {"fault_runs": fault_runs, "detected": detected,
                        "rate": (detected / fault_runs * 100) if fault_runs else None,
                        "avg_delay_s": (sum(delays) / len(delays)) if delays else None,
                        "max_delay_s": max(delays) if delays else None,
                        "control_runs": ctrl_runs, "control_min": ctrl_s / 60, "false_alarms": false_alarms}}


@app.get("/api/export/experiments.csv")
def export_experiments(device_id: str = "MOTOR_01"):
    d = experiments(device_id)
    return _csv(["run_id", "type", "started", "ended", "duration_s", "detected_as", "detection_delay_s",
                 "false_alarms", "source", "note"],
                [[r["id"], _cell(r["label"]), _iso(r["start_ts"]), _iso(r["end_ts"]), round(r["duration_s"], 1),
                  r["detected_status"] or "", "" if r["delay_s"] is None else round(r["delay_s"], 1),
                  r["false_alarms"], r["source"], _cell(r["note"])] for r in reversed(d["runs"])],
                f"{device_id}_validation_runs.csv")


# ---------- Chart markers, devices, access ----------
@app.get("/api/markers")
def markers(device_id: str = "MOTOR_01", minutes: int = 15):
    since = time.time() - minutes * 60 if minutes > 0 else 0
    with closing(conn()) as c:
        al = c.execute("SELECT ts,status,message FROM alerts WHERE device_id=? AND ts>=? ORDER BY ts", (device_id, since)).fetchall()
        mt = c.execute("SELECT ts,action FROM maintenance WHERE device_id=? AND ts>=?", (device_id, since)).fetchall()
        ex = c.execute("SELECT start_ts ts,kind FROM experiments WHERE device_id=? AND start_ts>=?", (device_id, since)).fetchall()
    out = [{"ts": r["ts"], "kind": "alert", "level": r["status"], "label": r["message"]} for r in al]
    out += [{"ts": r["ts"], "kind": "maint", "level": "Normal", "label": "Maintenance: " + r["action"]} for r in mt]
    out += [{"ts": r["ts"], "kind": "run", "level": "Info", "label": "Run started: " + EXP_KINDS.get(r["kind"], r["kind"])} for r in ex]
    return sorted(out, key=lambda x: x["ts"])


@app.get("/api/devices")
def devices():
    with closing(conn()) as c:
        rows = c.execute("SELECT device_id, MAX(ts) last FROM readings WHERE device_id!=? GROUP BY device_id", (DEMO_DEV,)).fetchall()
    return [{"device_id": r["device_id"], "last": r["last"]} for r in rows]


@app.get("/api/auth")
def auth(request: Request):
    return {"pin_required": bool(ADMIN_PIN), "admin": is_admin(request), "key_required": bool(API_KEY)}


# ---------- Background watchdog ----------
def watchdog_tick():
    now = time.time()
    with closing(conn()) as c:
        rows = c.execute("SELECT device_id, MAX(ts) last FROM readings WHERE device_id!=? GROUP BY device_id", (DEMO_DEV,)).fetchall()
    for r in rows:
        age = now - r["last"]
        dev = r["device_id"]
        if age > OFFLINE_AFTER and age < 3600 and not _offline.get(dev):
            _offline[dev] = True
            msg = f"{dev}: no data for {age:.0f} s. The gateway, Wi-Fi or sensors may be offline."
            with _lock, closing(conn()) as c:
                c.execute("INSERT INTO alerts(ts,device_id,status,message) VALUES(?,?,?,?)", (now, dev, "Warning", msg))
                c.commit()
            threading.Thread(target=send_telegram, args=(msg,), daemon=True).start()
        elif age <= OFFLINE_AFTER and _offline.get(dev):
            _offline[dev] = False
            msg = f"{dev}: data is arriving again."
            with _lock, closing(conn()) as c:
                c.execute("INSERT INTO alerts(ts,device_id,status,message) VALUES(?,?,?,?)", (now, dev, "Normal", msg))
                c.commit()
            threading.Thread(target=send_telegram, args=(msg,), daemon=True).start()


def _housekeeping_loop():
    last_roll = last_clean = 0.0
    time.sleep(3)
    while True:
        try:
            watchdog_tick()
            t = time.time()
            if t - last_roll >= 60:
                with _lock, closing(conn()) as c:
                    rollup_pass(c)
                    c.commit()
                last_roll = t
            if t - last_clean >= 3600:
                lifecycle_run()
                last_clean = t
        except Exception:
            pass
        time.sleep(5)


threading.Thread(target=_housekeeping_loop, daemon=True).start()


# ---------- Dashboard ----------
app.mount("/static", StaticFiles(directory=str(BASE / "static")), name="static")


@app.get("/")
def index():
    return FileResponse(BASE / "static" / "index.html")


@app.get("/manager")
def manager():
    """Website-style dashboard for workers and managers (the technician panel is at /)."""
    return FileResponse(BASE / "static" / "manager.html")
