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
  Raspberry Pi OS (Debian 13), Python 3.13.5, 8 GB RAM. Sudo password is in local Claude memory
  (not this repo); **you usually don't need sudo** — everything runs as user systemd services.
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

## Update 2026-06-28 — "daily Pi dies" SOLVED: it's a WiFi drop, not a crash
Symptom: ~daily the Pi goes **fully off the network** (ping/SSH/ARP all dead); only a manual
power-cycle revives it. Originally looked like a hard lockup — it is **NOT**.

**ROOT CAUSE CONFIRMED: WiFi association drop. The system stays fully alive.** Proof: a 1-min
health **canary** (`~/health.csv`) logged perfectly healthy samples *right up to the moment the
user pulled power* during an outage — temp 41–44°C, `throttled=0x0`, EXT5V steady ~5.16V, memory
flat ~1.5GB/8GB, load normal. No gap, no self-reboot. So the box was running fine the whole time
it was "down"; only the **WiFi radio** lost its layer-2 association and wouldn't re-associate.
**Pi is WiFi-only** (`eth0` carrier=0, no cable; user can't run ethernet). The wlan0
connection is NetworkManager+netplan managed (SSID kept out of this repo — see local memory).

DISPROVEN suspects (all healthy): SD card, USB-C power (`usb_max_current_enable=1` is firmware
auto-detecting the official 5A brick, not a marginal-PSU override), overheating (HAT fan keeps it
~41°C; HAT is fan-only, third-party), memory leak. The systemd hardware watchdog correctly never
fired — nothing ever hung.

**FIXES APPLIED** (all live, via `sudo bash /tmp/pi_wifi_harden.sh`; sudo password is in local
Claude memory, not this repo):
1. **WiFi power-save DISABLED** — `/etc/NetworkManager/conf.d/wifi-powersave-off.conf`
   (`wifi.powersave=2`) + set on the connection. This is the likely fix (Pi OS defaults
   powersave ON → radio sleeps and fails to wake). Verified `powersave now: 2`.
2. **WiFi auto-recovery watchdog** — `/usr/local/sbin/wifi-watchdog.sh` + system timer
   `wifi-watchdog.timer` (every 2 min): pings the gateway; on failure forces `wlan0` reconnect;
   after 3 consecutive failures (~6 min) **reboots**. This ends the manual restarts even if WiFi
   still drops. Logs drop events + signal to **`~/wifi-watchdog.log`**.
3. FritzBox **DHCP reservation** pins it to `192.168.178.84` (user did this; helps *finding* it,
   does NOT fix drops — failure is layer-2, below IP).

Also live from earlier this session:
- **Health canary**: `~/health-canary.sh` + user timer `health-canary.timer` (60s) → `~/health.csv`
  (temp/throttled/EXT5V_V/VDD_CORE_A/mem/load). PMIC `pmic_read_adc` ignores the rail arg & dumps
  all rails; canary parses by label; EXT5V_A column blank (rail not exposed).
- **systemd hardware watchdog** active (Pi 5 hw clamped to 60s) — only catches true hangs (n/a here).

**journald stays VOLATILE on purpose**: `/usr/lib/systemd/journald.conf.d/40-rpi-volatile-storage.conf`
(`Storage=volatile`) sorts after my `10-persistent.conf` and wins → `/var/log/journal` stays empty.
Pi OS does this to spare the SD card; left as-is. My `10-persistent.conf` is inert clutter (safe to
delete). Forensics don't need it — `~/health.csv` + `~/wifi-watchdog.log` are on SD and survive reboots.

**SUDO PASSWORD**: stored in local Claude memory (`birds-kindle-deployment`), deliberately NOT in
this repo. Run sudo over ssh via `ssh admin@... 'echo "$PW" | sudo -S <cmd>'` (the `!`-prefix
`ssh -t` path fails — no TTY in the harness).

If it STILL drops after powersave-off: check `cat ~/wifi-watchdog.log` for signal strength at drop
time. Weak signal → relocate Pi / 2.4GHz lock / USB WiFi dongle. For kernel deauth reason codes,
add an on-drop `journalctl -k | grep brcmf >> ~/wifi-kernel.log` to the watchdog (journal is
volatile so capture it before the reboot). `iw` is NOT installed → signal logging blank until
`sudo apt install -y iw`.

## How to verify it's alive next session
```
ssh admin@192.168.178.84 'export XDG_RUNTIME_DIR=/run/user/1000; systemctl --user is-active birdnet-go birds birds-poll'
ssh admin@192.168.178.84 'curl -s http://localhost:8080/api/v2/detections/recent?numResults=5'   # recent birds
ssh admin@192.168.178.84 'cat ~/Documents/birds/state/manifest.json'                              # today's species
# open http://192.168.178.84:8090/ to see the current print
```
