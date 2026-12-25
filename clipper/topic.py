"""Fonte 4 - video YouTube sui temi del momento (non live), scelti dal playbook dei trend.

Qui non c'è chat e i picchi audio non dicono niente (spesso c'è una voce che spiega), quindi:
1. si trascrive TUTTO il video (Groq, pochi MB di audio);
2. Haiku legge la trascrizione con i tempi e indica i 3-4 momenti più forti come Short;
3. ogni momento passa dal giudizio normale (fotogrammi + criteri) e, se buono, viene montato.
"""
from __future__ import annotations

import urllib.parse
from pathlib import Path

from . import db
from .config import Blocked, cfg, log
from .media import ydl


def _conf() -> dict:
    return cfg().get("topic_videos") or {}


def discover_topic() -> int:
    c = _conf()
    if not c.get("enabled"):
        return 0
    must = cfg()["search"].get("title_must_contain") or []
    bad = c.get("title_exclude") or []
    found = 0
    from .trends import extra_queries
    qs = list(dict.fromkeys((c.get("queries") or []) + extra_queries()))
    for q in qs:
        url = ("https://www.youtube.com/results?search_query=" + urllib.parse.quote(q)
               + "&sp=EgQIAxAB")  # questa settimana, solo video
        try:
            with ydl(extract_flat=True, playlistend=30) as y:
                info = y.extract_info(url, download=False)
        except Exception as ex:
            log.warning("Ricerca video a tema '%s' fallita: %s", q, str(ex)[:120])
            continue
        for e in info.get("entries") or []:
            t, d, views = (e.get("title") or ""), e.get("duration") or 0, e.get("view_count") or 0
            tl = t.lower()
            if not e.get("id") or len(e["id"]) != 11:
                continue
            if not (c.get("min_duration_min", 3) * 60 <= d <= c.get("max_duration_min", 40) * 60):
                continue
            if views < c.get("min_views", 5000) or (must and not any(w in tl for w in must)):
                continue
            if any(b in tl for b in bad) or "🔴" in t:
                continue
            vid = f"youtube:{e['id']}"
            if db.q("SELECT 1 FROM videos WHERE id=?", (vid,)):
                continue
            db.x("INSERT INTO videos(id,url,source,title,channel,duration,views,created_at) VALUES(?,?,?,?,?,?,?,?)",
                 (vid, f"https://www.youtube.com/watch?v={e['id']}", "youtube_topic", t,
                  e.get("channel") or e.get("uploader"), d, views, db.now()))
            found += 1
            log.info("Nuovo video a tema: %s (%s views)", t, views)
    log.info("Video a tema nuovi: %d", found)
    return found


def _fmt(tr: dict) -> str:
    return "\n".join(f"[{s['start']:.0f}-{s['end']:.0f}] {s['text']}" for s in tr.get("segments") or [])


def _trend_brief() -> str:
    try:
        from .trends import brief
        return brief()
    except Exception:
        return ""


def _pick_moments(v: dict, tr: dict, n: int) -> list[dict]:
    from .judge import _extract_json, ask_claude

    prompt = f"""Video YouTube: "{v['title']}" (canale {v['channel']}).
Trascrizione con i tempi in secondi:
{_fmt(tr)[:14000]}

Scegli fino a {n} momenti da trasformare in Short verticali (20-55 secondi ciascuno) che fermino lo scroll:
colpi di scena, fail, scoperte, sfide riuscite o fallite, reazioni forti, battute, scene spettacolari.
Ogni momento deve stare in piedi da solo. Evita intro, outro, sponsor, richieste di iscrizione e chiacchiere generiche.
Se non c'è niente di forte, restituisci una lista vuota.
Preferisci i momenti in linea con ciò che sta andando virale adesso:
{_trend_brief()}
Rispondi SOLO con JSON: {{"moments": [{{"start": secondi, "end": secondi, "what": "cosa succede/si scopre"}}]}}"""
    try:
        res = _extract_json(ask_claude(prompt))
    except Blocked:
        raise
    except Exception as ex:
        log.warning("Haiku non ha scelto i momenti: %s", ex)
        return []
    out = []
    for m in res.get("moments") or []:
        try:
            s, e = float(m["start"]), float(m["end"])
        except Exception:
            continue
        if 10 <= e - s <= 75:
            out.append({"start": s, "end": e, "what": str(m.get("what") or "")})
    return out[:n]


