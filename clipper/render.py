"""Step 6 - montaggio verticale 9:16 con sottotitoli karaoke, hook e credito."""
from __future__ import annotations

import os
import re

from pathlib import Path

from . import edit
from .config import CLIPS_DIR, cfg, log
from .media import run_ffmpeg


def _ts(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _esc(s: str) -> str:
    return (s or "").replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


# parolacce e insulti nei sottotitoli: scritti in grande abbassano la diffusione su TikTok/YouTube
_BAD = re.compile(r"(fuck|shit|bitch|puss|dick|cunt|nigg|fag|retard|whore|slut|cazz|merd|stronz|puttan|troi|"
                  r"vaffanc|coglion|frocio|negro)", re.I)


def _censor(t: str) -> str:
    return re.sub(r"[A-Za-zÀ-ù]+", lambda m: m.group(0)[0] + "*" * (len(m.group(0)) - 1)
                  if _BAD.search(m.group(0)) else m.group(0), t)


HOOK_SEC = 3.5
CAM_H = 680  # altezza della webcam nel layout diviso


def _font() -> str:
    r = cfg()["render"]
    return r["font"] if os.name == "nt" else r.get("font_linux", "Montserrat Black")


def _wrap(text: str, width: int) -> str:
    """A capo bilanciato (max 2-3 righe) per hook e contesto."""
    lines, cur = [], ""
    for w in _esc(text).split():
        if cur and len(cur) + 1 + len(w) > width:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    return "\\N".join(lines + [cur])


def _groups(words: list[dict]) -> list[list[dict]]:
    """Sottotitoli a blocchi brevi: max 3 parole / 16 caratteri, si spezza su pause e punteggiatura."""
    out: list[list[dict]] = []
    for w in words:
        g = out[-1] if out else None
        if (g is None or len(g) >= 3 or w["start"] - g[-1]["end"] > 0.45 or g[-1]["word"][-1:] in ".!?,;:"
                or sum(len(x["word"]) + 1 for x in g) + len(w["word"]) > 16):
            out.append([w])
        else:
            g.append(w)
    return out


def build_ass(words: list[dict], dur: float, hook: str, credit: str, W: int, H: int,
              layout: str = "gioco", context: str = "", emphasis: list[str] | None = None) -> str:
    font = _font()
    split = layout == "facecam"
    sub_y = CAM_H if split else int(H * 0.70)
    top = CAM_H + 110 if split else 190  # con la webcam in alto i testi stanno sotto, mai sul volto
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,{font},88,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,8,4,5,60,60,0,1
Style: Hook,{font},66,&H00000000,&H00FFFFFF,&H00FFFFFF,&H00FFFFFF,-1,0,0,0,100,100,0,0,3,16,0,8,70,70,190,1
Style: Ctx,Arial,42,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,3,12,0,8,90,90,0,1
Style: Credit,Arial,34,&H20FFFFFF,&H00FFFFFF,&H50000000,&H50000000,-1,0,0,0,100,100,0,0,3,8,0,2,40,40,400,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    hook_lines = 0
    if hook:
        t = _wrap(hook.upper(), 20)
        hook_lines = t.count("\\N") + 1
        ev.append(f"Dialogue: 3,{_ts(0)},{_ts(min(dur, HOOK_SEC))},Hook,,0,0,{top},,{{\\fad(0,150)}}{t}")
    if context:  # una riga di contesto NOSTRA: chi è, cosa sta succedendo
        y = top + hook_lines * 92 + 34
        ev.append(f"Dialogue: 2,{_ts(0)},{_ts(min(dur, HOOK_SEC + 1.5))},Ctx,,0,0,{y},,{{\\fad(150,150)}}{_wrap(context, 38)}")
    if credit:
        ev.append(f"Dialogue: 1,{_ts(0)},{_ts(dur)},Credit,,0,0,0,,{_esc(credit)}")
    strong = {re.sub(r"\W", "", x) for e in emphasis or [] for x in e.lower().split()}
    gs = _groups(words)
    for n, g in enumerate(gs):
        nxt = gs[n + 1][0]["start"] if n + 1 < len(gs) else dur
        for j, w in enumerate(g):
            st = max(0.0, w["start"])
            en = g[j + 1]["start"] if j + 1 < len(g) else min(w["end"] + 0.35, nxt)
            if en <= st or st >= dur:
                continue
            parts = []
            for k, ww in enumerate(g):
                t = _censor(_esc(ww["word"])).upper()
                hot = re.sub(r"\W", "", ww["word"].lower()) in strong
                col = "&H003CFF&" if hot and k <= j else "&H00E5FF&" if k == j else "&HFFFFFF&"
                parts.append(f"{{\\c{col}}}{t}")
            # il blocco "salta" in scena, poi cambia solo il colore della parola
            pop = "\\fscx78\\fscy78\\t(0,80,\\fscx108\\fscy108)\\t(80,150,\\fscx100\\fscy100)" if j == 0 else ""
            ev.append(f"Dialogue: 0,{_ts(st)},{_ts(min(en, dur))},Sub,,0,0,0,,"
                      f"{{\\an5\\pos({W // 2},{sub_y}){pop}}}{' '.join(parts)}")
    return head + "\n".join(ev) + "\n"


def _video_graph(sw: int, sh: int, W: int, H: int, ed: dict, zooms: list[tuple[float, float]]) -> str:
    """Grafo video da [v0] a [comp]: composizione verticale + punch-in sui picchi."""
    fx = ed["focus_x"]
    on = "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in zooms)

    def punch(tag: str, w: int, h: int, z: float = 1.14) -> str:
        if not on:
            return f"[{tag}]null[{tag}p]"
        return (f"[{tag}]split=2[{tag}a][{tag}b];[{tag}b]crop=iw/{z}:ih/{z},scale={w}:{h}:flags=fast_bilinear[{tag}z];"
                f"[{tag}a][{tag}z]overlay=enable='{on}'[{tag}p]")

    if sw <= sh or ed["layout"] == "persona":  # già verticale, oppure persona/IRL: tutto schermo
        return (f"[v0]{edit.cover(0, 0, sw, sh, W / H, fx)},scale={W}:{H}:flags=lanczos,setsar=1[full];"
                + punch("full", W, H) + ";[fullp]null[comp]")
    if ed["layout"] == "facecam":
        bx, by, bw, bh = ed["facecam"]
        gh = H - CAM_H
        return (f"[v0]split=2[c0][g0];"
                f"[c0]{edit.cover(bx * sw, by * sh, bw * sw, bh * sh, W / CAM_H, 0.5, 0.4)},"
                f"scale={W}:{CAM_H}:flags=lanczos,setsar=1[cam];"
                f"[g0]{edit.cover(0, 0, sw, sh, W / gh, fx)},scale={W}:{gh}:flags=lanczos,setsar=1[game];"
                + punch("cam", W, CAM_H, 1.18) + ";" + punch("game", W, gh, 1.08)
                + ";[camp][gamep]vstack=inputs=2[comp]")
    fh = 1200  # gioco/schermo: riquadro grande al centro, sfondo sfocato
    return (f"[v0]split=2[b0][f0];"
            f"[b0]scale=-2:{H // 8},boxblur=6:2,scale={W}:{H}:force_original_aspect_ratio=increase,"
            f"crop={W}:{H},eq=brightness=-0.12,setsar=1[bg];"
            f"[f0]{edit.cover(0, 0, sw, sh, W / fh, fx)},scale={W}:{fh}:flags=lanczos,setsar=1[fg];"
            + punch("fg", W, fh) + ";[bg][fgp]overlay=0:(H-h)/2[comp]")


def render(clip_id: int, url: str, abs_start: float, dur: float, words_rel: list[dict],
           hook: str, credit: str, ed: dict | None = None) -> str:
    """words_rel: parole con tempi relativi all'inizio della clip. ed: scelte di montaggio del giudizio."""
    r = cfg()["render"]
    W, H = r["width"], r["height"]
    ed = {"layout": "gioco", "facecam": None, "focus_x": 0.5, "context": "", "emphasis": [], **(ed or {})}
    out_dir = CLIPS_DIR / f"clip_{clip_id}"
    out_dir.mkdir(parents=True, exist_ok=True)
    src = None
    if os.path.exists(url):  # file già sul disco: si legge direttamente il tratto, senza una ricodifica in più
        s = ["-ss", f"{abs_start:.2f}", "-t", f"{dur + 0.5:.2f}", "-i", str(Path(url).resolve())]
    else:
        src = download_section(url, abs_start, dur + 0.5, out_dir, r["max_source_height"])
        s = ["-i", str(src.resolve())]
    sw, sh = edit.probe_size(s)
    if ed["layout"] == "facecam":
        ed["facecam"] = edit.snap_box(s, ed["facecam"], dur) if ed["facecam"] else None
        if not ed["facecam"]:
            ed["layout"] = "gioco"

    db = edit.loudness(s)
    # le pause morte si tagliano solo dove conta il parlato: nel gioco il silenzio può essere azione
    talk = ed["layout"] in ("facecam", "persona") and r.get("cut_silences", True)
    keep = edit.keep_ranges(words_rel, db, dur) if talk else [(0.0, dur)]
    new_dur = sum(b - a for a, b in keep)
    words = [{**w, "start": edit.remap(max(0, w["start"]), keep), "end": edit.remap(w["end"], keep)}
             for w in words_rel]
    pk = [edit.remap(t, keep) for t in edit.peaks(db, dur)] if r.get("punch_in", True) else []
    zooms = [(max(0, t - 0.1), min(new_dur, t + 1.3)) for t in pk]

    (out_dir / "subs.ass").write_text(
        build_ass(words, new_dur, hook, credit, W, H, ed["layout"], ed.get("context") or "", ed.get("emphasis")),
        encoding="utf-8")

    sel = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in keep)
    cut = len(keep) > 1
    v0 = f"[0:v]fps={r['fps']}" + (f",select='{sel}',setpts=N/{r['fps']}/TB" if cut else "") + "[v0];"
    fc = v0 + _video_graph(sw, sh, W, H, ed, zooms) + ";[comp]ass=subs.ass,format=yuv420p[v]"
    maps = ["-map", "[v]"]
    if len(db):  # volume uniforme a -14 LUFS, lo standard delle piattaforme
        fc += (";[0:a:0]" + (f"aselect='{sel}',asetpts=N/SR/TB," if cut else "")
               + "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100[a]")
        maps += ["-map", "[a]"]
    out = out_dir / "clip.mp4"
    run_ffmpeg([*s, "-filter_complex_threads", str(r["threads"]), "-filter_complex", fc, *maps,
                "-t", f"{new_dur:.2f}", "-c:v", "libx264", "-preset", r["preset"], "-crf", str(r["crf"]),
                "-threads", str(r["threads"]), "-c:a", "aac", "-b:a", "160k", "-ac", "2",
                "-movflags", "+faststart", "clip.mp4"],
               cwd=out_dir, timeout=1800)
    if src:
        src.unlink(missing_ok=True)
    log.info("Clip renderizzata: %s | layout %s | %d punch-in | %.1fs di pause tolte",
             out, ed["layout"], len(zooms), dur - new_dur)
    return str(out)


