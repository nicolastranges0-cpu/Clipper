"""Utility: URL diretti degli stream (niente download completo) ed esecuzione ffmpeg."""
from __future__ import annotations

import subprocess

import yt_dlp

from .config import LOW_PRIORITY_FLAGS, ffmpeg_exe

# Opzioni comuni yt-dlp: Node.js risolve le challenge JS di YouTube (altrimenti mancano formati)
YDL_BASE = {"quiet": True, "no_warnings": True, "noprogress": True, "js_runtimes": {"node": {}},
            # piccola pausa tra le richieste: troppe in fila fanno scattare il blocco "not a bot" di YouTube
            "sleep_interval_requests": 1}

# Traccia audio ORIGINALE (language_preference>=10), mai i doppiaggi automatici di YouTube
ORIG = "[language_preference>=10]"
AUDIO_LIGHT = f"worstaudio{ORIG}/worstaudio[acodec!=none]/audio_only/worstaudio/worst"


def ydl(**extra) -> yt_dlp.YoutubeDL:
    return yt_dlp.YoutubeDL({**YDL_BASE, **extra})


def lang_code(info: dict) -> str | None:
    lang = (info.get("language") or "").split("-")[0].lower()
    return lang or None


def _headers_args(fmt: dict) -> list[str]:
    h = fmt.get("http_headers") or {}
    if not h:
        return []
    return ["-headers", "".join(f"{k}: {v}\r\n" for k, v in h.items())]


def stream_inputs(url: str, kind: str, max_height: int = 1080) -> list[list[str]]:
    """Ritorna una lista di argomenti input ffmpeg ([-headers .. -i url], ...).

    kind='audio' -> solo audio leggero; kind='video' -> video (+ audio separato se serve).
    """
    if kind == "audio":
        fmt = AUDIO_LIGHT
    else:
        fmt = (f"bestvideo[height<={max_height}][fps<=60][vcodec^=avc1]+bestaudio{ORIG}/"
               f"bestvideo[height<={max_height}][fps<=60][vcodec^=avc1]+bestaudio/"
               f"bestvideo[height<={max_height}]+bestaudio/best[height<={max_height}]/best")
    with ydl(format=fmt) as y:
        info = y.extract_info(url, download=False)
    formats = info.get("requested_formats") or [info]
    return [_headers_args(f) + ["-i", f["url"]] for f in formats]


def run_ffmpeg(args: list[str], cwd=None, timeout=None) -> subprocess.CompletedProcess:
    cmd = [ffmpeg_exe(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *args]
    p = subprocess.run(cmd, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                       creationflags=LOW_PRIORITY_FLAGS)
    if p.returncode != 0:
        raise RuntimeError("ffmpeg: " + p.stderr.decode("utf-8", "replace")[-1500:])
    return p


def popen_ffmpeg(args: list[str]) -> subprocess.Popen:
    cmd = [ffmpeg_exe(), "-nostdin", "-hide_banner", "-loglevel", "error", *args]
    return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            creationflags=LOW_PRIORITY_FLAGS)
