#!/usr/bin/env python3
"""Poll BirdNET-Go's HTTP API for new detections and forward them to the birds app.

BirdNET-Go's push-notification webhook only fires for human-facing alerts (new
species, errors), not every detection. Its detections API lists every approved
detection with common name + confidence. We poll it and POST each new one
(today only, real birds only) to the app's /detected endpoint, which dedups per
day and grows the woodblock scene.
"""
import datetime, json, os, time, urllib.request

BNG_API = os.environ.get("BNG_API", "http://localhost:8080/api/v2/detections/recent?numResults=100")
APP_URL = os.environ.get("APP_URL", "http://localhost:8090/detected")
POLL_SECONDS = int(os.environ.get("POLL_SECONDS", "10"))
STATE = os.path.expanduser("~/Documents/birds/state/.poll_last_id")

# BirdNET's model emits non-bird "species" too; keep them out of the artwork.
NONBIRD = {
    "human vocal", "human non-vocal", "human whistle", "human", "dog", "engine",
    "environmental", "fireworks", "gun", "noise", "power tools", "siren",
}


def load_last():
    try:
        with open(STATE) as f:
            return int(f.read().strip())
    except Exception:
        return 0


def save_last(v):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        f.write(str(v))
    os.replace(tmp, STATE)


def get_json(url):
    with urllib.request.urlopen(url, timeout=8) as r:
        return json.loads(r.read().decode())


def post(species, conf):
    data = json.dumps({"commonName": species, "confidence": conf}).encode()
    req = urllib.request.Request(APP_URL, data=data,
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status


def is_bird(d):
    name = (d.get("commonName") or d.get("scientificName") or "").lower()
    return name and name not in NONBIRD


def main():
    last = load_last()
    print(f"poller start, last_id={last}, api={BNG_API}", flush=True)
    while True:
        try:
            today = datetime.date.today().isoformat()
            res = get_json(BNG_API)
            rows = res.get("data", res) if isinstance(res, dict) else res
            new = [d for d in rows if d.get("id", 0) > last and d.get("date") == today]
            for d in sorted(new, key=lambda x: x["id"]):
                sp = d.get("commonName") or d.get("scientificName")
                if not is_bird(d):
                    print(f"skip non-bird id={d['id']} {sp}", flush=True)
                    last = max(last, d["id"]); save_last(last)
                    continue
                try:
                    st = post(sp, d.get("confidence"))
                    print(f"forwarded id={d['id']} {sp} conf={d.get('confidence')} -> HTTP {st}", flush=True)
                except Exception as e:
                    print(f"post failed id={d['id']} {sp}: {e}", flush=True)
                    continue
                last = max(last, d["id"]); save_last(last)
        except Exception as e:
            print(f"poll error: {e}", flush=True)
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
