"""Step 2 - segnali leggeri: densità chat + volume audio, secondo per secondo.

L'audio originale (traccia più leggera, mai i doppiaggi) viene scaricato, analizzato a 4 kHz e cancellato a fine video.
"""
from __future__ import annotations

import os
import time

import numpy as np

from .config import cfg, log
from .media import AUDIO_LIGHT, lang_code, popen_ffmpeg, ydl


def _youtube_chat(url: str):
    """Replay chat YouTube tramite yt-dlp (sottotitolo 'live_chat', JSON per riga)."""
    import json

    import subprocess
    import sys

    from .config import TMP_DIR

    # processo separato con tempo massimo: le live enormi (milioni di messaggi) non bloccano il PC
    limit = cfg()["signals"]["chat_timeout_sec"]
    out = TMP_DIR / "chat_%(id)s"
    cmd = [sys.executable, "-m", "yt_dlp", "--quiet", "--no-warnings", "--skip-download",
           "--write-subs", "--sub-langs", "live_chat", "--js-runtimes", "node",
           "--print", "after_video:%(id)s", "-o", str(out), url]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        stdout, _ = proc.communicate(timeout=limit)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        for f in TMP_DIR.glob("chat_*.live_chat.json*"):
            f.unlink(missing_ok=True)
        raise RuntimeError(f"chat troppo lunga (oltre {limit // 60} minuti di download)")
    vid = stdout.decode("utf-8", "replace").strip().splitlines()[-1] if stdout.strip() else ""
    path = TMP_DIR / f"chat_{vid}.live_chat.json"
    if not vid or not path.exists():
        raise RuntimeError("nessun replay chat (video non live o chat disattivata)")
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    d = json.loads(line)
                    r = d.get("replayChatItemAction") or {}
                    t = int(r.get("videoOffsetTimeMsec", -1000)) / 1000
                    for a in r.get("actions") or []:
                        item = (a.get("addChatItemAction") or {}).get("item") or {}
                        m = item.get("liveChatTextMessageRenderer") or item.get("liveChatPaidMessageRenderer")
                        if not m:
                            continue
                        parts = []
                        for run in (m.get("message") or {}).get("runs") or []:
                            if "text" in run:
                                parts.append(run["text"])
                            elif "emoji" in run:
                                sc = run["emoji"].get("shortcuts") or [""]
                                parts.append(sc[0])
                        yield t, "".join(parts)
                except (ValueError, KeyError, TypeError):
                    continue
    finally:
        path.unlink(missing_ok=True)


def _twitch_chat(url: str):
    """Chat dei VOD Twitch con TwitchDownloaderCLI (tools/twitchdl): veloce e affidabile."""
    import json
    import subprocess

    from .config import ROOT, TMP_DIR

    exe = ROOT / "tools" / "twitchdl" / "TwitchDownloaderCLI.exe"
    if not exe.exists():
        raise RuntimeError("TwitchDownloaderCLI non trovato in tools/twitchdl")
    limit = cfg()["signals"]["chat_timeout_sec"]
    out = TMP_DIR / "twitch_chat.json"
    out.unlink(missing_ok=True)
    cmd = [str(exe), "chatdownload", "-u", url, "-o", str(out), "--bttv", "false", "--ffz", "false",
           "--stv", "false", "--threads", "2", "--collision", "Overwrite"]
    try:
        subprocess.run(cmd, capture_output=True, timeout=limit, cwd=TMP_DIR, creationflags=0x4000)
    except subprocess.TimeoutExpired:
        out.unlink(missing_ok=True)
        raise RuntimeError(f"chat Twitch troppo lunga (oltre {limit // 60} minuti)")
    if not out.exists():
        raise RuntimeError("chat Twitch non scaricata")
    try:
        data = json.loads(out.read_text(encoding="utf-8"))
    finally:
        out.unlink(missing_ok=True)
    for c in data.get("comments") or []:
        t = c.get("content_offset_seconds")
        if t is not None:
            yield float(t), ((c.get("message") or {}).get("body") or "")


