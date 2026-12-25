"""Compilation giornaliere: i momenti di gioco migliori della giornata in un unico video verticale.

Da soli i momenti da 4-5 sono deboli; messi in fila (dal #5 al #1, il migliore alla fine per
tenere lo spettatore fino in fondo) diventano un formato forte e riempiono gli slot di pubblicazione.
Si usano solo momenti con gameplay ED evento visibile secondo Haiku, mai reazioni a vuoto.
"""
from __future__ import annotations

import json
import shutil
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from . import db
from .config import CLIPS_DIR, cfg, log
from .media import run_ffmpeg


def _conf() -> dict:
    return cfg().get("compilations") or {}


def eligible() -> list[dict]:
    c = _conf()
    since = (datetime.now() - timedelta(days=c.get("lookback_days", 2))).isoformat()
    rows = db.q("SELECT c.*, v.url, v.source, v.channel, v.views, v.title vtitle FROM candidates c "
                "JOIN videos v ON v.id=c.video_id WHERE c.judge IS NOT NULL AND c.transcript IS NOT NULL "
                "AND c.status='rejected' AND c.created_at > ?", (since,))
    out = []
    for r in rows:
        j = json.loads(r["judge"])
        ev = str(j.get("event") or "").strip().lower()
        if j.get("safe") is False or j.get("gameplay_visible") is False or not ev or ev.startswith(("nessuno", "none")):
            continue
        if float(j.get("score", 0)) < c.get("min_score", 4):
            continue
        out.append({**dict(r), "j": j, "tr": json.loads(r["transcript"])})
    out.sort(key=lambda r: (r["j"]["score"], r["views"] or 0), reverse=True)
    return out


_OK: dict[str, bool] = {}


def _available(r: dict) -> bool:
    """La fonte si può scaricare adesso? (es. YouTube a volte blocca per troppe richieste)"""
    url = r["url"]
    if url not in _OK:
        try:
            from .media import ydl
            with ydl(skip_download=True) as y:
                y.extract_info(url, download=False)
            _OK[url] = True
        except Exception as ex:
            log.info("Compilation: fonte non disponibile ora, salto (%s)", str(ex)[:90])
            _OK[url] = False
    return _OK[url]


def _pick(pool: list[dict]) -> list[dict]:
    """Migliori momenti, al massimo 2 per canale (varietà), solo da fonti scaricabili ora."""
    c = _conf()
    picked, per = [], {}
    for r in pool:
        if per.get(r["channel"], 0) >= 2 or not _available(r):
            continue
        picked.append(r)
        per[r["channel"]] = per.get(r["channel"], 0) + 1
        if len(picked) >= c.get("segments", 5):
            break
    return picked


def _tb() -> str:
    try:
        from .trends import brief
        return brief()
    except Exception:
        return ""


def _texts(segs: list[dict]) -> dict:
    """Titolo, hook e didascalie scritti da Haiku a partire dagli eventi."""
    from .judge import _extract_json, ask_claude

    lines = "\n".join(f"#{len(segs) - i}: {s['channel']} - {s['j'].get('event')}" for i, s in enumerate(segs))
    prompt = f"""Scrivi i testi per una compilation verticale (TikTok/Shorts/Reels) dei momenti più assurdi delle live con questi momenti
(dal #{len(segs)} al #1, il #1 è il migliore e arriva per ultimo):
{lines}

Regole: il titolo deve far fermare lo scroll (curiosità, superlativi, numeri), max 60 caratteri, nomina lo streamer o il gioco più famoso,
massimo 1 emoji, in inglese (pubblico più ampio). L'hook è la scritta in sovrimpressione all'inizio: max 6 parole,
MAIUSCOLO, senza emoji, in inglese. Niente bugie sul contenuto.
Ispirati a ciò che sta funzionando ora:
{_tb()}
Rispondi SOLO con JSON: {{"title": "...", "hook": "...", "caption_it": "1-2 frasi", "caption_en": "1-2 sentences",
"hashtags": ["#streamer", "..."]}}"""
    try:
        return _extract_json(ask_claude(prompt))
    except Exception as ex:
        log.warning("Testi compilation da Haiku non riusciti (%s): uso quelli standard", ex)
        return {"title": f"Top {len(segs)} craziest stream moments today 🤯", "hook": "STREAMERS LOST IT TODAY",
                "caption_it": "I momenti più assurdi delle live di oggi.",
                "caption_en": "The craziest moments from today's streams.",
                "hashtags": ["#streamer", "#twitch", "#gaming", "#clips"]}


def _source(seg: dict, tmp: Path) -> tuple[str, float]:
    """(file o URL da cui tagliare, offset della finestra candidata nel sorgente)."""
    if seg["source"] == "twitch_clip":
        from .media import ydl
        with ydl(format="1080/720/480/best[format_id!*=portrait]", outtmpl=str(tmp / f"c{seg['id']}.%(ext)s")) as y:
            info = y.extract_info(seg["url"], download=True)
            return y.prepare_filename(info), float(seg["win_start"] or 0)
    return seg["url"], float(seg["win_start"] or 0)


