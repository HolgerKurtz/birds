# learning.md — Birds-on-a-Kindle, session handoff

Written 2026-06-25 after the first end-to-end deployment. Read this before the
"improvements" session so you don't re-derive what's already known. The system is
**live and working** on the Pi right now.

---

## What the project is
A Raspberry Pi listens for birds 24/7, identifies species, and a Gemini woodblock print
grows through the day with each new species, shown on a Kindle. Resets at midnight.
Original vision is in `GOAL.md`.

## Actual deployed architecture (differs from the original plan)
```
RØDE USB mic ─▶ BirdNET-Go (native arm64 binary, 24/7)   :8080 web UI + HTTP API + SQLite
                     │
              birdnet_poll.py  ──POST /detected──▶  app.py (Flask)   :8090
              (polls the detections API,                │ dedup per day
               skips non-bird classes)                  │ Gemini edits one scene.png
                                                         ▼  state/scene.png (+_eink)
                                                   Kindle: http://<pi>:8090/
```
Three **user systemd** services, all auto-start (linger on): `birdnet-go`, `birds`, `birds-poll`.

## The big divergence from the plan
The plan assumed BirdNET-Go's **webhook** would fire per detection. **It does not** — its
push-notification/webhook system is for *human alerts* (new-species, errors) and stayed silent
on ordinary detections (the health-check success misled us into thinking it worked). The fix
that actually works: **poll `GET /api/v2/detections/recent?numResults=N`** (clean JSON with
`id`, `commonName`, `scientificName`, `confidence`, `date`). That's what `birdnet_poll.py` does.
The webhook provider is still configured in BirdNET-Go but is now **vestigial** — consider
removing it to avoid confusion.

---

## Environment / access (so you don't rediscover it)
- **Pi:** `ssh admin@192.168.178.84` (key auth works from this Mac). Raspberry Pi 5, aarch64,
  Raspberry Pi OS (Debian 13), Python 3.13.5, 8 GB RAM. Sudo password is `password` (local Pi),
  but **you don't need sudo** — everything runs as user systemd services.
- **SSH from this harness requires `dangerouslyDisableSandbox: true`** on the Bash tool.
- **`systemctl --user` over SSH needs** `export XDG_RUNTIME_DIR=/run/user/1000` first.
- **Repo on Pi:** `~/Documents/birds` (git, `origin = github.com/HolgerKurtz/birds`, branch `main`).
  venv at `env/`. `.env` holds `GEMINI_API_KEY`. This is the **canonical, up-to-date** copy.
- **BirdNET-Go:** `~/birdnet-go/` (binary needs `LD_LIBRARY_PATH=$PWD`; ships
  `libtensorflowlite_c.so`, `libonnxruntime.so`). Config: `~/.config/birdnet-go/config.yaml`
  (edit with pyyaml load/dump, then `systemctl --user restart birdnet-go`). DB:
  `~/birdnet-go/birdnet.db`. Has a `.bak` of the original config.
- **Ports:** BirdNET-Go UI/API `:8080`, our app `:8090`.
- **Mics (`arecord -l`):** card 2 = MIC-Wireless, **card 3 = RØDE NT-USB Mini** (in use,
  config `device: ":3,0"`).
- **Logs:** `~/birds-app.log`, `~/birds-poll.log`, `~/birdnet-go/logs/*.log` (actions.log,
  analysis.log, notifications.log are the useful ones). No persistent journald for user units.
- **This Mac dir (`/Users/holgerkurtz/Skripte/birds`) is PARTIAL/STALE** — missing
  `birdnet_poll.py`, `deploy/`, and has the old README. Pull from GitHub or the Pi before editing.
- **Pushing:** the Pi has **no git credentials** (no token, no SSH key on GitHub). The user
  pushes manually. Commit locally; ask them to push, or have them paste a PAT.

## Current BirdNET-Go config state
- Location set to **Munich (48.1351, 11.582)**, `locationconfigured: true` → range filter
  dropped from 6522 global species to **~177 local**.
