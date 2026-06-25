"""The evolving woodblock print.

Holds a single ``scene.png`` that grows through the day: the first bird of the
day is generated fresh, every subsequent *new* species is edited into the same
image. All Gemini work happens here so it can be exercised in isolation.

Heavy lifting (image generation) is done by the Gemini cloud API, never on the
Pi's CPU. Local work is one PIL decode + resize per new species.
"""

from __future__ import annotations

import io
import json
import logging
import os
import threading
from datetime import date
from pathlib import Path

from dotenv import load_dotenv
from PIL import Image, ImageEnhance
from google import genai
from google.genai import types

load_dotenv()
log = logging.getLogger("scene")

# --- configuration (env overridable) ---------------------------------------
MODEL = os.environ.get("GEMINI_IMAGE_MODEL", "gemini-3.1-flash-image")
STATE_DIR = Path(os.environ.get("STATE_DIR", Path(__file__).parent / "state"))
ARCHIVE_DIR = STATE_DIR / "archive"
SCENE = STATE_DIR / "scene.png"
SCENE_PREV = STATE_DIR / "scene.prev.png"
SCENE_EINK = STATE_DIR / "scene_eink.png"
MANIFEST = STATE_DIR / "manifest.json"

# Kindle display geometry. The browser's menu bar is always visible, so the
# usable viewport is shorter than the panel's 1448 px; 1340 px (≈4:5) fills the
# width without leaving side bars and clears the menu bar. Tune per device.
KINDLE_W = int(os.environ.get("KINDLE_WIDTH", "1072"))
KINDLE_H = int(os.environ.get("KINDLE_HEIGHT", "1340"))
# Gemini output aspect ratio (discrete; pick the nearest portrait to KINDLE_W:H).
ASPECT_RATIO = os.environ.get("GEMINI_ASPECT_RATIO", "4:5")
# Produce a grayscale, contrast-boosted copy for non-color e-ink screens.
MAKE_EINK = os.environ.get("EINK", "1") != "0"

# Cost levers (each Gemini edit is a paid image generation, ~$0.05-0.07).
MIN_DETECTIONS = int(os.environ.get("MIN_DETECTIONS", "2"))
MAX_SPECIES_PER_DAY = int(os.environ.get("MAX_SPECIES_PER_DAY", "15"))

STYLE = (
    "Japanese ukiyo-e mokuhanga woodblock print, muted traditional mineral "
    "pigments, visible woodgrain texture and paper grain, flat layered "
    "composition, delicate keyline outlines, portrait orientation"
)
BASE_PROMPT = (
    f"A {STYLE}. A single {{species}} bird perched among foliage, plenty of "
    "open background space (sky, branches, empty paper) so more birds can be "
    "added later. No text, no signature, no border."
)
EDIT_PROMPT = (
    "Add a {species} bird to this woodblock print. Match the existing style, "
    "palette, line weight and composition exactly. Place it in an empty area "
    "of the scene. Do NOT alter, move, recolor or remove any bird, branch or "
    "element already present. No text, no signature."
)

_lock = threading.Lock()
_client: genai.Client | None = None


def _get_client() -> genai.Client:
    global _client
    if _client is None:
        api_key = os.environ.get("GEMINI_API_KEY")
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is not set (see .env)")
        _client = genai.Client(api_key=api_key)
    return _client


def _ensure_dirs() -> None:
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)


# --- manifest (source of truth for "what's in today's scene") ----------------
def load_manifest() -> dict:
    if MANIFEST.exists():
        try:
            return json.loads(MANIFEST.read_text())
        except (json.JSONDecodeError, OSError):
            log.warning("manifest unreadable, starting fresh")
    return {"date": date.today().isoformat(), "species": [], "counts": {}}


def save_manifest(m: dict) -> None:
    _ensure_dirs()
    tmp = MANIFEST.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(m, indent=2))
    os.replace(tmp, MANIFEST)


# --- image helpers -----------------------------------------------------------
def _extract_image(response) -> Image.Image | None:
    """Pull the first inline image out of a Gemini response, or None."""
    candidates = getattr(response, "candidates", None) or []
    for cand in candidates:
        content = getattr(cand, "content", None)
        for part in getattr(content, "parts", None) or []:
            inline = getattr(part, "inline_data", None)
            if inline and inline.data:
                return Image.open(io.BytesIO(inline.data)).convert("RGB")
    return None


