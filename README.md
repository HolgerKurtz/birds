# Birds on a Kindle

A Raspberry Pi listens for birds 24/7. Each new species heard that day is painted into a
single, growing Japanese woodblock print by Gemini, shown on a Kindle. At midnight the print
is archived and a fresh one begins.

```
RØDE USB mic ─▶ BirdNET-Go (24/7 detection)
                     │  SQLite + HTTP API (:8080)
                     ▼
              birdnet_poll.py  ──POST /detected──▶  app.py (Flask, :8090)
              (forwards new, real-bird                 │ dedup per day
               detections; skips Siren/Human/…)        │ Gemini edits scene.png
                                                        ▼
                                                 Kindle browser (auto-refresh)
```

Both heavy jobs run **off** the Pi'\''s CPU: detection is BirdNET-Go'\''s optimized inference
(~500 ms / 3 s segment), and image generation is the Gemini cloud API. The glue is event-light.

## Why a poller instead of BirdNET-Go'\''s webhook
BirdNET-Go'\''s push-notification/webhook system is built for *human alerts* (new-species,
errors) and does **not** fire on every detection. Its detections **HTTP API** lists every
approved detection with common name + confidence, so `birdnet_poll.py` polls that and forwards
new ones to the app. Reliable, needs no extra broker (no MQTT), and yields clean common names.

## Files
| file | role |
|------|------|
| `scene.py` | Gemini generate/edit, atomic save + backup, archive/reset, manifest. The testable core. |
| `app.py` | Flask: `/detected` intake, serial worker thread, midnight ticker, image serving. |
| `birdnet_poll.py` | Polls BirdNET-Go'\''s `/api/v2/detections`, skips non-bird classes, POSTs new birds to the app. |
| `templates/index.html` | Kindle-friendly full-bleed auto-refresh page. |
| `deploy/*.service` | systemd **user** unit templates for the three processes. |
| `state/` | runtime (gitignored): `scene.png`, `scene_eink.png`, `manifest.json`, `archive/`, `.poll_last_id`. |

---

## Raspberry Pi setup

### 1. The app
```bash
cd ~/Documents/birds
python3 -m venv env && ./env/bin/pip install -r requirements.txt
echo "GEMINI_API_KEY=YOUR_KEY" > .env          # required
```

### 2. BirdNET-Go (mic + detection)
Native arm64 binary (no Docker needed — Docker on a Pi cannot easily reach the USB mic):
```bash
mkdir -p ~/birdnet-go && cd ~/birdnet-go
curl -fsSL -o bng.tgz https://github.com/tphakala/birdnet-go/releases/latest/download/birdnet-go-linux-arm64.tar.gz
tar xzf bng.tgz && rm bng.tgz
LD_LIBRARY_PATH=$PWD ./birdnet-go serve        # first run generates the config, then Ctrl-C
```
Find your mic'\''s ALSA card with `arecord -l`, then edit `~/.config/birdnet-go/config.yaml`:
- `realtime.audio.sources[0].device: ":3,0"`  (`:card,device` — here card 3 = RØDE NT-USB Mini)
- `birdnet.latitude` / `birdnet.longitude` + `birdnet.locationconfigured: true`  (e.g. Munich 48.1351 / 11.582 → range-filters to ~177 local species)
- `birdnet.threshold: 0.3`  (lower = more eager)
- `realtime.privacyfilter` / `dogbarkfilter`: enabled by default; they discard human speech / dog barks. **Note:** the privacy filter is aggressive and will block bird audio played from a phone speaker — fine for live outdoor birds.

The app reads BirdNET-Go via its HTTP API on port **8080**; the app itself serves on **8090**.

### 3. Run all three as services (survive reboot, no root)
```bash
mkdir -p ~/.config/systemd/user
cp deploy/*.service ~/.config/systemd/user/
loginctl enable-linger            # start at boot without login
systemctl --user daemon-reload
systemctl --user enable --now birdnet-go birds birds-poll
```

### 4. Show it on the Kindle
Open the Kindle'\''s experimental browser at:
```
http://<pi-ip>:8090/
```
Auto-refreshes every 30 s; the print grows as new species are heard. Grayscale e-ink version is
served by default — for a Kindle Colorsoft set `EINK=0` in `deploy/birds.service`.

---

## Configuration (env, set in `deploy/birds.service`)
| var | default | meaning |
|-----|---------|---------|
| `GEMINI_API_KEY` | — | required (in `.env`) |
| `GEMINI_IMAGE_MODEL` | `gemini-3.1-flash-image` | image model |
| `PORT` | `8080` → set to `8090` | app web port (8080 is BirdNET-Go) |
| `CONFIDENCE_THRESHOLD` | `0.7` → set to `0` | let BirdNET-Go be the sole confidence authority |
| `REFRESH_SECONDS` | `30` | Kindle page refresh |
| `EINK` | `1` | also write grayscale, contrast-boosted image; `0` to serve color |

`birdnet_poll.py` env: `BNG_API`, `APP_URL`, `POLL_SECONDS` (defaults target localhost:8080/8090).

## Logs & troubleshooting
- App: `~/birds-app.log` · Poller: `~/birds-poll.log` · BirdNET-Go: `~/birdnet-go/logs/`
- Recent detections: `curl http://localhost:8080/api/v2/detections/recent`
- Missing obvious birds? Lower or disable `realtime.privacyfilter` in the BirdNET-Go config.
- Wrong/absent audio: re-check `arecord -l` and the `:card,device` string.

## Notes
- **Dedup:** the scene is edited only for a species *new to that day*; repeats cost nothing.
- **Resilience:** if a Gemini call fails, the previous scene is kept (atomic write + `scene.prev.png`).
- **Drift:** each new bird is an *edit* of one evolving image, so earlier birds can shift subtly —
  the trade-off for one cohesive scene rather than a tiled grid.
