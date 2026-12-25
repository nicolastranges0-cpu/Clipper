"""Step 5 - Haiku (via CLI di Claude Code, usa il tuo piano) giudica il candidato."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .config import ROOT, Blocked, cfg, claude_exe, log


class JudgeUnavailable(Blocked):
    """Claude non può rispondere (login scaduto o limite del piano): inutile continuare il giro."""


_BLOCKING = re.compile(r"authenticat|log ?in|logged|hour limit|weekly limit|usage limit|hit your .*limit", re.I)
LAYOUTS = ("facecam", "persona", "gioco")

PROMPT = (ROOT / "clipper" / "prompts" / "judge.md").read_text(encoding="utf-8")


def _fmt_transcript(tr: dict) -> str:
    segs = tr.get("segments") or []
    if not segs:
        return tr.get("text") or "(nessun parlato)"
    return "\n".join(f"[{s['start']:.1f}-{s['end']:.1f}] {s['text']}" for s in segs)


def _extract_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    m = re.search(r"\{.*\}", text, flags=re.S)
    if not m:
        raise ValueError(f"Nessun JSON nella risposta: {text[:300]}")
    return json.loads(m.group(0))


def ask_claude(prompt: str, image: str | None = None) -> str:
    j = cfg()["judge"]
    # cwd temporanea: Haiku vede solo il foglio dei fotogrammi, non i file del progetto
    with tempfile.TemporaryDirectory() as tmp:
        if image:
            shutil.copy2(image, Path(tmp) / "fotogrammi.jpg")
            tools = ["--allowedTools", "Read", "--max-turns", "4",
                     "--disallowedTools", "Bash,Edit,Write,WebFetch,WebSearch,Glob,Grep,Task"]
        else:
            tools = ["--max-turns", "1", "--disallowedTools", "Bash,Edit,Write,Read,WebFetch,WebSearch"]
        p = subprocess.run(
            [claude_exe(), "-p", "--model", j["model"], "--output-format", "json", *tools],
            input=prompt.encode("utf-8"), capture_output=True, timeout=j["timeout_sec"], cwd=tmp,
        )
    out = p.stdout.decode("utf-8", "replace")
    if p.returncode != 0 and not out:
        raise RuntimeError("claude CLI: " + p.stderr.decode("utf-8", "replace")[-800:])
    data = json.loads(out)
    if data.get("is_error"):
        msg = str(data.get("result"))
        if _BLOCKING.search(msg):
            if re.search(r"authenticat|log ?in|logged", msg, re.I):
                msg += " -> apri login-claude.bat e fai /login con il tuo piano"
            raise JudgeUnavailable(f"claude CLI errore: {msg}")
        raise RuntimeError(f"claude CLI errore: {msg}")
    return data.get("result", "")


def preflight():
    """Una domanda minima prima del giro: se Claude non risponde ci si ferma SUBITO, senza bruciare
    trascrizioni Groq e download (dal 17 al 24/12/2026 sono andati persi così 360 candidati)."""
    ask_claude("Rispondi solo: OK")


def _frames_text(times: list[float] | None) -> str:
    if not times:
        return "(fotogrammi non disponibili: giudica solo da trascrizione e chat)"
    order = ", ".join(f"{i + 1}) {t:.0f}s" for i, t in enumerate(times))
    return ("Nella cartella corrente c'è `fotogrammi.jpg`: una griglia 3x3 di fotogrammi della finestra, "
            f"da leggere da sinistra a destra e dall'alto in basso ({order}). "
            "APRILA SUBITO con lo strumento Read prima di decidere: mostra cosa succede davvero nel gioco.")


def _trends() -> str:
    try:
        from .trends import brief
        return brief()
    except Exception:
        return "(tendenze non disponibili)"


def build_prompt(video: dict, cand: dict, tr: dict, sheet: str | None = None,
                 times: list[float] | None = None) -> str:
    win_len = cand["win_end"] - cand["win_start"]
    return PROMPT.format(
        title=video.get("title") or "?", channel=video.get("channel") or "?", win_len=win_len,
        popularity=cand.get("popularity") or
        f"momento trovato dai segnali automatici di una live (chat+volume, punteggio {cand['signal_score']:.1f})",
        language=tr.get("language") or "?",
        transcript=_fmt_transcript(tr), chat=cand.get("chat_sample") or "(chat non disponibile)",
        frames=_frames_text(times if sheet else None),
        trends=_trends(),
    )


def judge(video: dict, cand: dict, tr: dict, sheet: str | None = None, times: list[float] | None = None) -> dict:
    prompt = build_prompt(video, cand, tr, sheet, times)
    return normalize(_extract_json(ask_claude(prompt, sheet if times else None)), cand)


def _box(b) -> list[float] | None:
    """Riquadro [x, y, larghezza, altezza] in frazioni 0-1 del fotogramma; None se non è plausibile."""
    try:
        x, y, w, h = (float(k) for k in b)
    except Exception:
        return None
    if not (0 <= x < 1 and 0 <= y < 1 and 0.06 <= w <= 0.6 and 0.08 <= h <= 0.7):
        return None
    return [x, y, min(w, 1 - x), min(h, 1 - y)]


def normalize(res: dict, cand: dict) -> dict:
    win_len = cand["win_end"] - cand["win_start"]
    # normalizza e protegge i limiti
    start = max(0.0, float(res.get("start", 0)))
    end = min(win_len, float(res.get("end", win_len)))
    if end - start < 8:
        start, end = 0.0, win_len
    if end - start > 60:
        end = start + 60
    res["start"], res["end"] = start, end
    res["score"] = float(res.get("score", 0))
    if str(res.get("event") or "").strip().lower() in ("nessuno", "none", ""):
        res["score"] = min(res["score"], 4.0)  # nessun momento concreto: mai in coda
    if res.get("safe") is False:  # minori, tragedie, odio, contenuti coperti da diritti (film, sport, musica)
        res["score"] = min(res["score"], 2.0)
    res["facecam"] = _box(res.get("facecam"))
    if res.get("layout") not in LAYOUTS:
        res["layout"] = "gioco"
    if res["layout"] == "facecam" and not res["facecam"]:
        res["layout"] = "gioco"
    try:
        res["focus_x"] = min(1.0, max(0.0, float(res.get("focus_x", 0.5))))
    except Exception:
        res["focus_x"] = 0.5
    res["emphasis"] = [str(w).lower() for w in res.get("emphasis") or []][:8]
    res["is_good"] = res["score"] >= cfg()["judge"]["min_score"]
    log.info("Haiku: score %.0f good=%s | evento: %s | %s", res["score"], res["is_good"], res.get("event"), res.get("reason"))
    return res
