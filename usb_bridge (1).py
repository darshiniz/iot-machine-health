"""
Backup gateway: reads the Nano over USB and posts each reading to the server.
Use it only if the Nano -> NodeMCU wire cannot be made reliable.

  pip install pyserial
  python usb_bridge.py COM9
  (close the Arduino Serial Monitor first; one program can hold the port)

Nano prints:  vib=16  temp=0.0  cur=0.237  pwm=150  status=0
"""
import json, re, sys, time, urllib.request, serial

PORT = sys.argv[1] if len(sys.argv) > 1 else "COM9"
URL = "http://localhost:8000/api/readings"
DEVICE = "MOTOR_01"
API_KEY = ""   # same as the server's API_KEY, or leave empty
pat = re.compile(r"vib=(-?[\d.]+)\s+temp=(-?[\d.]+)\s+cur=(-?[\d.]+)\s+pwm=(\d+)")

def post(v, t, a, p):
    body = json.dumps({"device_id": DEVICE, "vib": v, "temp_c": t, "current_a": a, "pwm": p, "age_s": 0}).encode()
    req = urllib.request.Request(URL, body, {"Content-Type": "application/json"})
    if API_KEY:
        req.add_header("X-API-Key", API_KEY)
    with urllib.request.urlopen(req, timeout=3) as r:
        reply = json.loads(r.read().decode())
        return reply.get("status_code", -1)

def run():
    ser = serial.Serial(PORT, 9600, timeout=2)
    print("Reading", PORT, "-> posting to", URL)
    while True:
        line = ser.readline().decode(errors="ignore").strip()
        if not line:
            print("(no data from the Nano for 2 s)")
            continue
        m = pat.search(line)
        if not m:
            print("Nano says:", line)
            continue
        v, t, a, p = float(m[1]), float(m[2]), float(m[3]), int(m[4])
        try:
            st = post(v, t, a, p)
            if st in (0, 1, 2):
                ser.write(str(st).encode())      # drives the rig's green / yellow / red lamps
            print("Sent", v, t, a, p, "status", st)
        except Exception as e:
            print("POST failed:", e)

while True:                      # reconnect automatically if the USB port drops
    try:
        run()
    except (serial.SerialException, OSError) as e:
        print("Serial problem:", e, "- retrying in 3 s")
        time.sleep(3)
    except KeyboardInterrupt:
        break