"""
Send fake sensor data to the backend so you can test the dashboard WITHOUT hardware.

    python simulate.py                       # full demo, 1 reading per second
    python simulate.py --interval 0.1        # fast demo
    python simulate.py --host http://192.168.1.50:8000

Sequence: record baseline -> healthy -> unbalance -> overload -> recovery.
"""
import argparse
import json
import random
import time
import urllib.request


def call(host, path, body=None, method="POST"):
    data = json.dumps(body).encode() if body is not None else (b"" if method == "POST" else None)
    req = urllib.request.Request(host + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read())


def reading(vib, temp, cur, pwm=150):
    return {"device_id": "MOTOR_01",
            "vib": max(0, random.gauss(vib, vib * 0.04 + 5)),
            "temp_c": random.gauss(temp, 0.2),
            "current_a": max(0, random.gauss(cur, 0.02)),
            "pwm": pwm}


def phase(host, name, n, vib, temp, cur, interval, pwm=150):
    print(f"\n== {name} ({n} readings) ==")
    last = None
    for i in range(n):
        last = call(host, "/api/readings", reading(vib, temp, cur, pwm))
        if i % 5 == 0 or i == n - 1:
            print(f"  {last['status']:<9} score={last['score']:<6} {last['fault']}")
        time.sleep(interval)
    return last


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="http://localhost:8000")
    ap.add_argument("--interval", type=float, default=1.0)
    a = ap.parse_args()
    h, dt = a.host, a.interval

    call(h, "/api/reset_data")
    call(h, "/api/baseline/clear")
    call(h, "/api/baseline/start")
    phase(h, "Recording baseline (healthy motor)", 40, 600, 34.0, 0.45, dt)
    print(call(h, "/api/baseline/stop"))

    phase(h, "Healthy", 15, 600, 34.0, 0.45, dt)
    phase(h, "Fault: unbalance (high vibration)", 15, 1100, 34.5, 0.47, dt)
    phase(h, "Fault: overload (high current and temperature)", 15, 650, 42.0, 0.95, dt)
    phase(h, "Maintenance done, back to normal", 15, 600, 35.0, 0.45, dt)

    m = call(h, "/api/maintenance", {"technician": "Demo", "action": "Removed weight, tightened mount",
                                      "parts": "-", "cost": 0, "notes": "simulated"})
    phase(h, "After maintenance", 12, 600, 35.0, 0.45, dt)
    print("\nVerify:", call(h, f"/api/maintenance/{m['id']}/verify"))


if __name__ == "__main__":
    main()
