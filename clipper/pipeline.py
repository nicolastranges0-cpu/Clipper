"""Orchestrazione degli step 1-6 per i video nuovi."""
from __future__ import annotations

import os

from . import candidates, db, discovery, frames, judge, render, signals, transcribe, twitch_clips
from .config import TMP_DIR, Blocked, cfg, log


def _caption(j: dict, channel: str, url: str) -> tuple[str, str]:
    tags = list(dict.fromkeys((j.get("hashtags") or []) + cfg()["publish"]["default_hashtags"]))[:10]
    tags = [t if t.startswith("#") else f"#{t}" for t in tags]
    cap = f"{j.get('caption_it', '').strip()}\n\n{j.get('caption_en', '').strip()}\n\n🎥 {channel}"
    return cap.strip(), " ".join(tags)


def process_video(v: dict, dry_run: bool = False) -> int:
    log.info("=== Analisi: %s (%s)", v["title"], v["url"])
    db.x("UPDATE videos SET status='processing' WHERE id=?", (v["id"],))
    dur = v.get("duration") or 0
    if not dur:
        from .media import ydl
        with ydl(skip_download=True) as y:
            dur = y.extract_info(v["url"], download=False).get("duration") or 0
    if not dur:
        raise RuntimeError("Durata sconosciuta")

    counts, kws, msgs = signals.chat_signal(v["url"], dur)
    loud, full_audio, lang = signals.audio_signal(v["url"], dur)
    if not v.get("lang") and lang:  # gli streamer in config hanno la lingua impostata a mano
        v["lang"] = lang
        db.x("UPDATE videos SET lang=? WHERE id=?", (lang, v["id"]))
    log.info("Lingua audio originale: %s", v.get("lang") or "auto")
    allowed = cfg()["search"].get("allowed_languages") or []
    if allowed and v.get("lang") and v["lang"] not in allowed:
        os.remove(full_audio)
        raise RuntimeError(f"lingua {v['lang']} non tra quelle ammesse {allowed}: video saltato")
    try:
        return _process_candidates(v, dur, counts, kws, msgs, loud, full_audio, dry_run)
    finally:
        if os.path.exists(full_audio):
            os.remove(full_audio)


def _process_candidates(v, dur, counts, kws, msgs, loud, full_audio, dry_run) -> int:
    score = signals.combined_score(counts, kws, loud)
    cands = candidates.pick(score, msgs)
    log.info("Candidati trovati: %d", len(cands))
    if dry_run:
        for c in cands:
            log.info("  picco %s  score %.1f  finestra %s-%s", _hms(c["peak"]), c["signal_score"],
                     _hms(c["win_start"]), _hms(c["win_end"]))
        return 0

    made = 0
    for c in cands:
        cid = db.x("INSERT INTO candidates(video_id,win_start,win_end,peak,signal_score,chat_sample,created_at) "
                   "VALUES(?,?,?,?,?,?,?)", (v["id"], c["win_start"], c["win_end"], c["peak"],
                                             c["signal_score"], c["chat_sample"], db.now()))
        try:
            audio = transcribe.extract_audio(full_audio, c["win_start"], c["win_end"], f"cand_{cid}.mp3")
            tr = transcribe.transcribe(audio, v.get("lang"))
            os.remove(audio)
            db.x("UPDATE candidates SET transcript=? WHERE id=?", (db.dumps(tr), cid))

            sheet = TMP_DIR / f"cand_{cid}_frames.jpg"
            times = frames.contact_sheet(v["url"], c["win_start"], c["win_end"] - c["win_start"], sheet)
            made += judge_and_render(v, c, cid, tr, sheet, times)
        except Blocked:
            db.x("DELETE FROM candidates WHERE id=?", (cid,))
            raise
        except Exception as ex:
            log.exception("Candidato %s fallito", cid)
            db.x("UPDATE candidates SET status='error', error=? WHERE id=?", (str(ex)[:500], cid))
            db.x("DELETE FROM clips WHERE candidate_id=? AND status='rendering'", (cid,))
    return made


def judge_and_render(v: dict, c: dict, cid: int, tr: dict, sheet, times, force: bool = False) -> int:
    """Haiku giudica (testo + fotogrammi); se è buona renderizza e mette la clip in coda. Ritorna 1/0."""
    j = judge.judge(v, c, tr, str(sheet), times)
    sheet.unlink(missing_ok=True)
    return apply_judgement(v, c, cid, tr, j, force)


def edit_choices(j: dict) -> dict:
    return {k: j.get(k) for k in ("layout", "facecam", "focus_x", "context", "emphasis") if j.get(k) is not None}