def chat_signal(url: str, duration: float) -> tuple[np.ndarray, np.ndarray, list[tuple[float, str]]]:
    """Ritorna (messaggi/sec, keyword/sec, lista messaggi (t, testo))."""
    n = int(duration) + 1
    counts = np.zeros(n)
    kws = np.zeros(n)
    msgs: list[tuple[float, str]] = []
    keywords = [k.lower() for k in cfg()["signals"]["hype_keywords"]]
    try:
        source = _youtube_chat(url) if "twitch.tv" not in url else _twitch_chat(url)
        for t, text in source:
            if t < 0 or t >= n:
                continue
            counts[int(t)] += 1
            low = text.lower()
            kws[int(t)] += sum(1 for k in keywords if k in low)
            msgs.append((float(t), text[:120]))
    except Exception as ex:
        log.warning("Chat non disponibile (%s): uso solo l'audio", str(ex)[:200])
    log.info("Chat: %d messaggi", len(msgs))
    return counts, kws, msgs


def audio_signal(url: str, duration: float) -> tuple[np.ndarray, str, str | None]:
    """Loudness (dB) per secondo, MP3 per i tagli (lo cancella la pipeline) e lingua della traccia originale."""
    import yt_dlp

    from .config import TMP_DIR

    sr = int(cfg()["signals"]["audio_sample_rate"])
    t_dl = time.time()
    with ydl(format=AUDIO_LIGHT, outtmpl=str(TMP_DIR / "full_%(id)s.%(ext)s"),
             concurrent_fragment_downloads=4) as y:
        info = y.extract_info(url, download=True)
        path = y.prepare_filename(info)
    log.info("Audio scaricato (%.1f MB) in %.0f s", os.path.getsize(path) / 1e6, time.time() - t_dl)
    # una sola decodifica, due uscite: PCM 4 kHz per l'analisi + MP3 16 kHz (seek istantaneo per i tagli)
    mp3 = str(TMP_DIR / f"full_{info['id']}.mp3")
    proc = popen_ffmpeg(["-y", "-i", path,
                         "-map", "0:a:0", "-ac", "1", "-ar", str(sr), "-f", "s16le", "pipe:1",
                         "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-c:a", "libmp3lame", "-b:a", "32k", mp3])
    out: list[float] = []
    chunk = sr * 2  # 1 secondo di s16le
    t0 = time.time()
    buf = b""
    while True:
        data = proc.stdout.read(chunk * 30)
        if not data:
            break
        buf += data
        while len(buf) >= chunk:
            sec = np.frombuffer(buf[:chunk], dtype=np.int16).astype(np.float32)
            buf = buf[chunk:]
            rms = np.sqrt(np.mean(sec ** 2)) + 1e-6
            out.append(20 * np.log10(rms / 32768))
    proc.wait()
    os.remove(path)
    path = mp3
    log.info("Audio analizzato: %d s in %.0f s", len(out), time.time() - t0)
    n = int(duration) + 1 if duration else len(out)
    arr = np.full(n, -60.0)
    arr[: min(n, len(out))] = out[:n]
    return arr, path, lang_code(info)


def _rolling(a: np.ndarray, w: int) -> np.ndarray:
    return np.convolve(a, np.ones(w) / w, mode="same")


def _robust_z(a: np.ndarray) -> np.ndarray:
    med = np.median(a)
    mad = np.median(np.abs(a - med)) * 1.4826 + 1e-6
    return np.clip((a - med) / mad, -3, 10)


def combined_score(counts, kws, loud) -> np.ndarray:
    w = cfg()["signals"]["weights"]
    n = min(len(counts), len(loud))
    counts, kws, loud = counts[:n], kws[:n], loud[:n]
    # chat: finestra 10s; la reazione arriva ~5-10 s dopo l'evento -> la anticipiamo di 6 s
    chat = np.roll(_rolling(counts, 10), -6)
    kw = np.roll(_rolling(kws, 10), -6)
    # audio: volume relativo alla media mobile di 5 minuti (urla rispetto al tono normale)
    loud_rel = _rolling(loud, 4) - _rolling(loud, 300)
    score = w["audio"] * _robust_z(loud_rel)
    if counts.sum() > 50:
        score = score + w["chat"] * _robust_z(chat) + w["keywords"] * _robust_z(kw)
    return score
