"""Step 8 - pubblicazione.

Ogni clip in coda viene caricata subito e PROGRAMMATA sulla piattaforma nel primo slot libero
(config publish.slots): esce all'orario giusto anche a PC spento.
YouTube Studio e TikTok Studio direttamente; Instagram tramite Meta Business Suite.
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta

from .. import db
from ..config import cfg, log
from .errors import NeedsHuman, Unconfirmed


def _uploaders() -> dict:
    from . import instagram, tiktok, youtube
    return {"youtube": youtube.upload, "tiktok": tiktok.upload, "instagram": instagram.upload_scheduled}


def _via_buffer() -> bool:
    """API ufficiale (Buffer) se c'è la chiave, altrimenti browser sul PC."""
    m = cfg()["publish"].get("method", "auto")
    return m == "buffer" or (m == "auto" and bool(os.environ.get("BUFFER_API_KEY")))


# giorni massimi di anticipo (TikTok max 10; Instagram tramite Meta Business Suite)
NATIVE_SCHEDULE = {"youtube": 30, "tiktok": 9, "instagram": 25}


def _day_cap(platform: str) -> int | None:
    """Post al giorno accettati da Buffer (dipende dal piano); None = nessun limite oltre agli slot."""
    return (cfg()["publish"].get("buffer_max_per_day") or {}).get(platform) if _via_buffer() else None


def _horizon(platform: str) -> int:
    if _day_cap(platform):
        return 1  # pochi posti: solo oggi e domani, così su quel canale escono clip fresche
    # piano free Buffer: 10 post in coda per canale -> oggi + 2 giorni a 3 slot = 9 al massimo
    return 2 if _via_buffer() else NATIVE_SCHEDULE.get(platform, 1)


def _slots() -> list[str]:
    return cfg()["publish"].get("slots") or ["12:30", "18:30", "21:30"]


def _taken(platform: str) -> set[str]:
    rows = db.q("SELECT posted_at FROM posts WHERE platform=? AND status IN ('published','scheduled') "
                "AND posted_at IS NOT NULL", (platform,))
    return {r["posted_at"][:16] for r in rows}


def next_free_slot(platform: str, after: datetime | None = None) -> datetime | None:
    """Primo slot libero per la piattaforma, almeno 20 minuti nel futuro."""
    start = datetime.now() + timedelta(minutes=20)
    after = after or start
    nb = cfg()["publish"].get("not_before")  # es. "2026-11-24": non programmare prima di questa data
    if nb:
        start = max(start, datetime.fromisoformat(str(nb)))
        after = max(after, start)
    last = start.date() + timedelta(days=_horizon(platform))  # contato da oggi, non dall'ultima clip messa in coda
    taken, cap = _taken(platform), _day_cap(platform)
    for d in range(_horizon(platform) + 1):
        day = (after + timedelta(days=d)).date()
        if day > last:
            break
        if cap and sum(t[:10] == day.isoformat() for t in taken) >= cap:
            continue
        for hm in _slots():
            h, m = map(int, hm.split(":"))
            t = datetime(day.year, day.month, day.day, h, m)
            if t >= after and t.isoformat()[:16] not in taken:
                return t
    return None


def _current_slot() -> datetime | None:
    """Lo slot in corso (da HH:MM a 59 minuti dopo), se c'è."""
    now = datetime.now()
    for hm in _slots():
        h, m = map(int, hm.split(":"))
        t = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if t <= now < t + timedelta(minutes=59):
            return t
    return None


def _queued(platform: str) -> list[dict]:
    return [dict(r) for r in db.q(
        "SELECT p.id pid, c.* FROM posts p JOIN clips c ON c.id=p.clip_id "
        "WHERE p.platform=? AND p.status='queued' AND c.status IN ('approved','published') "
        "ORDER BY c.score DESC, p.id", (platform,))]