def apply_judgement(v: dict, c: dict, cid: int, tr: dict, j: dict, force: bool = False) -> int:
    """Dal giudizio già pronto (CLI o sessione cloud) al video montato e in coda."""
    db.x("UPDATE candidates SET judge=? WHERE id=?", (db.dumps(j), cid))
    if force and j.get("end", 0) > j.get("start", 0):  # momento già virale: si tiene comunque
        j["is_good"] = True
    if not j["is_good"]:
        db.x("UPDATE candidates SET status='rejected' WHERE id=?", (cid,))
        return 0
    abs_start = c["win_start"] + j["start"]
    clip_dur = j["end"] - j["start"]
    words = [{"word": w["word"], "start": w["start"] - j["start"], "end": w["end"] - j["start"]}
             for w in tr["words"] if w["end"] > j["start"] and w["start"] < j["end"]]
    caption, tags = _caption(j, v.get("channel") or "", v["url"])
    clip_id = db.x(
        "INSERT INTO clips(candidate_id,video_id,start,end,title,hook,caption,hashtags,score,reason,lang,"
        "status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,'rendering',?)",
        (cid, v["id"], abs_start, abs_start + clip_dur, j.get("title"), j.get("hook"), caption, tags,
         j["score"], j.get("reason"), tr.get("language"), db.now()))
    path = render.render(clip_id, v["url"], abs_start, clip_dur, words, j.get("hook", ""),
                         _credit(v.get("channel")), edit_choices(j))
    db.x("UPDATE clips SET path=?, status='pending_review' WHERE id=?", (path, clip_id))
    db.x("UPDATE candidates SET status='rendered' WHERE id=?", (cid,))
    auto = cfg()["publish"].get("auto_approve_min_score")
    if force or (auto is not None and j["score"] >= float(auto)):
        db.x("UPDATE clips SET status='approved', reviewed_at=? WHERE id=?", (db.now(), clip_id))
        for plat, pc in cfg()["publish"]["platforms"].items():
            if pc.get("enabled"):
                db.x("INSERT INTO posts(clip_id,platform,created_at) VALUES(?,?,?)", (clip_id, plat, db.now()))
        log.info("Clip %s approvata in automatico (score %.0f)", clip_id, j["score"])
    return 1


def _credit(channel: str | None) -> str:
    brand = cfg()["publish"].get("brand_handle") or ""
    parts = [f"clip: {channel}" if channel else "", brand]
    return "   ·   ".join(p for p in parts if p)


def _hms(s: float) -> str:
    s = int(s)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def _hours_ago(h: int) -> str:
    from datetime import datetime, timedelta
    return (datetime.now() - timedelta(hours=h)).isoformat(timespec="seconds")


def expire_stale():
    """Autonomia: le clip in coda da troppi giorni (i trend sono passati) non escono più."""
    days = cfg()["publish"].get("max_queue_age_days", 4)
    n = db.q("SELECT COUNT(*) n FROM posts p JOIN clips c ON c.id=p.clip_id WHERE p.status='queued' "
             "AND c.created_at < datetime('now', ?)", (f"-{days} days",))[0]["n"]
    if n:
        db.x("UPDATE posts SET status='expired' WHERE status='queued' AND clip_id IN "
             "(SELECT id FROM clips WHERE created_at < datetime('now', ?))", (f"-{days} days",))
        log.info("Coda: %d post scaduti (clip troppo vecchie)", n)


def run(video_url: str | None = None, dry_run: bool = False, limit: int | None = None):
    try:
        return _run(video_url, dry_run, limit)
    except Blocked as ex:
        log.error("GIRO FERMATO: %s", ex)
        return 0


def _run(video_url: str | None = None, dry_run: bool = False, limit: int | None = None):
    if video_url:
        vids = [discovery.add_manual(video_url)]
        rows = [dict(r) for r in db.q("SELECT * FROM videos WHERE id=?", (vids[0],))]
    else:
        db.x("UPDATE videos SET status='new' WHERE status='processing'")  # giri interrotti a metà
        if not dry_run:
            judge.preflight()
        try:  # analisi di mercato: al massimo una volta al giorno, guida giudizio e ricerche
            from . import trends
            trends.analyze()
        except Blocked:
            raise
        except Exception:
            log.exception("Analisi trend fallita")
        discovery.discover()
        twitch_clips.discover_clips()
        limit = limit or cfg()["search"]["max_new_videos_per_run"]
        rows = [dict(r) for r in db.q("SELECT * FROM videos WHERE status='new' AND source NOT IN ('twitch_clip','youtube_topic') "
                                      "ORDER BY created_at LIMIT ?", (limit,))]
    total = 0
    # prima le clip degli spettatori (più viste prima): leggere e con il momento già validato dal pubblico
    if not video_url:
        n_clips = (cfg().get("twitch_clips") or {}).get("max_per_run", 10)
        for v in [dict(r) for r in db.q("SELECT * FROM videos WHERE status='new' AND source='twitch_clip' "
                                        "AND created_at > ? ORDER BY views DESC LIMIT ?", (_hours_ago(36), n_clips))]:
            total += twitch_clips.process_clip(v, dry_run)
            if not dry_run:
                db.x("UPDATE videos SET status='done' WHERE id=?", (v["id"],))
    for v in rows:
        try:
            total += process_video(v, dry_run)
            db.x("UPDATE videos SET status=? WHERE id=?", ("new" if dry_run else "done", v["id"]))
        except Blocked:
            db.x("UPDATE videos SET status='new' WHERE id=?", (v["id"],))
            raise
        except Exception as ex:
            log.exception("Video fallito: %s", v["url"])
            db.x("UPDATE videos SET status='error', error=? WHERE id=?", (str(ex)[:500], v["id"]))
    if not video_url and not dry_run:
        try:
            from . import topic
            total += topic.run()
        except Blocked:
            raise
        except Exception:
            log.exception("Video a tema falliti")
        try:
            from . import viral
            total += viral.run()
        except Blocked:
            raise
        except Exception:
            log.exception("Ricerca virali fallita")
        try:
            from . import compilation
            total += compilation.build_all()
        except Exception:
            log.exception("Compilation fallita")
        expire_stale()
    log.info("Run completato: %d nuove clip", total)
    return total
