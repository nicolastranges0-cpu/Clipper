"""Decisioni di montaggio automatiche: picchi, tagli dei silenzi, riquadro webcam.

Funziona tutto con ffmpeg + numpy (niente modelli locali): il "regista" è Claude, che guardando i
fotogrammi indica layout, webcam e punto d'interesse; qui si rifinisce con misure sul file.
"""
from __future__ import annotations

import re
import subprocess

import numpy as np

from .config import LOW_PRIORITY_FLAGS, ffmpeg_exe

HOP = 0.05  # secondi per ogni misura di volume
# "src" è sempre la lista di argomenti di ingresso ffmpeg: [-ss, inizio, -t, durata,] -i, file


def _raw(args: list[str], timeout: int = 180) -> bytes:
    p = subprocess.run([ffmpeg_exe(), "-nostdin", "-hide_banner", "-loglevel", "error", *args], capture_output=True,
                       stdin=subprocess.DEVNULL, timeout=timeout, creationflags=LOW_PRIORITY_FLAGS)
    return p.stdout


def probe_size(src: list[str]) -> tuple[int, int]:
    p = subprocess.run([ffmpeg_exe(), "-nostdin", "-hide_banner", *src], stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    m = re.search(r"Video:.*?\b(\d{2,5})x(\d{2,5})\b", p.stderr.decode("utf-8", "replace"))
    if not m:
        raise RuntimeError("Dimensioni video non leggibili")
    return int(m.group(1)), int(m.group(2))


def loudness(src: list[str]) -> np.ndarray:
    """Volume (dB) ogni 50 ms; vuoto se non c'è audio."""
    sr = 8000
    a = np.frombuffer(_raw([*src, "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"]), dtype=np.int16)
    n = int(sr * HOP)
    a = a[: len(a) // n * n].astype(np.float32).reshape(-1, n)
    if not len(a):
        return np.zeros(0)
    return 20 * np.log10(np.sqrt((a ** 2).mean(axis=1)) + 1.0)


def peaks(db: np.ndarray, dur: float, max_n: int = 4, gap: float = 4.0) -> list[float]:
    """Istanti in cui il volume esplode (urla, botti, risate): lì va il punch-in."""
    if len(db) < 40:
        return []
    fast = np.convolve(db, np.ones(4) / 4, "same")
    slow = np.convolve(db, np.ones(60) / 60, "same")
    jump = fast - slow
    lim = max(4.0, float(jump.mean() + 1.3 * jump.std()))
    out: list[float] = []
    for i in np.argsort(jump)[::-1]:
        t = float(i * HOP)
        if jump[i] < lim or len(out) >= max_n:
            break
        if 1.0 < t < dur - 0.6 and all(abs(t - p) >= gap for p in out):
            out.append(t)
    return sorted(out)


def keep_ranges(words: list[dict], db: np.ndarray, dur: float, min_gap: float = 0.9, pad: float = 0.2,
                max_cut: float = 0.35) -> list[tuple[float, float]]:
    """Parti da tenere togliendo le pause morte (nessuna parola E volume basso)."""
    whole = [(0.0, dur)]
    ws = sorted((w for w in words if w["end"] > 0 and w["start"] < dur), key=lambda w: w["start"])
    if len(ws) < 6 or not len(db):
        return whole
    quiet = float(np.percentile(db, 40))
    cuts, prev = [], max(0.0, ws[0]["end"])
    for w in ws[1:]:
        a, b = prev + pad, w["start"] - pad
        if w["start"] - prev >= min_gap and b - a > 0.3:
            seg = db[int(a / HOP): int(b / HOP)]
            if len(seg) and float(np.percentile(seg, 90)) <= quiet:  # una risata o un botto non si taglia
                cuts.append((a, b))
        prev = max(prev, w["end"])
    if not cuts or sum(b - a for a, b in cuts) > dur * max_cut:
        return whole
    keep, t = [], 0.0
    for a, b in cuts:
        keep.append((t, a))
        t = b
    keep.append((t, dur))
    return [(a, b) for a, b in keep if b - a > 0.15]


def remap(t: float, keep: list[tuple[float, float]]) -> float:
    """Tempo originale -> tempo dopo i tagli."""
    acc = 0.0
    for a, b in keep:
        if t < a:
            return acc
        if t <= b:
            return acc + t - a
        acc += b - a
    return acc


def snap_box(src: list[str], box: list[float], dur: float) -> list[float]:
    """Aggancia il riquadro webcam indicato da Claude ai bordi reali (linee ferme in tutti i fotogrammi)."""
    W, H, n = 640, 360, 8
    raw = _raw([*src, "-vf", f"fps={n / max(dur, 1):.4f},scale={W}:{H},format=gray", "-frames:v", str(n),
                "-f", "rawvideo", "-"])
    k = len(raw) // (W * H)
    if k < 3:
        return box
    f = np.frombuffer(raw[: k * W * H], dtype=np.uint8).reshape(k, H, W).astype(np.float32)
    gx = np.median(np.abs(np.diff(f, axis=2)), axis=0)
    gy = np.median(np.abs(np.diff(f, axis=1)), axis=0)
    x0, y0, x1, y1 = box[0] * W, box[1] * H, (box[0] + box[2]) * W, (box[1] + box[3]) * H

    def near(line: np.ndarray, pos: float, size: int) -> float:
        if pos < size * 0.03 or pos > size * 0.97:  # webcam appoggiata al bordo dello schermo
            return 0.0 if pos < size * 0.03 else float(size)
        r = int(size * 0.06)
        a, b = max(0, int(pos) - r), min(len(line), int(pos) + r)
        i = a + int(np.argmax(line[a:b]))
        return float(i + 1) if line[i] > 3 * float(np.median(line)) + 2 else pos

    cols = gx[int(y0): max(int(y0) + 4, int(y1))].mean(axis=0)
    rows = gy[:, int(x0): max(int(x0) + 4, int(x1))].mean(axis=1)
    nx0, nx1, ny0, ny1 = near(cols, x0, W), near(cols, x1, W), near(rows, y0, H), near(rows, y1, H)
    if nx1 - nx0 < 0.06 * W or ny1 - ny0 < 0.08 * H:
        return box
    return [nx0 / W, ny0 / H, (nx1 - nx0) / W, (ny1 - ny0) / H]


def cover(x: float, y: float, w: float, h: float, aspect: float, fx: float = 0.5, fy: float = 0.5) -> str:
    """Filtro crop: il più grande riquadro con quell'aspetto dentro (x,y,w,h), centrato su fx,fy (0-1)."""
    if w / h > aspect:
        cw, ch = h * aspect, h
    else:
        cw, ch = w, w / aspect
    cx = min(max(x + w * fx - cw / 2, x), x + w - cw)
    cy = min(max(y + h * fy - ch / 2, y), y + h - ch)
    e = lambda v: int(v) // 2 * 2
    return f"crop={e(cw)}:{e(ch)}:{e(cx)}:{e(cy)}"
