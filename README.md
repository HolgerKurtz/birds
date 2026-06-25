# Birds on a Kindle

A Raspberry Pi listens for birds 24/7. Each new species heard that day is painted
into a single, growing Japanese woodblock print, shown on a Kindle. At midnight the
print is archived and a fresh one begins.

```
USB mic ──▶ BirdNET-Go (24/7)  ──webhook POST /detected──▶  this app (one Python process)
                                                              │  dedup → Gemini edits scene.png
                                                              ▼
                                                       Kindle browser (auto-refresh)
```

Both heavy jobs run **off** the Pi's CPU: detection is BirdNET-Go's optimized inference
(~500 ms / 3 s segment on a Pi 3B+), and image generation is the Gemini cloud API. This
app is event-driven and mostly idle.

## Files
| file | role |
|------|------|
| `scene.py` | Gemini generate/edit, atomic save + backup, archive/reset, manifest. The testable core. |
| `app.py` | Flask: `/detected` webhook, serial worker thread, midnight ticker, image serving. |
| `templates/index.html` | Kindle-friendly full-bleed auto-refresh page. |
| `state/` | runtime: `scene.png`, `scene.prev.png`, `scene_eink.png`, `manifest.json`, `archive/`. |

## Setup

### 1. This app
```bash
pip install -r requirements.txt
# .env already holds GEMINI_API_KEY
python app.py            # serves on :8080
```
Point the Kindle's experimental browser at `http://<pi-ip>:8080/`.

Test the full Gemini → save → serve path without a live bird:
```bash
python app.py --mock "European Robin"   # one detection, then exits
# or, while the server runs, open:  http://<pi-ip>:8080/mock?species=Blue%20Tit
```

### 2. BirdNET-Go (detection)
Install per https://github.com/tphakala/birdnet-go (Docker or binary). In its web UI:
- set the **microphone** input, your **location** (species filtering) and a confidence floor;
- add a **webhook action** that fires on detection:
  - URL: `http://localhost:8080/detected`
  - method: `POST`, content-type `application/json`
  - body must include the species common name and confidence, e.g.
    ```json
    {"commonName": "{{.CommonName}}", "confidence": {{.Confidence}}}
    ```
    (`/detected` also accepts `common_name` / `species` and form-encoded bodies.)

### 3. Run as services (survive reboot)
Run BirdNET-Go and this app as `systemd` services with `Restart=on-failure`. No cron is
needed — the midnight reset is handled in-process.

## Configuration (env / `.env`)
| var | default | meaning |
|-----|---------|---------|
| `GEMINI_API_KEY` | — | required |
| `GEMINI_IMAGE_MODEL` | `gemini-3.1-flash-image` | image model |
| `PORT` | `8080` | web server port |
| `CONFIDENCE_THRESHOLD` | `0.7` | drop detections below this |
| `REFRESH_SECONDS` | `30` | Kindle page refresh interval |
| `KINDLE_WIDTH` / `KINDLE_HEIGHT` | `1072` / `1448` | output resolution (Paperwhite portrait) |
| `EINK` | `1` | also produce a grayscale, contrast-boosted image; `0` to disable |

With `EINK=1` the page serves the grayscale copy (best for non-color e-ink); the color
`scene.png` is always kept as the source.

## Notes
- **Dedup:** the scene is edited only for a species *new to that day*. Same bird again = no call.
- **Resilience:** if a Gemini call fails or returns no image, the previous scene is kept
  (`scene.prev.png` backup, atomic writes) and the worker logs and continues.
- **Drift:** because each new bird is an *edit* of one evolving image, earlier birds can shift
  subtly between edits — the trade-off for one cohesive scene rather than a tiled grid.
