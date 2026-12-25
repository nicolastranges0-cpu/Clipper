"""Fonte 2 - clip già create dagli SPETTATORI su Twitch.

Il segnale più forte che esista: qualcuno in chat ha premuto "Clip" perché il momento era bello,
e le visualizzazioni dicono quanto è piaciuto. Noi lo rimontiamo in verticale e Haiku controlla
che succeda davvero qualcosa (non chiacchiere).
"""
from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import re

import yt_dlp

from . import db
from .config import Blocked, cfg, log
from .media import YDL_BASE

YDL_FLAT = {**YDL_BASE, "extract_flat": "in_playlist", "skip_download": True, "playlistend": 100}


def _conf() -> dict:
    return cfg().get("twitch_clips") or {}


def _channels() -> list[dict]:
    """Canali in config più quelli esplosi oggi secondo il playbook dei trend."""
    out: dict[str, dict] = {}
    for ch in _conf().get("channels") or []:
        ch = ch if isinstance(ch, dict) else {"login": ch}
        out[ch["login"].lower()] = ch
    try:
        from .trends import load
        for n in (load().get("twitch_logins") or [])[:15]:
            n = str(n).strip().lower()
            if re.fullmatch(r"[a-z0-9_]{3,25}", n):
                out.setdefault(n, {"login": n})
    except Exception:
        pass
    return list(out.values())


def _same_moment(e: dict, taken: list[dict]) -> bool:
    """Più spettatori clippano lo stesso istante: si tiene solo la clip più vista."""
    t = e.get("timestamp")
    return any(t and o.get("timestamp") and abs(t - o["timestamp"]) < 120 for o in taken)


def discover_clips() -> int:
    c = _conf()
    if not c.get("enabled"):
        return 0
    found = 0
    rng = c.get("range", "24hr")

    def fetch(ch):
        name = ch["login"]
        try:
            with yt_dlp.YoutubeDL(YDL_FLAT) as y:
                return ch, y.extract_info(f"https://www.twitch.tv/{name}/clips?filter=clips&range={rng}", download=False)
        except Exception as ex:
            log.warning("Clip Twitch di %s non disponibili: %s", name, str(ex)[:150])
            return ch, None

    with ThreadPoolExecutor(8) as pool:
        for ch, info in pool.map(fetch, _channels()):
            name = ch["login"]
            if not info:
                continue
            low = c.get("min_views_it", 120) if ch.get("lang") == "it" else c.get("min_views", 300)
            entries = [e for e in info.get("entries") or []
                       if (e.get("view_count") or 0) >= low
                       and (e.get("duration") or 0) >= c.get("min_duration_sec", 12)]
            entries.sort(key=lambda e: e.get("view_count") or 0, reverse=True)
            top: list[dict] = []
            for e in entries:
                if len(top) < c.get("top_per_channel", 5) and not _same_moment(e, top):
                    top.append(e)
            for e in top:
                vid = f"twitch_clip:{e['id']}"
                if db.q("SELECT 1 FROM videos WHERE id=?", (vid,)):
                    continue
                db.x("INSERT INTO videos(id,url,source,title,channel,lang,duration,views,created_at) "
                     "VALUES(?,?,?,?,?,?,?,?,?)",
                     (vid, e["url"], "twitch_clip", e.get("title"), name, ch.get("lang"), e.get("duration"),
                      e.get("view_count"), db.now()))
                found += 1
            log.info("Clip Twitch %s: %d sopra soglia, prese le migliori", name, len(entries))
    log.info("Clip spettatori nuove: %d", found)
    return found


def pick(rows: list[dict], limit: int) -> list[dict]:
    """Le migliori per il giro: views rispetto alla soglia della lingua (i numeri italiani sono più piccoli)
    e pochi posti per canale, altrimenti i canali enormi occupano tutto."""
    c = _conf()
    low = {"it": c.get("min_views_it", 120)}
    cap, used, out = c.get("max_per_channel_run", 2), {}, []
    for v in sorted(rows, key=lambda v: (v["views"] or 0) / low.get(v["lang"], c.get("min_views", 500)), reverse=True):
        if used.get(v["channel"], 0) < cap and len(out) < limit:
            used[v["channel"]] = used.get(v["channel"], 0) + 1
            out.append(v)
    return out


