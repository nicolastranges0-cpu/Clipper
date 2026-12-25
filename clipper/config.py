"""Caricamento configurazione, percorsi e logging."""
from __future__ import annotations

import glob
import logging
import os
import shutil
import sys
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CLIPS_DIR = DATA / "clips"
TMP_DIR = DATA / "tmp"
DB_PATH = DATA / "clipper.db"
BROWSER_PROFILE = ROOT / "browser_profile"
LOG_PATH = DATA / "clipper.log"

for d in (DATA, CLIPS_DIR, TMP_DIR):
    d.mkdir(parents=True, exist_ok=True)

load_dotenv(ROOT / ".env")

# Nel cloud le chiavi stanno nei "network secrets": la variabile vale solo questa parola e l'intestazione
# Authorization la aggiunge il proxy di Anthropic, fuori dalla macchina. Così nessuno può leggere la chiave.
NETWORK_SECRET = "network-secret"


class Blocked(RuntimeError):
    """Un servizio indispensabile non risponde: il giro si ferma e i video restano in coda."""


_cfg: dict | None = None


def cfg() -> dict:
    global _cfg
    if _cfg is None:
        with open(ROOT / "config.yaml", encoding="utf-8") as f:
            _cfg = yaml.safe_load(f) or {}
        _cfg.setdefault("streamers", [])
        if _cfg["streamers"] is None:
            _cfg["streamers"] = []
    return _cfg


def setup_logging() -> logging.Logger:
    log = logging.getLogger("clipper")
    if log.handlers:
        return log
    log.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    fh = logging.FileHandler(LOG_PATH, encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # emoji nei titoli su console Windows
    except Exception:
        pass
    log.addHandler(fh)
    log.addHandler(sh)
    return log


log = setup_logging()

if os.name != "nt":  # sul cloud l'orologio è UTC: gli slot di pubblicazione sono in ora italiana
    import time

    os.environ["TZ"] = cfg().get("timezone") or "Europe/Rome"
    time.tzset()


def _ensure_ffmpeg_on_path():
    """yt-dlp cerca 'ffmpeg.exe' nel PATH per scaricare solo un pezzo di video: gli diamo quello di imageio."""
    if shutil.which("ffmpeg"):
        return
    import imageio_ffmpeg

    bin_dir = ROOT / ".venv" / "ffmpeg"
    target = bin_dir / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if not target.exists():
        bin_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(imageio_ffmpeg.get_ffmpeg_exe(), target)
    os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")


_ensure_ffmpeg_on_path()


def ffmpeg_exe() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def claude_exe() -> str:
    """Trova la CLI di Claude Code: PATH, npm globale o quella dell'app desktop."""
    cmd = cfg().get("judge", {}).get("claude_cmd", "auto")
    if cmd and cmd != "auto":
        return cmd
    found = shutil.which("claude")
    if found:
        return found
    appdata = os.environ.get("APPDATA", "")
    candidates = glob.glob(os.path.join(appdata, "Claude", "claude-code", "*", "*", "claude.exe"))
    # app Claude dal Microsoft Store: AppData virtualizzata in Packages\...\LocalCache
    local = os.environ.get("LOCALAPPDATA", "")
    candidates += glob.glob(os.path.join(local, "Packages", "AnthropicPBC.Claude_*", "LocalCache", "Roaming",
                                         "Claude", "claude-code", "*", "*", "claude.exe"))
    candidates += glob.glob(os.path.join(os.path.expanduser("~"), ".local", "bin", "claude*"))
    if candidates:
        return max(candidates, key=os.path.getmtime)
    raise RuntimeError(
        "CLI 'claude' non trovata. Installa con: npm i -g @anthropic-ai/claude-code "
        "oppure imposta judge.claude_cmd in config.yaml"
    )


# A priorità bassa ffmpeg resta fermo per minuti appena un altro programma usa la CPU (misurato il 25/12/2026):
# di base gira a priorità normale con pochi thread. BELOW_NORMAL_PRIORITY_CLASS solo se richiesto in config.
LOW_PRIORITY_FLAGS = 0x00004000 if os.name == "nt" and cfg().get("render", {}).get("low_priority") else 0