def publish(platform_filter: str | None = None, dry: bool = False, force: bool = False):
    plats = [k for k, v in cfg()["publish"]["platforms"].items() if v.get("enabled")]
    if platform_filter:
        plats = [platform_filter]
    jobs: list[tuple[str, dict, datetime | None]] = []
    for plat in plats:
        q = _queued(plat)
        if not q:
            continue
        if plat in NATIVE_SCHEDULE and not dry:
            after = None
            for clip in q:  # tutta la coda, ognuna nel suo slot
                when = next_free_slot(plat, after)
                if not when:
                    break
                jobs.append((plat, clip, when))
                after = when + timedelta(minutes=1)
                if _day_cap(plat):  # posti contati: uno per giro, alla clip col punteggio più alto
                    break
        else:
            slot = _current_slot()
            if dry or force or (slot and slot.isoformat()[:16] not in _taken(plat)):
                jobs.append((plat, q[0], None))
    if not jobs:
        log.info("Niente da pubblicare o programmare ora")
        return

    if _via_buffer():
        from . import buffer
        for plat, clip, when in jobs:
            _one(None, plat, clip, when, dry, buffer.uploader(plat))
            time.sleep(1)
        return

    from playwright.sync_api import sync_playwright

    from .browser import connect_open_chrome, open_context, pause
    up = _uploaders()
    with sync_playwright() as pw:
        ctx = connect_open_chrome(pw)  # se hai aperto "Stream Chaos - Social", lavora lì (lo vedi)
        own = ctx is None
        if own:
            ctx = open_context(pw)
        try:
            for plat, clip, when in jobs:
                _one(ctx, plat, clip, when, dry, up[plat])
                pause(10, 30)
        finally:
            if own:
                ctx.close()


def _one(ctx, plat: str, clip: dict, when: datetime | None, dry: bool, upload):
    page = ctx.new_page() if ctx else None
    desc = f"{clip['caption']}\n\n{clip['hashtags']}".strip()
    what = f"programmo per {when:%d/%m %H:%M}" if when else ("PROVA" if dry else "pubblico ora")
    log.info("Clip %s su %s: %s", clip["id"], plat, what)
    db.x("UPDATE posts SET attempts=attempts+1 WHERE id=?", (clip["pid"],))
    try:
        extra = {"when": when} if when else {}
        url = upload(page, clip["path"], clip["title"] or "", desc, dry=dry, **extra)
        if dry:
            log.info("Prova completata su %s (non pubblicato)", plat)
            return
        stamp = when or _current_slot() or datetime.now().replace(second=0, microsecond=0)
        db.x("UPDATE posts SET status=?, url=?, posted_at=?, error=NULL WHERE id=?",
             ("scheduled" if when else "published", url, stamp.isoformat(timespec="seconds"), clip["pid"]))
        _refresh_clip(clip["id"])
    except Unconfirmed as ex:  # inviato: slot occupato, nessun nuovo tentativo
        log.warning("%s: %s", plat, ex)
        stamp = when or datetime.now().replace(second=0, microsecond=0)
        db.x("UPDATE posts SET status='scheduled', posted_at=?, error=? WHERE id=?",
             (stamp.isoformat(timespec="seconds"), str(ex)[:400], clip["pid"]))
        _refresh_clip(clip["id"])
    except NeedsHuman as ex:
        log.warning("%s: %s", plat, ex)
        db.x("UPDATE posts SET status='needs_attention', error=? WHERE id=?", (str(ex), clip["pid"]))
    except Exception as ex:
        log.exception("Pubblicazione %s fallita", plat)
        try:
            if page:
                page.screenshot(path=f"{clip['path']}.{plat}.error.png")
        except Exception:
            pass
        att = db.q("SELECT attempts FROM posts WHERE id=?", (clip["pid"],))[0]["attempts"]
        db.x("UPDATE posts SET status=?, error=? WHERE id=?",
             ("failed" if att >= 3 else "queued", str(ex)[:400], clip["pid"]))
    finally:
        if page:
            page.close()


def _refresh_clip(clip_id: int):
    left = db.q("SELECT COUNT(*) n FROM posts WHERE clip_id=? AND status NOT IN ('published','scheduled')",
                (clip_id,))[0]["n"]
    if left == 0:
        db.x("UPDATE clips SET status='published' WHERE id=?", (clip_id,))