def prepare_clip(v: dict) -> dict:
    """Scarica la clip, la trascrive e crea il foglio dei fotogrammi: tutto ciò che serve al giudizio."""
    from . import frames, transcribe
    from .config import TMP_DIR
    from .media import ydl

    dur = float(v.get("duration") or 30)
    views = int(v.get("views") or 0)
    log.info("=== Clip spettatori: %s | %s | %d views", v["channel"], v["title"], views)
    db.x("UPDATE videos SET status='processing' WHERE id=?", (v["id"],))
    cand = {"win_start": 0.0, "win_end": dur, "peak": 0.0,
            "signal_score": round(math.log10(max(views, 1)) * 2, 1), "chat_sample": "",
            "popularity": f"Clip creata da uno spettatore sul canale Twitch di {v['channel']}: "
                          f"{views} visualizzazioni nelle ultime 24 ore (il pubblico l'ha già scelta)."}
    cid = db.x("INSERT INTO candidates(video_id,win_start,win_end,peak,signal_score,chat_sample,created_at) "
               "VALUES(?,?,?,?,?,?,?)", (v["id"], 0.0, dur, 0.0, cand["signal_score"], "", db.now()))
    local = None
    try:
        # la clip è piccola: la scarichiamo una volta (orizzontale, max 1080p) e lavoriamo sul file
        with ydl(format="1080/720/480/best[format_id!*=portrait]",
                 overwrites=True,
                 outtmpl=str(TMP_DIR / f"twclip_{v['id'].split(':')[-1]}.%(ext)s")) as y:
            local = y.prepare_filename(y.extract_info(v["url"], download=True))
        audio = transcribe.extract_audio(local, 0, dur, f"cand_{cid}.mp3")
        try:
            tr = transcribe.transcribe(audio, v.get("lang"))
        finally:
            Path(audio).unlink(missing_ok=True)
        lang = (tr.get("language") or "").lower()
        allowed = cfg()["search"].get("allowed_languages") or []
        names = {"it": "italian", "en": "english"}
        if allowed and lang and lang not in allowed and lang not in [names.get(a) for a in allowed]:
            raise RuntimeError(f"lingua {lang} non ammessa")
        db.x("UPDATE candidates SET transcript=? WHERE id=?", (db.dumps(tr), cid))
        sheet = TMP_DIR / f"cand_{cid}_frames.jpg"
        times = frames.contact_sheet(local, 0, dur, sheet)
        return {"cid": cid, "v": {**v, "url": local}, "cand": cand, "tr": tr, "sheet": sheet, "times": times,
                "local": local}
    except Exception as ex:
        if local:
            Path(local).unlink(missing_ok=True)
        if isinstance(ex, Blocked):
            db.x("DELETE FROM candidates WHERE id=?", (cid,))
            db.x("UPDATE videos SET status='new' WHERE id=?", (v["id"],))
        else:
            db.x("UPDATE candidates SET status='error', error=? WHERE id=?", (str(ex)[:500], cid))
        raise


def process_clip(v: dict, dry_run: bool = False) -> int:
    """La clip intera è la finestra candidata: trascrizione + fotogrammi + giudizio + render."""
    from .pipeline import judge_and_render

    if dry_run:
        return 0
    p = None
    try:
        p = prepare_clip(v)
        return judge_and_render(p["v"], p["cand"], p["cid"], p["tr"], p["sheet"], p["times"])
    except Blocked:
        db.x("UPDATE videos SET status='new' WHERE id=?", (v["id"],))
        if p:
            db.x("DELETE FROM candidates WHERE id=?", (p["cid"],))
        raise
    except Exception as ex:
        log.exception("Clip %s fallita", v["url"])
        if p:
            db.x("UPDATE candidates SET status='error', error=? WHERE id=?", (str(ex)[:500], p["cid"]))
            db.x("DELETE FROM clips WHERE candidate_id=? AND status='rendering'", (p["cid"],))
        return 0
    finally:
        if p:
            Path(p["local"]).unlink(missing_ok=True)
