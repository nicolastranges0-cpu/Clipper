"""Fonte 3 - Shorts GIÀ virali di altri clipper, su qualsiasi tema.

1. Cerca su YouTube gli Shorts recenti con molte visualizzazioni.
2. Li trascrive e Haiku dice da quale streamer vengono (Twitch o YouTube).
3. Ritrova il momento ORIGINALE:
   - live YouTube -> sottotitoli automatici del VOD (leggeri, con i tempi): confronto del testo;
   - Twitch -> clip più viste dello streamer nella settimana: confronto delle trascrizioni.
4. Rimonta il momento dalla fonte con il nostro stile e lo mette in coda (il pubblico l'ha già premiato).
"""
from __future__ import annotations

import json
import math
import re
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from . import db
from .config import TMP_DIR, Blocked, cfg, log
from .media import ydl

WORD = re.compile(r"[a-zà-ù0-9']+")


def _conf() -> dict:
    return cfg().get("viral") or {}


# ---------------------------------------------------------------------------- 1. ricerca
def find_viral() -> list[dict]:
    c = _conf()
    since = (datetime.now() - timedelta(days=c.get("max_age_days", 3))).strftime("%Y%m%d")
    ids: dict[str, None] = {}
    for q in c.get("queries") or []:
        url = ("https://www.youtube.com/results?search_query="
               + urllib.request.quote(q) + "&sp=EgIIAw%253D%253D")  # filtro "questa settimana"
        try:
            with ydl(extract_flat=True, playlistend=40) as y:
                info = y.extract_info(url, download=False)
        except Exception as ex:
            log.warning("Ricerca virali '%s' fallita: %s", q, str(ex)[:120])
            continue
        for e in info.get("entries") or []:
            d = e.get("duration")
            if e.get("id") and len(e["id"]) == 11 and (d is None or d <= 90):
                ids[e["id"]] = None
    out = []
    own = (cfg()["publish"].get("brand_handle") or "").lstrip("@").lower()
    for vid in ids:
        if db.q("SELECT 1 FROM videos WHERE id=?", (f"viral:{vid}",)):
            continue
        try:
            with ydl(skip_download=True) as y:
                m = y.extract_info(f"https://www.youtube.com/watch?v={vid}", download=False)
        except Exception:
            continue
        dur, views = m.get("duration") or 0, m.get("view_count") or 0
        if not (12 <= dur <= 90) or m.get("is_live") or m.get("was_live"):
            continue
        if (m.get("upload_date") or "") < since or views < c.get("min_views", 20000):
            continue
        if own and own in (m.get("channel") or "").replace(" ", "").lower():
            continue
        out.append({"id": vid, "url": m["webpage_url"], "title": m.get("title") or "", "views": views,
                    "dur": dur, "channel": m.get("channel") or "", "desc": (m.get("description") or "")[:600]})
    out.sort(key=lambda r: r["views"], reverse=True)
    log.info("Shorts virali nuovi: %d", len(out))
    return out


# ---------------------------------------------------------------------------- 2. chi è lo streamer
def _identify(s: dict, text: str) -> dict:
    from .judge import _extract_json, ask_claude

    prompt = f"""Questo è uno Short di un canale di clip, ripreso dalla live di uno streamer.
Canale dello Short: {s['channel']}
Titolo: {s['title']}
Descrizione: {s['desc']}
Trascrizione: {text[:1500]}

Da quale streamer viene il momento e dove trasmette? Rispondi SOLO con JSON:
{{"streamer": "nome", "platform": "twitch" | "youtube" | "unknown", "twitch_login": "login twitch o null",
"youtube_handle": "@handle del canale YouTube dello streamer o null", "confidence": 0-1}}
Esempi noti: xQc, Kai Cenat, CaseOh, Jynxzi, summit1g, Lirik trasmettono su twitch;
IShowSpeed trasmette su youtube (@IShowSpeed). Se non lo sai, platform "unknown"."""
    try:
        return _extract_json(ask_claude(prompt))
    except Blocked:
        raise
    except Exception as ex:
        log.warning("Haiku non ha riconosciuto lo streamer: %s", ex)
        return {"platform": "unknown"}


# ---------------------------------------------------------------------------- 3. ritrovare il momento
def _tokens(text: str) -> list[str]:
    return WORD.findall(text.lower())


