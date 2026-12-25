"""CLI: python -m clipper <comando>"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from .config import CLIPS_DIR, ROOT, cfg, log


def _pc_busy() -> str | None:
    """Motivo per cui il PC è occupato (render Remotion/ffmpeg di altri, CPU alta), altrimenti None."""
    import ctypes
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout.lower()
    for name in ("chrome-headless-shell.exe", "ffmpeg.exe", "remotion"):
        if name in out:
            return f"processo {name} in esecuzione"

    class FT(ctypes.Structure):
        _fields_ = [("lo", ctypes.c_uint32), ("hi", ctypes.c_uint32)]

    def times():
        i, k, u = FT(), FT(), FT()
        ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(i), ctypes.byref(k), ctypes.byref(u))
        return [(t.hi << 32) | t.lo for t in (i, k, u)]

    a, b = times(), (time.sleep(3), times())[1]
    idle, total = b[0] - a[0], (b[1] - a[1]) + (b[2] - a[2])
    cpu = 100 * (1 - idle / total) if total else 0
    return f"CPU al {cpu:.0f}%" if cpu > 70 else None


def cmd_run(a):
    from . import pipeline
    if a.auto:
        why = _pc_busy()
        if why:
            log.info("Run automatico saltato: PC occupato (%s)", why)
            return
    lock = ROOT / "data" / "run.lock"
    if lock.exists() and lock.stat().st_mtime > time.time() - 4 * 3600:
        log.info("Un altro run è già in corso: salto")
        return
    lock.write_text(str(datetime.now()))
    try:
        pipeline.run(a.video, a.dry_run, a.limit)
    finally:
        lock.unlink(missing_ok=True)


def cmd_compile(a):
    from . import compilation
    if a.dry_run:
        compilation.build_one(dry=True)
        return
    log.info("Compilation create: %d", compilation.build_all())


def cmd_topic(a):
    from . import topic
    log.info("Clip dai video a tema: %d", topic.run(a.limit))


def cmd_viral(a):
    from . import viral
    log.info("Virali rimontati: %d", viral.run(a.limit))


def cmd_discover(a):
    from . import discovery
    discovery.discover()


def cmd_dashboard(a):
    import uvicorn
    from .dashboard.app import app
    log.info("Dashboard su http://localhost:%d", a.port)
    uvicorn.run(app, host="127.0.0.1", port=a.port, log_level="warning")


def cmd_publish(a):
    from .publish import publish
    publish(a.platform, dry=a.dry, force=a.force)


def cmd_login(a):
    from .publish.browser import login_session
    login_session()


def cmd_social(a):
    from .publish.browser import open_social
    open_social()


def cmd_cleanup(a):
    from . import db
    days = cfg()["cleanup"]["delete_rendered_after_days"]
    limit = (datetime.now() - timedelta(days=days)).isoformat()
    n = 0
    for r in db.q("SELECT id, path FROM clips WHERE status IN ('published','rejected') AND reviewed_at < ?", (limit,)):
        d = CLIPS_DIR / f"clip_{r['id']}"
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
            n += 1
    for f in (ROOT / "data" / "tmp").glob("*"):
        if f.stat().st_mtime < time.time() - 86400:
            f.unlink(missing_ok=True)
    log.info("Pulizia: rimosse %d cartelle clip", n)


def cmd_schedule(a):
    bat = ROOT / "clipper.bat"
    tasks = [
        ("Clipper_Run", f'"{bat}" run --auto', ["/SC", "HOURLY", "/MO", "2"]),
        ("Clipper_Publish", f'"{bat}" publish', ["/SC", "HOURLY", "/MO", "1"]),
        ("Clipper_Cleanup", f'"{bat}" cleanup', ["/SC", "DAILY", "/ST", "04:00"]),
    ]
    for name, tr, sched in tasks:
        cmd = ["schtasks", "/Create", "/F", "/TN", name, "/TR", tr, *sched]
        if a.remove:
            cmd = ["schtasks", "/Delete", "/F", "/TN", name]
        r = subprocess.run(cmd, capture_output=True, text=True)
        log.info("%s: %s", name, (r.stdout or r.stderr).strip())


def cmd_cloud(a):
    from . import cloud
    {"prepare": lambda: cloud.prepare(a.limit), "finish": cloud.finish, "export": cloud.export_state}[a.step]()


def cmd_comments(a):
    from . import comments
    comments.prepare() if a.step == "prepare" else comments.send(a.dry)


def cmd_check(a):
    """Diagnosi in un colpo: Claude, Groq, canale di pubblicazione."""
    import os
    from . import judge
    try:
        judge.preflight()
        log.info("Claude: OK")
    except Exception as ex:
        log.error("Claude: %s", ex)
    log.info("Groq: %s", "chiave presente" if os.environ.get("GROQ_API_KEY") else "CHIAVE MANCANTE")
    if os.environ.get("BUFFER_API_KEY"):
        from .publish import buffer
        try:
            log.info("Buffer: canali collegati %s", sorted(buffer.channels()))
        except Exception as ex:
            log.error("Buffer: %s", ex)
    else:
        log.info("Pubblicazione: dal browser (nessuna BUFFER_API_KEY)")


def cmd_trends(a):
    from .trends import analyze
    import json
    pb = analyze(force=True)
    print(json.dumps({k: pb.get(k) for k in ("summary", "winning_topics", "hot_creators", "hook_formulas", "avoid", "format_advice", "search_queries")}, ensure_ascii=False, indent=2))


def main():
    p = argparse.ArgumentParser(prog="clipper", description="Clipper automatico dei momenti virali")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="cerca video, trova momenti, giudica, renderizza")
    r.add_argument("--video", help="analizza solo questo URL")
    r.add_argument("--dry-run", action="store_true", help="mostra solo i picchi trovati")
    r.add_argument("--limit", type=int)
    r.add_argument("--auto", action="store_true", help="(task automatico) salta se il PC è occupato")
    r.set_defaults(f=cmd_run)

    cp = sub.add_parser("compile", help="monta le compilation giornaliere dei momenti migliori")
    cp.add_argument("--dry-run", action="store_true", help="mostra solo quali momenti userebbe")
    cp.set_defaults(f=cmd_compile)

    tp = sub.add_parser("topic", help="clip dai video YouTube sui temi del momento")
    tp.add_argument("--limit", type=int)
    tp.set_defaults(f=cmd_topic)

    vr = sub.add_parser("viral", help="ritrova la fonte degli Shorts virali e li rimonta")
    vr.add_argument("--limit", type=int)
    vr.set_defaults(f=cmd_viral)

    sub.add_parser("trends", help="analizza cosa va virale (mercato + nostri Shorts)").set_defaults(f=cmd_trends)
    sub.add_parser("discover", help="solo ricerca nuovi video").set_defaults(f=cmd_discover)

    d = sub.add_parser("dashboard", help="apre la dashboard di approvazione")
    d.add_argument("--port", type=int, default=8000)
    d.set_defaults(f=cmd_dashboard)

    pb = sub.add_parser("publish", help="pubblica le clip approvate")
    pb.add_argument("--platform", choices=["youtube", "tiktok", "instagram"])
    pb.add_argument("--dry", action="store_true", help="compila tutto ma NON pubblica (YouTube: privato)")
    pb.add_argument("--force", action="store_true", help="ignora orari e limiti")
    pb.set_defaults(f=cmd_publish)

    sub.add_parser("login", help="apre il browser per fare login ai social").set_defaults(f=cmd_login)
    sub.add_parser("cleanup", help="elimina file vecchi").set_defaults(f=cmd_cleanup)
    sub.add_parser("social", help="apre Chrome (account del clipper) sulle pagine di caricamento"
                   ).set_defaults(f=cmd_social)

    cl = sub.add_parser("cloud", help="giro senza PC: prepare -> giudizio della sessione Claude -> finish")
    cl.add_argument("step", choices=["prepare", "finish", "export"])
    cl.add_argument("--limit", type=int)
    cl.set_defaults(f=cmd_cloud)

    cm = sub.add_parser("comments", help="commenti via Buffer: prepare -> risposte della sessione Claude -> send")
    cm.add_argument("step", choices=["prepare", "send"])
    cm.add_argument("--dry", action="store_true", help="controlla le risposte senza inviarle")
    cm.set_defaults(f=cmd_comments)

    sub.add_parser("check", help="controlla login Claude, chiavi e canali").set_defaults(f=cmd_check)

    s = sub.add_parser("schedule", help="crea i task automatici di Windows")
    s.add_argument("--remove", action="store_true")
    s.set_defaults(f=cmd_schedule)

    a = p.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
