"""Step 1 - trova nuovi video/VOD (solo metadati, niente download)."""
from __future__ import annotations

from urllib.parse import quote_plus

import yt_dlp

from . import db
from .config import cfg, log

from .media import YDL_BASE

YDL_FLAT = {**YDL_BASE, "extract_flat": "in_playlist", "skip_download": True, "playlistend": 25}


def _source(url: str) -> str:
    return "twitch" if "twitch.tv" in url else "youtube"


def _entry_url(e: dict) -> str | None:
    url = e.get("webpage_url") or e.get("url")
    if url and url.startswith("http"):
        return url
    if e.get("id") and (e.get("ie_key") == "Youtube" or len(str(e.get("id"))) == 11):
        return f"https://www.youtube.com/watch?v={e['id']}"
    return url


def _title_ok(title: str) -> bool:
    words = cfg()["search"].get("title_must_contain") or []
    t = (title or "").lower()
    if any(x in t for x in cfg()["search"].get("title_exclude") or []):
        return False
    return not words or any(w in t for w in words)


def _duration_ok(d) -> bool:
    if not d:
        return True  # sconosciuta: verifichiamo dopo
    s = cfg()["search"]
    return s["min_duration_min"] * 60 <= d <= s["max_duration_min"] * 60


def _save(e: dict, lang: str | None, channel: str | None = None) -> bool:
    url = _entry_url(e)
    vid = f"{_source(url)}:{e.get('id')}"
    if not url or not e.get("id") or db.q("SELECT 1 FROM videos WHERE id=?", (vid,)):
        return False
    if e.get("live_status") == "is_live" or e.get("is_live"):
        return False  # la live è ancora in corso: la prendiamo quando diventa VOD
    db.x(
        "INSERT INTO videos(id,url,source,title,channel,lang,duration,created_at) VALUES(?,?,?,?,?,?,?,?)",
        (vid, url, _source(url), e.get("title"), channel or e.get("channel") or e.get("uploader"),
         lang, e.get("duration"), db.now()),
    )
    log.info("Nuovo video: %s | %s", e.get("title"), url)
    return True


def discover() -> int:
    c = cfg()
    found = 0
    with yt_dlp.YoutubeDL(YDL_FLAT) as ydl:
        for s in c.get("streamers") or []:
            try:
                info = ydl.extract_info(s["url"], download=False)
                for e in (info.get("entries") or [])[: c.get("latest_vods_per_streamer", 2)]:
                    if _duration_ok(e.get("duration")):
                        found += _save(e, s.get("lang"), s.get("name"))
            except Exception as ex:
                log.warning("Discovery streamer %s fallita: %s", s.get("name"), ex)

        if not c.get("only_streamers"):
            n = c["search"]["results_per_query"]
            for query in c["search"].get("youtube_queries") or []:
                try:
                    # ricerca ordinata per data di caricamento (sp=CAI%3D)
                    url = f"https://www.youtube.com/results?search_query={quote_plus(query)}&sp=CAI%253D"
                    info = ydl.extract_info(url, download=False)
                    for e in (info.get("entries") or [])[:n]:
                        if _title_ok(e.get("title")) and _duration_ok(e.get("duration")):
                            found += _save(e, None)  # lingua letta poi dalla traccia audio originale
                except Exception as ex:
                    log.warning("Ricerca '%s' fallita: %s", query, ex)
    log.info("Discovery completata: %d nuovi video", found)
    return found


def add_manual(url: str, lang: str | None = None) -> str:
    """Aggiunge un singolo video a mano (per test o video scelti da te)."""
    with yt_dlp.YoutubeDL({**YDL_BASE, "skip_download": True}) as ydl:
        e = ydl.extract_info(url, download=False)
    vid = f"{_source(url)}:{e.get('id')}"
    if not db.q("SELECT 1 FROM videos WHERE id=?", (vid,)):
        db.x(
            "INSERT INTO videos(id,url,source,title,channel,lang,duration,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (vid, e.get("webpage_url") or url, _source(url), e.get("title"),
             e.get("channel") or e.get("uploader"), lang, e.get("duration"), db.now()),
        )
    else:
        db.x("UPDATE videos SET status='new' WHERE id=?", (vid,))
    return vid