def _match(short_words: list[str], src: list[tuple[float, str]]) -> tuple[float, float, float]:
    """(punteggio 0-1, inizio, fine) del tratto della fonte che contiene le stesse frasi dello Short."""
    want = set(zip(short_words, short_words[1:]))
    if len(want) < 4 or len(src) < 4:
        return 0.0, 0.0, 0.0
    words = [w for _, w in src]
    n = len(short_words) + 10
    best = (0.0, 0, 0)
    for i in range(0, max(1, len(words) - n + 1), 3):
        hits = [k for k in range(i, min(i + n, len(words) - 1)) if (words[k], words[k + 1]) in want]
        if hits:
            have = set(zip(words[i:i + n], words[i + 1:i + n + 1]))
            common = len(have & want)
            # rispetto al testo più corto: la clip Twitch può essere solo un pezzo dello Short (o viceversa)
            sc = common / max(1, min(len(want), len(have))) if common >= 6 else 0.0
            if sc > best[0]:
                best = (sc, hits[0], hits[-1] + 1)
    sc, a, b = best
    return sc, src[a][0], src[min(b, len(src) - 1)][0]


def _yt_caption_words(url: str) -> list[tuple[float, str]]:
    """Parole con tempo dai sottotitoli automatici (json3) di un VOD YouTube."""
    with ydl(skip_download=True, writeautomaticsub=True, subtitlesformat="json3",
             subtitleslangs=[".*-orig", "en", "it"], outtmpl=str(TMP_DIR / "vodsub.%(ext)s")) as y:
        info = y.extract_info(url, download=False)
        subs = info.get("automatic_captions") or {}
        lang = next((k for k in subs if k.endswith("-orig")), None) or ("en" if "en" in subs else
                                                                        "it" if "it" in subs else None)
        if not lang:
            return []
        fmt = next((f for f in subs[lang] if f.get("ext") == "json3"), None)
        if not fmt:
            return []
        data = json.loads(y.urlopen(fmt["url"]).read().decode("utf-8"))
    out = []
    for ev in data.get("events") or []:
        t0 = (ev.get("tStartMs") or 0) / 1000
        for sg in ev.get("segs") or []:
            for w in _tokens(sg.get("utf8") or ""):
                out.append((t0 + (sg.get("tOffsetMs") or 0) / 1000, w))
    return out


def _find_on_youtube(handle: str, short_words: list[str], c: dict) -> dict | None:
    handle = "@" + handle.lstrip("@")
    try:
        with ydl(extract_flat=True, playlistend=c.get("vods_to_check", 4)) as y:
            info = y.extract_info(f"https://www.youtube.com/{handle}/streams", download=False)
    except Exception as ex:
        log.warning("Live di %s non trovate: %s", handle, str(ex)[:120])
        return None
    for e in info.get("entries") or []:
        url = e.get("url") or f"https://www.youtube.com/watch?v={e['id']}"
        try:
            words = _yt_caption_words(url)
        except Exception as ex:
            log.info("  sottotitoli non disponibili per %s (%s)", url, str(ex)[:80])
            continue
        sc, a, b = _match(short_words, words)
        log.info("  VOD %s: somiglianza %.2f", e.get("title", url)[:50], sc)
        if sc >= c.get("min_match", 0.35):
            return {"url": url, "start": a, "end": b, "score": sc, "title": e.get("title") or ""}
    return None


def _find_on_twitch(login: str, short_words: list[str], c: dict) -> dict | None:
    from .transcribe import extract_audio, transcribe

    try:
        with ydl(extract_flat="in_playlist", playlistend=100) as y:
            info = y.extract_info(f"https://www.twitch.tv/{login}/clips?filter=clips&range=7d", download=False)
    except Exception as ex:
        log.warning("Clip Twitch di %s non disponibili: %s", login, str(ex)[:120])
        return None
    clips = sorted(info.get("entries") or [], key=lambda e: e.get("view_count") or 0, reverse=True)
    for e in clips[: c.get("twitch_clips_to_check", 15)]:
        try:
            with ydl(format="worstaudio/worst", outtmpl=str(TMP_DIR / "vclip.%(ext)s")) as y:
                inf = y.extract_info(e["url"], download=True)
                local = y.prepare_filename(inf)
            audio = extract_audio(local, 0, float(e.get("duration") or 60), "vclip.mp3")
            Path(local).unlink(missing_ok=True)
            tr = transcribe(audio)
            Path(audio).unlink(missing_ok=True)
        except Blocked:
            raise
        except Exception as ex:
            log.info("  clip %s saltata: %s", e.get("id"), str(ex)[:80])
            continue
        sc, a, b = _match(short_words, [(w["start"], t) for w in tr["words"] for t in _tokens(w["word"])])
        log.info("  clip %s (%s views): somiglianza %.2f", e.get("title", "")[:40], e.get("view_count"), sc)
        if sc >= c.get("min_match", 0.35):
            return {"url": e["url"], "start": a, "end": b, "score": sc, "title": e.get("title") or "",
                    "duration": e.get("duration")}
    return None