def process_topic(v: dict) -> int:
    from . import frames
    from .pipeline import judge_and_render
    from .transcribe import extract_audio, transcribe

    c = _conf()
    dur = float(v.get("duration") or 0)
    log.info("=== Video a tema: %s | %s | %s views", v["channel"], v["title"], v.get("views"))
    db.x("UPDATE videos SET status='processing' WHERE id=?", (v["id"],))
    audio = extract_audio(v["url"], 0, dur, f"topic_{v['id'].split(':')[-1]}.mp3")
    try:
        tr = transcribe(audio)
    finally:
        Path(audio).unlink(missing_ok=True)
    lang = (tr.get("language") or "").lower()
    if lang and lang not in ("it", "en", "italian", "english"):
        log.info("  lingua %s non ammessa: salto", lang)
        return 0
    moments = _pick_moments(v, tr, c.get("moments_per_video", 3))
    log.info("  momenti proposti da Haiku: %d", len(moments))
    made = 0
    for m in moments:
        w0, w1 = max(0.0, m["start"] - 5), min(dur, m["end"] + 5)
        words = [{"word": w["word"], "start": w["start"] - w0, "end": w["end"] - w0}
                 for w in tr.get("words") or [] if w["end"] > w0 and w["start"] < w1]
        segs = [{"start": s["start"] - w0, "end": s["end"] - w0, "text": s["text"]}
                for s in tr.get("segments") or [] if s["end"] > w0 and s["start"] < w1]
        sub = {"language": tr.get("language"), "text": " ".join(s["text"] for s in segs),
               "words": words, "segments": segs}
        cand = {"win_start": w0, "win_end": w1, "peak": m["start"], "signal_score": 0.0, "chat_sample": "",
                "popularity": f"Video YouTube a tema (non live) con {v.get('views')} visualizzazioni. "
                              f"Momento proposto: {m['what']}"}
        cid = db.x("INSERT INTO candidates(video_id,win_start,win_end,peak,signal_score,chat_sample,transcript,"
                   "created_at) VALUES(?,?,?,?,?,?,?,?)",
                   (v["id"], w0, w1, m["start"], 0.0, "", db.dumps(sub), db.now()))
        try:
            sheet = Path(cfg_tmp()) / f"cand_{cid}_frames.jpg"
            times = frames.contact_sheet(v["url"], w0, w1 - w0, sheet)
            made += judge_and_render(v, cand, cid, sub, sheet, times)
        except Blocked:
            db.x("DELETE FROM candidates WHERE id=?", (cid,))
            raise
        except Exception as ex:
            log.exception("Momento %s fallito", cid)
            db.x("UPDATE candidates SET status='error', error=? WHERE id=?", (str(ex)[:500], cid))
            db.x("DELETE FROM clips WHERE candidate_id=? AND status='rendering'", (cid,))
    return made


def _days_ago(d: int) -> str:
    from datetime import datetime, timedelta
    return (datetime.now() - timedelta(days=d)).isoformat(timespec="seconds")


def cfg_tmp():
    from .config import TMP_DIR
    return TMP_DIR


def run(limit: int | None = None) -> int:
    c = _conf()
    if not c.get("enabled"):
        return 0
    discover_topic()
    made = 0
    rows = [dict(r) for r in db.q("SELECT * FROM videos WHERE status='new' AND source='youtube_topic' AND created_at > ? "
                                  "ORDER BY views DESC LIMIT ?", (_days_ago(4), limit or c.get("max_per_run", 3)))]
    for v in rows:
        try:
            made += process_topic(v)
            db.x("UPDATE videos SET status='done' WHERE id=?", (v["id"],))
        except Blocked:
            db.x("UPDATE videos SET status='new' WHERE id=?", (v["id"],))
            raise
        except Exception as ex:
            log.exception("Video a tema fallito: %s", v["url"])
            db.x("UPDATE videos SET status='error', error=? WHERE id=?", (str(ex)[:500], v["id"]))
    log.info("Clip dai video a tema: %d", made)
    return made
