"""Local web app: receive BirdNET-Go detections, grow the scene, serve it.

One process, event-driven and mostly asleep:
- POST /detected  : birdnet_poll.py posts each new detection here. Trivial + fast:
                    confidence-floor check + enqueue (debounce/cap live in scene.py).
- background worker: single thread, pops the queue, edits the scene serially.
- ticker thread   : every few minutes, triggers a midnight reset check.
- GET /           : Kindle auto-refresh page.
- GET /scene.png  : the current collection image (no-store so e-ink repaints).
"""

from __future__ import annotations

import argparse
import logging
import os
import queue
import threading
import time

from dotenv import load_dotenv
from flask import Flask, render_template, request, send_file

import scene

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
log = logging.getLogger("app")

PORT = int(os.environ.get("PORT", "8090"))  # 8080 is BirdNET-Go's own port
CONFIDENCE_THRESHOLD = float(os.environ.get("CONFIDENCE_THRESHOLD", "0.7"))
REFRESH_SECONDS = int(os.environ.get("REFRESH_SECONDS", "30"))
TICK_SECONDS = int(os.environ.get("TICK_SECONDS", "300"))

app = Flask(__name__)
_q: "queue.Queue[str | None]" = queue.Queue()  # species name, or None = day-roll tick


# --- detection intake --------------------------------------------------------
def _field(data: dict, *names: str):
    for n in names:
        if n in data and data[n] not in (None, ""):
            return data[n]
    return None


@app.post("/detected")
def detected():
    """Detection intake (posted by birdnet_poll.py). Tolerant of field naming."""
    data = request.get_json(silent=True) or request.form.to_dict() or {}
    species = _field(data, "commonName", "common_name", "CommonName", "species", "Species")
    if not species:
        return {"error": "no species in payload"}, 400
    conf = _field(data, "confidence", "Confidence", "score")
    try:
        if conf is not None and float(conf) < CONFIDENCE_THRESHOLD:
            return {"status": "below_threshold"}, 200
    except (TypeError, ValueError):
        pass  # unparseable confidence -> accept rather than drop
    _q.put(str(species))
    return {"status": "queued", "species": species}, 200


@app.get("/mock")
def mock():
    """Test hook: /mock?species=Chaffinch  or  /mock?reset=1"""
    if request.args.get("reset"):
        scene.reset()
        return {"status": "reset"}, 200
    species = request.args.get("species", "European Robin")
    _q.put(species)
    return {"status": "queued", "species": species}, 200


# --- display -----------------------------------------------------------------
@app.get("/")
def index():
    return render_template(
        "index.html",
        token=int(time.time()),
        refresh=REFRESH_SECONDS,
        eink=scene.MAKE_EINK,
    )


def _serve(path):
    if not path.exists():
        return ("No birds yet today.", 200, {"Content-Type": "text/plain"})
    resp = send_file(path, mimetype="image/png")
    resp.headers["Cache-Control"] = "no-store, must-revalidate"
    return resp


@app.get("/scene.png")
def scene_png():
    return _serve(scene.SCENE)


@app.get("/scene_eink.png")
def scene_eink_png():
    return _serve(scene.SCENE_EINK)


# --- background threads ------------------------------------------------------
def worker():
    while True:
        item = _q.get()
        try:
            if item is None:
                scene.roll_day_if_needed()
            else:
                log.info("detection %s -> %s", item, scene.process_detection(item))
        except Exception:  # noqa: BLE001 - keep the worker alive no matter what
            log.exception("worker failed processing %r", item)
        finally:
            _q.task_done()


def ticker():
    """Enqueue a periodic day-roll check so midnight reset happens without traffic."""
    while True:
        time.sleep(TICK_SECONDS)
        _q.put(None)


def start_threads():
    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=ticker, daemon=True).start()


# Start workers on import so they run under any WSGI server too.
start_threads()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mock", metavar="SPECIES", help="inject one detection and exit")
    args = parser.parse_args()
    if args.mock:
        print(scene.process_detection(args.mock))
    else:
        from waitress import serve  # production WSGI server (Flask's dev server warns)

        log.info("serving on :%d", PORT)
        serve(app, host="0.0.0.0", port=PORT)
