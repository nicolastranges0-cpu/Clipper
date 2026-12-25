"""Giro straordinario: clip Twitch fresche + video a tema + virali + compilation."""
from datetime import datetime
from clipper import db, twitch_clips, compilation, viral, topic, trends
from clipper.config import log, ROOT
lock = ROOT / "data" / "run.lock"; lock.write_text(str(datetime.now()))
try:
    try:
        trends.analyze()
    except Exception:
        log.exception("trend")
    twitch_clips.discover_clips()
    n = 0
    for v in [dict(r) for r in db.q("SELECT * FROM videos WHERE status='new' AND source='twitch_clip' "
                                    "ORDER BY created_at DESC, views DESC LIMIT 30")]:
        n += twitch_clips.process_clip(v); db.x("UPDATE videos SET status='done' WHERE id=?", (v["id"],))
    log.info("GIRO: twitch -> %d", n)
    for name, fn in (("video a tema", lambda: topic.run(limit=2)), ("virali", viral.run)):
        try:
            log.info("GIRO: %s -> %d", name, fn())
        except Exception:
            log.exception(name)
    log.info("GIRO: compilation -> %d", compilation.build_all())
finally:
    lock.unlink(missing_ok=True)
