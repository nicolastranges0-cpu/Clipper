"""Step 7 - dashboard locale per approvare le clip (http://localhost:8000)."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Form, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from jinja2 import Environment, FileSystemLoader, select_autoescape

from .. import db
from ..config import cfg

app = FastAPI(title="Clipper")
env = Environment(loader=FileSystemLoader(Path(__file__).parent / "templates"),
                  autoescape=select_autoescape(["html"]))


def _platforms() -> list[str]:
    return [p for p, c in cfg()["publish"]["platforms"].items() if c.get("enabled")]


@app.get("/", response_class=HTMLResponse)
def index(tab: str = "pending_review"):
    clips = [dict(r) for r in db.q(
        "SELECT c.*, v.title AS vtitle, v.url AS vurl, v.channel FROM clips c "
        "LEFT JOIN videos v ON v.id=c.video_id WHERE c.status=? ORDER BY c.score DESC, c.id DESC LIMIT 60",
        (tab,))]
    for c in clips:
        c["posts"] = [dict(p) for p in db.q("SELECT * FROM posts WHERE clip_id=?", (c["id"],))]
    counts = {r["status"]: r["n"] for r in db.q("SELECT status, COUNT(*) n FROM clips GROUP BY status")}
    vstats = {r["status"]: r["n"] for r in db.q("SELECT status, COUNT(*) n FROM videos GROUP BY status")}
    return env.get_template("index.html").render(clips=clips, tab=tab, counts=counts, vstats=vstats,
                                                 platforms=_platforms())


@app.get("/media/{clip_id}")
def media(clip_id: int):
    r = db.q("SELECT path FROM clips WHERE id=?", (clip_id,))
    if not r or not r[0]["path"] or not Path(r[0]["path"]).exists():
        raise HTTPException(404)
    return FileResponse(r[0]["path"], media_type="video/mp4")


@app.post("/clip/{clip_id}/approve")
def approve(clip_id: int, title: str = Form(""), caption: str = Form(""), hashtags: str = Form(""),
            platforms: list[str] = Form(default=[])):
    db.x("UPDATE clips SET title=?, caption=?, hashtags=?, status='approved', reviewed_at=? WHERE id=?",
         (title, caption, hashtags, db.now(), clip_id))
    for p in platforms or _platforms():
        if not db.q("SELECT 1 FROM posts WHERE clip_id=? AND platform=?", (clip_id, p)):
            db.x("INSERT INTO posts(clip_id,platform,created_at) VALUES(?,?,?)", (clip_id, p, db.now()))
    return RedirectResponse("/", status_code=303)


@app.post("/clip/{clip_id}/reject")
def reject(clip_id: int):
    db.x("UPDATE clips SET status='rejected', reviewed_at=? WHERE id=?", (db.now(), clip_id))
    return RedirectResponse("/", status_code=303)


@app.post("/post/{post_id}/retry")
def retry(post_id: int):
    db.x("UPDATE posts SET status='queued', error=NULL WHERE id=?", (post_id,))
    return RedirectResponse("/?tab=approved", status_code=303)
