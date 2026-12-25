"""Giro completo senza PC, dentro una sessione cloud di Claude Code.

  prepare  scarica e trascrive le clip migliori, crea data/jobs/<id>/ (prompt.md + fotogrammi.jpg)
  [la sessione Claude guarda ogni cartella e scrive answer.json: il giudizio è suo, niente CLI annidata]
  finish   monta le clip approvate, le programma via API e salva la memoria in state/state.json

La macchina cloud riparte da zero ogni volta: ciò che va ricordato sta in state/, salvato con git.
"""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from . import db, judge, twitch_clips
from .config import DATA, ROOT, Blocked, cfg, log

JOBS = DATA / "jobs"
STATE = ROOT / "state" / "state.json"
CLIP_COLS = ("id", "video_id", "title", "reason", "score", "status", "created_at", "views")
POST_COLS = ("id", "clip_id", "platform", "status", "url", "attempts", "posted_at", "created_at")


def export_state():
    since = (datetime.now() - timedelta(days=45)).isoformat()
    # solo ciò che non deve ripetersi: id già lavorati, clip e post usciti (nessuna chiave o login)
    st = {"videos": [r["id"] for r in db.q("SELECT id FROM videos WHERE status IN ('done','error','processing') "
                                           "AND created_at > ? ORDER BY id", (since,))],
          "clips": [{k: r[k] for k in CLIP_COLS} for r in db.q("SELECT * FROM clips WHERE created_at > ? "
                                                               "AND status='published' ORDER BY id", (since,))],
          "posts": [{k: r[k] for k in POST_COLS} for r in db.q("SELECT * FROM posts WHERE created_at > ? AND "
                                                               "status IN ('published','scheduled') ORDER BY id", (since,))]}
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    log.info("Memoria salvata: %d video, %d clip, %d post", len(st["videos"]), len(st["clips"]), len(st["posts"]))


def import_state():
    if not STATE.exists():
        return
    st = json.loads(STATE.read_text(encoding="utf-8"))
    with db.connect() as con:
        con.executemany("INSERT OR IGNORE INTO videos(id,url,source,status,created_at) VALUES(?,'','stato','done',?)",
                        [(v, db.now()) for v in st.get("videos", [])])
        for table, cols in (("clips", CLIP_COLS), ("posts", POST_COLS)):
            con.executemany(f"INSERT OR IGNORE INTO {table}({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                            [tuple(r.get(k) for k in cols) for r in st.get(table, [])])


def prepare(limit: int | None = None):
    import_state()
    shutil.rmtree(JOBS, ignore_errors=True)
    JOBS.mkdir(parents=True)
    twitch_clips.discover_clips()
    limit = limit or (cfg().get("cloud") or {}).get("clips_per_run", 12)
    from .pipeline import _hours_ago
    rows = twitch_clips.pick([dict(r) for r in db.q("SELECT * FROM videos WHERE status='new' AND "
                                                    "source='twitch_clip' AND created_at > ?", (_hours_ago(36),))], limit)
    n = 0
    for v in rows:
        try:
            p = twitch_clips.prepare_clip(v)
        except Blocked as ex:
            log.error("Preparazione fermata: %s", ex)
            break
        except Exception as ex:
            log.warning("Clip saltata (%s): %s", v["title"], str(ex)[:150])
            db.x("UPDATE videos SET status='error' WHERE id=?", (v["id"],))
            continue
        d = JOBS / str(p["cid"])
        d.mkdir()
        has_sheet = bool(p["times"]) and Path(p["sheet"]).exists()
        (d / "prompt.md").write_text(judge.build_prompt(p["v"], p["cand"], p["tr"], str(p["sheet"]) if has_sheet else None,
                                                        p["times"]), encoding="utf-8")
        if has_sheet:
            shutil.move(p["sheet"], d / "fotogrammi.jpg")
        shutil.move(p["local"], d / "src.mp4")
        (d / "job.json").write_text(json.dumps({"video_id": v["id"], "channel": v["channel"], "cand": p["cand"],
                                                "tr": p["tr"]}, ensure_ascii=False), encoding="utf-8")
        n += 1
    log.info("Pronte da giudicare: %d cartelle in %s", n, JOBS)


def finish():
    from .pipeline import apply_judgement
    from .publish import publish

    made = 0
    for d in sorted(JOBS.glob("*"), key=lambda p: int(p.name) if p.name.isdigit() else 0):
        if not (d / "answer.json").exists():
            log.warning("Cartella %s senza answer.json: saltata", d.name)
            continue
        cid = int(d.name)
        job = json.loads((d / "job.json").read_text(encoding="utf-8"))
        try:
            j = judge.normalize(judge._extract_json((d / "answer.json").read_text(encoding="utf-8")), job["cand"])
            v = {"id": job["video_id"], "url": str((d / "src.mp4").resolve()), "channel": job["channel"]}
            made += apply_judgement(v, job["cand"], cid, job["tr"], j)
            db.x("UPDATE videos SET status='done' WHERE id=?", (job["video_id"],))
        except Exception as ex:
            log.exception("Montaggio %s fallito", cid)
            db.x("UPDATE candidates SET status='error', error=? WHERE id=?", (str(ex)[:500], cid))
            db.x("DELETE FROM clips WHERE candidate_id=? AND status='rendering'", (cid,))
    log.info("Clip montate: %d", made)
    try:
        publish()
    finally:
        export_state()