# ---------------------------------------------------------------------------- 4. rimontaggio
def _remake(s: dict, who: dict, src: dict) -> int:
    from . import frames
    from .pipeline import judge_and_render
    from .transcribe import extract_audio, transcribe

    is_clip = "twitch.tv" in src["url"]
    local = None
    url = src["url"]
    if is_clip:  # clip Twitch piccola: si scarica una volta e si lavora sul file
        with ydl(format="1080/720/480/best[format_id!*=portrait]",
                 outtmpl=str(TMP_DIR / f"vsrc_{s['id']}.%(ext)s")) as y:
            local = y.prepare_filename(y.extract_info(url, download=True))
        url = local
        w0, w1 = 0.0, float(src.get("duration") or src["end"] + 5)
    else:  # margine attorno al tratto ritrovato: Haiku sceglie il taglio preciso
        w0 = max(0.0, src["start"] - 12)
        w1 = src["end"] + 10 + max(0, s["dur"] - (src["end"] - src["start"]))
    vid = f"viral_src:{s['id']}"
    db.x("INSERT OR REPLACE INTO videos(id,url,source,title,channel,views,status,created_at) "
         "VALUES(?,?,?,?,?,?,?,?)", (vid, src["url"], "viral", src.get("title") or s["title"],
                                     who.get("streamer") or s["channel"], s["views"], "processing", db.now()))
    cand = {"win_start": w0, "win_end": w1, "peak": src["start"],
            "signal_score": round(math.log10(max(s["views"], 1)) * 2, 1), "chat_sample": "",
            "popularity": f"Momento GIÀ VIRALE: uno Short di un altro canale con questo momento ha "
                          f"{s['views']} visualizzazioni (titolo: \"{s['title']}\"). Tagliane la parte "
                          f"migliore e scrivi un titolo/hook ancora più forte, diverso dal loro."}
    cid = db.x("INSERT INTO candidates(video_id,win_start,win_end,peak,signal_score,chat_sample,created_at) "
               "VALUES(?,?,?,?,?,?,?)", (vid, w0, w1, src["start"], cand["signal_score"], "", db.now()))
    try:
        audio = extract_audio(url, w0, w1, f"cand_{cid}.mp3")
        tr = transcribe(audio)
        Path(audio).unlink(missing_ok=True)
        db.x("UPDATE candidates SET transcript=? WHERE id=?", (db.dumps(tr), cid))
        sheet = TMP_DIR / f"cand_{cid}_frames.jpg"
        times = frames.contact_sheet(url, w0, w1 - w0, sheet)
        v = {"id": vid, "url": url, "title": src.get("title") or s["title"],
             "channel": who.get("streamer") or s["channel"]}
        return judge_and_render(v, cand, cid, tr, sheet, times, force=True)
    except Blocked:
        db.x("DELETE FROM candidates WHERE id=?", (cid,))
        raise
    except Exception as ex:
        log.exception("Rimontaggio virale fallito")
        db.x("UPDATE candidates SET status='error', error=? WHERE id=?", (str(ex)[:500], cid))
        db.x("DELETE FROM clips WHERE candidate_id=? AND status='rendering'", (cid,))
        return 0
    finally:
        db.x("UPDATE videos SET status='done' WHERE id=?", (vid,))
        if local:
            Path(local).unlink(missing_ok=True)


def run(limit: int | None = None) -> int:
    from .transcribe import extract_audio, transcribe

    c = _conf()
    if not c.get("enabled", True):
        return 0
    made = 0
    for s in find_viral()[: limit or c.get("max_per_run", 3)]:
        log.info("=== Short virale: %s | %s | %d views", s["channel"], s["title"], s["views"])
        status, note = "notfound", ""
        try:
            audio = extract_audio(s["url"], 0, s["dur"], f"viral_{s['id']}.mp3")
            tr = transcribe(audio)
            Path(audio).unlink(missing_ok=True)
            who = _identify(s, tr.get("text") or "")
            log.info("  fonte secondo Haiku: %s", who)
            words = _tokens(tr.get("text") or "")
            src = None
            if who.get("platform") == "youtube" and who.get("youtube_handle"):
                src = _find_on_youtube(who["youtube_handle"], words, c)
            elif who.get("platform") == "twitch" and who.get("twitch_login"):
                src = _find_on_twitch(who["twitch_login"], words, c)
            if src:
                log.info("  momento originale trovato: %s @ %.0fs (somiglianza %.2f)",
                         src["url"], src["start"], src["score"])
                made += _remake(s, who, src)
                status = "done"
            else:
                note = f"fonte non trovata ({who.get('streamer')}, {who.get('platform')})"
                log.info("  %s", note)
        except Blocked:
            raise
        except Exception as ex:
            log.exception("Short virale %s fallito", s["url"])
            status, note = "error", str(ex)[:300]
        db.x("INSERT OR REPLACE INTO videos(id,url,source,title,channel,views,status,error,created_at) "
             "VALUES(?,?,?,?,?,?,?,?,?)", (f"viral:{s['id']}", s["url"], "viral_short", s["title"],
                                           s["channel"], s["views"], status, note, db.now()))
    log.info("Virali rimontati: %d", made)
    return made