def build_one(dry: bool = False) -> int | None:
    from .pipeline import _credit, edit_choices
    from .render import render

    c = _conf()
    segs = _pick(eligible())
    if len(segs) < c.get("min_segments", 4):
        log.info("Compilation: solo %d momenti idonei, ne servono %d", len(segs), c.get("min_segments", 4))
        return None
    segs = list(reversed(segs))  # dal più debole (#N) al migliore (#1)
    log.info("Compilation con %d momenti: %s", len(segs), ", ".join(s["channel"] for s in segs))
    if dry:
        return None
    t = _texts(segs)
    vid = f"compilation:{datetime.now():%Y%m%d-%H%M%S}"
    db.x("INSERT INTO videos(id,url,source,title,channel,status,created_at) VALUES(?,?,?,?,?,?,?)",
         (vid, "", "compilation", t.get("title"), "compilation", "done", db.now()))
    channels = list(dict.fromkeys(s["channel"] for s in segs))
    tags = list(dict.fromkeys((t.get("hashtags") or []) + cfg()["publish"]["default_hashtags"]))[:10]
    caption = (f"{t.get('caption_it', '').strip()}\n\n{t.get('caption_en', '').strip()}\n\n"
               f"🎥 {', '.join(channels)}").strip()
    clip_id = db.x("INSERT INTO clips(video_id,start,end,title,hook,caption,hashtags,score,reason,lang,status,created_at) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,'rendering',?)",
                   (vid, 0, 0, t.get("title"), t.get("hook"), caption,
                    " ".join(x if x.startswith("#") else f"#{x}" for x in tags), 7.0,
                    "Compilation: " + " | ".join(str(s["j"].get("event"))[:60] for s in segs), "en", db.now()))
    seg_max = float(c.get("seg_max_sec", 11))
    tmp = Path(tempfile.mkdtemp(prefix="comp_"))
    parts: list[Path] = []
    total = 0.0
    try:
        for k, s in enumerate(segs):
            rank = len(segs) - k
            src, base = _source(s, tmp)
            st = float(s["j"].get("start", 0))
            en = min(float(s["j"].get("end", st + seg_max)), st + seg_max)
            words = [{"word": w["word"], "start": w["start"] - st, "end": w["end"] - st}
                     for w in s["tr"].get("words") or [] if w["end"] > st and w["start"] < en]
            hook = f"{t.get('hook', '')}  #{rank}" if k == 0 else f"#{rank}"
            out = render(f"{clip_id}_s{k}", src, base + st, en - st, words, hook, _credit(s["channel"]),
                         {**edit_choices(s["j"]), "context": ""})
            parts.append(Path(out))
            total += en - st
        final_dir = CLIPS_DIR / f"clip_{clip_id}"
        final_dir.mkdir(parents=True, exist_ok=True)
        lst = final_dir / "parts.txt"
        lst.write_text("".join(f"file '{p.as_posix()}'\n" for p in parts), encoding="utf-8")
        final = final_dir / "clip.mp4"
        run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", "-movflags", "+faststart",
                    str(final)], timeout=600)
        lst.unlink(missing_ok=True)
        db.x("UPDATE clips SET path=?, end=?, status='pending_review' WHERE id=?", (str(final), total, clip_id))
        for s in segs:
            db.x("UPDATE candidates SET status='compiled' WHERE id=?", (s["id"],))
        if c.get("auto_approve", True):
            db.x("UPDATE clips SET status='approved', reviewed_at=? WHERE id=?", (db.now(), clip_id))
            for plat, pc in cfg()["publish"]["platforms"].items():
                if pc.get("enabled"):
                    db.x("INSERT INTO posts(clip_id,platform,created_at) VALUES(?,?,?)", (clip_id, plat, db.now()))
        log.info("Compilation pronta: clip %s, %.0f s, '%s'", clip_id, total, t.get("title"))
        return clip_id
    except Exception:
        log.exception("Compilation fallita")
        db.x("DELETE FROM clips WHERE id=?", (clip_id,))
        db.x("DELETE FROM videos WHERE id=?", (vid,))
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        for p in parts:
            shutil.rmtree(p.parent, ignore_errors=True)


def build_all() -> int:
    """Crea compilation finché ci sono momenti e non si supera il tetto giornaliero."""
    c = _conf()
    if not c.get("enabled", True):
        return 0
    today = datetime.now().strftime("%Y-%m-%d")
    made = db.q("SELECT COUNT(*) n FROM videos WHERE source='compilation' AND created_at LIKE ?",
                (today + "%",))[0]["n"]
    n = 0
    while made + n < c.get("max_per_day", 3):
        if build_one() is None:
            break
        n += 1
    return n
