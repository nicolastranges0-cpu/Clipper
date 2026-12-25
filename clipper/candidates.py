"""Step 3 - dai punteggi per secondo ai migliori momenti candidati."""
from __future__ import annotations

import numpy as np

from .config import cfg


def pick(score: np.ndarray, msgs: list[tuple[float, str]]) -> list[dict]:
    c = cfg()["candidates"]
    n = len(score)
    top_n = min(c.get("max_n", 12), max(c["top_n"], int(n / 3600 * c.get("per_hour", 0))))
    order = np.argsort(score)[::-1]
    peaks: list[int] = []
    for i in order:
        if len(peaks) >= top_n:
            break
        if score[i] <= 1.0:  # niente di speciale oltre questo punto
            break
        if i < 30 or i > n - 10:
            continue
        if all(abs(int(i) - p) >= c["min_gap_sec"] for p in peaks):
            peaks.append(int(i))

    out = []
    for p in sorted(peaks):
        s = max(0, p - c["pre_context_sec"])
        e = min(n - 1, p + c["post_context_sec"])
        sample = [f"[{t - s:.0f}s] {m}" for t, m in msgs if s <= t <= e + 10][:80]
        out.append({"win_start": float(s), "win_end": float(e), "peak": float(p),
                    "signal_score": float(score[p]), "chat_sample": "\n".join(sample)})
    return out