def download_section(url: str, start: float, dur: float, out_dir: Path, max_h: int) -> Path:
    """Scarica con yt-dlp SOLO il pezzo che serve (video + audio originale), non tutto il VOD."""
    from yt_dlp.utils import download_range_func

    from .media import ORIG, ydl

    if os.path.exists(url):  # file locale (es. clip Twitch già scaricata): taglio preciso con ffmpeg
        out = out_dir / "src.mp4"
        run_ffmpeg(["-i", url, "-ss", f"{start:.2f}", "-t", f"{dur:.2f}", "-vf", f"scale=-2:'min({max_h},ih)'",
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-c:a", "aac", "-b:a", "160k",
                    str(out)], timeout=600)
        return out

    fmt = (f"bestvideo[height<={max_h}][fps<=60][vcodec^=avc1]+bestaudio{ORIG}/"
           f"bestvideo[height<={max_h}][fps<=60][vcodec^=avc1]+bestaudio/"
           f"bestvideo[height<={max_h}]+bestaudio/best[height<={max_h}]/best")
    with ydl(format=fmt, download_ranges=download_range_func(None, [(start, start + dur)]),
             outtmpl=str(out_dir / "src.%(ext)s"), merge_output_format="mp4") as y:
        y.extract_info(url, download=True)
    files = sorted(out_dir.glob("src.*"), key=lambda p: p.stat().st_size, reverse=True)
    if not files:
        raise RuntimeError("Download del pezzo di video fallito")
    return files[0]