- `birdnet.threshold: 0.3` (eager). App `CONFIDENCE_THRESHOLD=0` so **BirdNET-Go is the sole
  confidence authority** (otherwise the app's 0.7 would drop 0.3–0.7 detections).
- `privacyfilter` and `dogbarkfilter`: **ON** (user re-enabled them).

## Key gotchas discovered
1. **Privacy filter is brutally aggressive** — discards any 3 s segment with a "human" score
   > 0.05. It blocked *all* phone-speaker bird audio during testing (everything scored faintly
   human). Real outdoor birds register, but it can also kill real birds. Big UX trade-off.
2. **BirdNET's model emits non-bird "species":** Siren, Human (vocal/non-vocal/whistle), Dog,
   Engine, Environmental, Fireworks, Gun, Noise, Power tools. First real test put **"Siren"** as
   the opening woodblock subject. `birdnet_poll.py` has a `NONBIRD` denylist — verify it covers
   the full BirdNET v2.4 non-bird label set (it may be incomplete).
3. **Gemini `gemini-3.1-flash-image`** works well; the edit path adds a bird into the existing
   scene and mostly preserves prior birds (~13 s/call, serial). Some **drift** of earlier birds
   between edits is expected (inherent to the evolving-scene approach the user chose over a grid).
4. **No Docker on the Pi** and Docker-on-Mac can't reach the mic anyway — the native binary was
   the right call.
5. tflite-runtime has no Apple-Silicon wheels and TF has no Python-3.14 wheels — only relevant
   if anyone tries the `birdnetlib`-in-Python path (we deliberately did **not**; BirdNET-Go owns
   inference).

---

## Improvement candidates for next session (not yet done)
**Reliability / ops**
- App runs on Flask's **dev server** (werkzeug warns). Fine for one Kindle, but consider
  `waitress` for robustness.
- Poller is fixed 10 s polling with `state/.poll_last_id`. Works, but consider tighter latency
  or de-risking the `date == today` filter around the midnight boundary.
- Midnight reset only triggers on a detection or the 5-min ticker — verify it actually fires on
  quiet nights and that the previous day archives correctly (`state/archive/`).
- Remove the now-unused BirdNET-Go webhook provider from the config.
- No tests for `birdnet_poll.py`; no failure alerting if Gemini or the API is down.

**Quality of the artwork**
- Revisit the **privacy-filter trade-off**: maybe disable it and rely solely on the poller's
  non-bird denylist (cleaner, fewer missed birds) — but confirm the denylist is complete.
- Low-confidence birds (down to 0.3) currently get painted; maybe a per-species floor.
- Evaluate **drift**: is the evolving-scene editing degrading earlier birds over a full day with
  many species? If so, reconsider per-species cached layers + server-side compositing.
- Confirm the actual **Kindle model/resolution** (currently 1072×1448 Paperwhite portrait) and
  whether the `EINK` grayscale+contrast output looks good on the real device. Colorsoft → `EINK=0`.

**Cost / scale**
- Gemini cost is ~$0.04 per *new species per day*; bounded but worth confirming the daily species
  count in practice (could be dozens in spring).

## Update 2026-06-25 — cost/cleanup pass (done)
Corrected cost: each Gemini edit is **~$0.05–0.07** (1K output ≈ $0.067, not $0.04). Cost ≈
new species painted/day. **Design principle (user's call):** detection quality lives in BirdNET-Go's **admin UI**, never in
our code. So we have **no** app-side confidence floor and **no** app-side debounce — BirdNET-Go's
`threshold` (admin UI) gates confidence and its **Filterstufe / "confirmations required"** setting
does the debounce. The app only owns what BirdNET-Go can't know about:
- **Cap** `MAX_SPECIES_PER_DAY=15` — the one cost lever that must be in code (BirdNET-Go has no idea
  how many Gemini images we've made). No calls past this many new species/day.
- Dedup per day (a species new to today) + rendering.
- **Output aspect** `GEMINI_ASPECT_RATIO=4:5` via `ImageConfig` (confirmed supported on the Pi's
  google-genai 2.10.0; defensive fallback kept). `KINDLE_HEIGHT` 1448→**1340** so the image fills
  width and clears the Kindle browser menu bar (was leaving ~0.5 cm side bars). Tune on-device.
Also: app runs under **waitress** now (not Flask dev server); `PORT` default 8080→8090; stale
"webhook" docstrings fixed; double manifest read collapsed. `process_detection` returns
`added`/`duplicate`/`capped`/`error`. Webhook provider still to be removed from the Pi's
BirdNET-Go config.
**DEPLOY GOTCHA:** waitress is not yet installed on the Pi — after `git pull` you MUST run
`./env/bin/pip install -r requirements.txt` before `systemctl --user restart birds`, or app.py
crashes on `import waitress`. Logic verified locally (stubbed Gemini); real Gemini call + Kindle
fit not yet verified on-device.

## How to verify it's alive next session
```
ssh admin@192.168.178.84 'export XDG_RUNTIME_DIR=/run/user/1000; systemctl --user is-active birdnet-go birds birds-poll'
ssh admin@192.168.178.84 'curl -s http://localhost:8080/api/v2/detections/recent?numResults=5'   # recent birds
ssh admin@192.168.178.84 'cat ~/Documents/birds/state/manifest.json'                              # today's species
# open http://192.168.178.84:8090/ to see the current print
```