def _save_atomic(img: Image.Image) -> None:
    """Resize to the Kindle, write atomically, keep the previous scene as backup."""
    _ensure_dirs()
    img = img.resize((KINDLE_W, KINDLE_H), Image.LANCZOS)
    if SCENE.exists():
        SCENE.replace(SCENE_PREV)  # current -> backup
    tmp = SCENE.with_suffix(".png.tmp")
    img.save(tmp, "PNG")
    os.replace(tmp, SCENE)
    if MAKE_EINK:
        gray = ImageEnhance.Contrast(img.convert("L")).enhance(1.3)
        tmp_e = SCENE_EINK.with_suffix(".png.tmp")
        gray.save(tmp_e, "PNG")
        os.replace(tmp_e, SCENE_EINK)


def _gen_config() -> "types.GenerateContentConfig":
    """Request IMAGE output at the Kindle's portrait aspect ratio.

    Matching the aspect ratio up front makes the resize in ``_save_atomic``
    near-lossless and avoids the model defaulting to a square (which then has to
    be squashed into portrait). Built defensively so an older google-genai that
    lacks ImageConfig still works (we just drop the aspect hint).
    """
    kwargs = {"response_modalities": ["IMAGE"]}
    try:
        kwargs["image_config"] = types.ImageConfig(aspect_ratio=ASPECT_RATIO)
    except (AttributeError, TypeError):
        log.warning("google-genai has no ImageConfig(aspect_ratio); omitting it")
    return types.GenerateContentConfig(**kwargs)


def _generate(contents) -> bool:
    """Call Gemini, save the returned image atomically. Returns success."""
    try:
        response = _get_client().models.generate_content(
            model=MODEL,
            contents=contents,
            config=_gen_config(),
        )
    except Exception:  # noqa: BLE001 - never let a bad API call kill the worker
        log.exception("Gemini request failed; keeping previous scene")
        return False
    img = _extract_image(response)
    if img is None:
        log.error("Gemini returned no image; keeping previous scene")
        return False
    _save_atomic(img)
    return True


# --- public API --------------------------------------------------------------
def generate_first(species: str) -> bool:
    """First bird of the day: a fresh scene from the base prompt."""
    log.info("generating first scene for %s", species)
    return _generate([BASE_PROMPT.format(species=species)])


def add_species(species: str) -> bool:
    """Edit the current scene to add a new species, preserving what's there."""
    if not SCENE.exists():
        return generate_first(species)
    log.info("adding %s to scene", species)
    base = Image.open(SCENE).convert("RGB")
    return _generate([EDIT_PROMPT.format(species=species), base])


def reset(today: str | None = None) -> None:
    """Archive the current scene and start a blank day."""
    today = today or date.today().isoformat()
    m = load_manifest()
    if SCENE.exists():
        ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
        SCENE.replace(ARCHIVE_DIR / f"{m.get('date', 'unknown')}.png")
    for f in (SCENE_PREV, SCENE_EINK):
        f.unlink(missing_ok=True)
    save_manifest({"date": today, "species": [], "counts": {}})
    log.info("scene reset for %s", today)


def roll_day_if_needed() -> dict:
    """Archive + reset if the manifest is from a previous day. Returns today's manifest."""
    today = date.today().isoformat()
    m = load_manifest()
    if m.get("date") != today:
        reset(today)
        m = load_manifest()
    return m


def process_detection(species: str) -> str:
    """Count, debounce, cap, dedup + grow the scene.

    Returns 'added' | 'duplicate' | 'pending' | 'capped' | 'error'. Each 'added'
    is one paid Gemini call; 'pending'/'capped'/'duplicate' cost nothing.
    """
    species = species.strip()
    if not species:
        return "error"
    with _lock:
        m = roll_day_if_needed()
        if species in m["species"]:
            return "duplicate"
        counts = m.setdefault("counts", {})
        counts[species] = counts.get(species, 0) + 1
        # Debounce: real birds repeat; a one-off detection is usually a false positive.
        if counts[species] < MIN_DETECTIONS:
            save_manifest(m)
            return "pending"
        # Cap: the scene is visually full; stop paying for more species today.
        if len(m["species"]) >= MAX_SPECIES_PER_DAY:
            save_manifest(m)
            return "capped"
        ok = generate_first(species) if not m["species"] else add_species(species)
        if not ok:
            save_manifest(m)  # keep the count so the next detection retries
            return "error"
        m["species"].append(species)
        save_manifest(m)
        return "added"
