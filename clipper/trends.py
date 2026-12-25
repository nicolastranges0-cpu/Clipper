"""Analisi del mercato: cosa sta andando virale ORA (ogni tema) e cosa funziona sul NOSTRO canale.

Una volta al giorno:
1. legge i contenuti più visti della settimana e le clip Twitch più viste nelle ultime ore;
2. legge le visualizzazioni dei nostri Shorts (canale pubblico Stream Chaos);
3. Haiku ne ricava un "playbook": argomenti vincenti, formule di titolo/hook, cosa evitare,
   nuove ricerche da fare. Il playbook entra nel giudizio delle clip, nella scelta dei momenti
   e nei testi, così il clipper si sposta da solo verso ciò che rende.
"""
from __future__ import annotations

import json
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from . import db
from .config import DATA, ROOT, Blocked, cfg, log
from .media import ydl

PLAYBOOK = DATA / "trends.json"
CLOUD_PLAYBOOK = ROOT / "state" / "trends.json"  # scritto dalla sessione cloud con la ricerca web


def _conf() -> dict:
    return cfg().get("trends") or {}


def market_shorts() -> list[dict]:
    """Contenuti più visti ora: pagine hashtag Shorts + ricerche della settimana (solo "flat")."""
    c = _conf()
    urls = [f"https://www.youtube.com/hashtag/{h}/shorts" for h in c.get("hashtags") or ["streamer"]]
    urls += ["https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(q) + "&sp=EgIIAw%253D%253D"
             for q in c.get("queries") or []]
    seen: dict[str, dict] = {}
    for url in urls:
        try:
            with ydl(extract_flat=True, playlistend=40) as y:
                info = y.extract_info(url, download=False)
        except Exception as ex:
            log.warning("Trend: %s fallita: %s", url[-40:], str(ex)[:100])
            continue
        for e in info.get("entries") or []:
            d, v = e.get("duration"), e.get("view_count") or 0
            if not e.get("id") or not v:
                continue
            seen[e["id"]] = {"title": e.get("title") or "", "channel": e.get("channel") or e.get("uploader") or "",
                             "views": v, "format": "short" if (d is None or d <= 90) else f"video {int(d // 60)} min"}
    out = sorted(seen.values(), key=lambda r: r["views"], reverse=True)
    log.info("Trend: %d contenuti di mercato letti", len(out))
    return out[: c.get("market_top", 50)]


def twitch_hot(n: int = 30) -> list[dict]:
    """Le clip Twitch più viste delle ultime 48 ore già trovate: dicono di cosa parla il pubblico adesso."""
    since = (datetime.now() - timedelta(hours=48)).isoformat(timespec="seconds")
    return [dict(r) for r in db.q("SELECT channel, title, views FROM videos WHERE source='twitch_clip' "
                                  "AND created_at > ? ORDER BY views DESC LIMIT ?", (since, n))]


def google_trends() -> list[str]:
    """Ricerche del giorno in Italia e USA (feed RSS pubblico)."""
    import re
    import urllib.request
    out = []
    for geo in ("IT", "US"):
        try:
            req = urllib.request.Request(f"https://trends.google.com/trending/rss?geo={geo}",
                                         headers={"User-Agent": "clip-trend-reader/1.0"})
            xml = urllib.request.urlopen(req, timeout=15).read().decode("utf-8", "replace")
            out += [f"{geo}: {t}" for t in re.findall(r"<item>\s*<title>([^<]+)", xml)[:10]]
        except Exception as ex:
            log.info("Google Trends %s non letto: %s", geo, str(ex)[:80])
    return out


def _views(video_id: str) -> int | None:
    try:
        with ydl(skip_download=True, ignore_no_formats_error=True) as y:
            return y.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False).get("view_count")
    except Exception:
        return None


def own_stats() -> list[dict]:
    """Visualizzazioni dei nostri Shorts già usciti, abbinate alle clip del DB tramite il titolo."""
    ch = _conf().get("own_channel_url")
    if not ch:
        return []
    try:
        with ydl(extract_flat=True, playlistend=60) as y:
            info = y.extract_info(ch, download=False)
    except Exception as ex:
        log.warning("Trend: canale nostro non letto: %s", str(ex)[:100])
        return []
    clips = [dict(r) for r in db.q("SELECT id, title, reason, video_id FROM clips WHERE status='published'")]
    out = []
    entries = list(info.get("entries") or [])
    # la pagina del canale non riporta più le visualizzazioni: si leggono dai singoli video più recenti
    missing = [e for e in entries if e.get("view_count") is None and e.get("id")][:15]
    with ThreadPoolExecutor(3) as pool:
        for e, n in zip(missing, pool.map(_views, [e["id"] for e in missing])):
            e["view_count"] = n
    for e in entries:
        t = (e.get("title") or "").replace("#Shorts", "").strip()
        v = e.get("view_count")
        if v is None:
            continue
        match = next((c for c in clips if c["title"] and c["title"][:35].lower() in t.lower()), None)
        kind = "compilation" if match and str(match["video_id"]).startswith("compilation") else "singola"
        out.append({"title": t, "views": v, "clip_id": match["id"] if match else None, "kind": kind})
        if match:
            db.x("UPDATE clips SET views=? WHERE id=?", (v, match["id"]))
    log.info("Trend: %d nostri Shorts con visualizzazioni", len(out))
    return out


def _ensure_cols():
    cols = [r[1] for r in db.q("PRAGMA table_info(clips)")]
    if "views" not in cols:
        db.x("ALTER TABLE clips ADD COLUMN views INTEGER")


def analyze(force: bool = False) -> dict:
    """Aggiorna il playbook (al massimo una volta ogni `refresh_hours`)."""
    from .judge import _extract_json, ask_claude

    c = _conf()
    if not c.get("enabled", True):
        return load()
    if not force and PLAYBOOK.exists():
        age = datetime.now() - datetime.fromtimestamp(PLAYBOOK.stat().st_mtime)
        if age < timedelta(hours=c.get("refresh_hours", 20)):
            return load()
    _ensure_cols()
    market = market_shorts()
    own = own_stats()
    if not market:
        log.warning("Trend: nessun dato di mercato, tengo il playbook precedente")
        return load()
    mk = "\n".join(f"- {m['views']:>9,} views | {m['channel'][:20]} | {m['title'][:90]}" for m in market)
    ow = "\n".join(f"- {o['views']:>7,} views | {o['kind']} | {o['title'][:80]}" for o in own) or "(ancora nessun dato)"
    tw = "\n".join(f"- {c['views'] or 0:>7,} views | {c['channel']} | {c['title']}" for c in twitch_hot()) or "(nessuna)"
    gt = "; ".join(google_trends()) or "(non disponibili)"
    prompt = f"""Sei uno stratega di contenuti short-form (TikTok, YouTube Shorts, Reels) per un canale di clip
("Stream Chaos": i momenti più virali delle live, di QUALSIASI gioco o tema, montati in verticale con sottotitoli).

## Contenuti più visti ora su YouTube (Shorts dagli hashtag, video lunghi della settimana)
{mk}

## Clip Twitch più viste nelle ultime 48 ore
{tw}

## Ricerche del giorno su Google
{gt}

## I NOSTRI Shorts e le loro visualizzazioni
{ow}

Analizza cosa rende di più: argomenti, tipi di momento, streamer/creator che tirano, formule di titolo e hook,
singole clip contro compilation. Confronta i nostri risultati con il mercato: cosa dobbiamo fare di più e cosa smettere.
Sii concreto e basati SOLO sui dati sopra. ATTENZIONE: noi possiamo solo TAGLIARE momenti reali da live e video di streamer (niente film, sport in TV, musica, animazioni, AI): traduci ogni tendenza in cosa cercare nelle live, e ignora quelle non replicabili. Copri più temi: non fissarti su un solo gioco.
Le nostre descrizioni hanno già gli hashtag: giudica solo titoli e contenuti.
Massimo 6 voci per lista, frasi brevi, MAI virgolette doppie dentro i testi (usa gli apici singoli).
Rispondi SOLO con JSON valido:
{{"winning_topics": ["argomento/tipo di momento che sta esplodendo", "..."],
  "hot_creators": ["streamer o creator i cui contenuti fanno numeri", "..."],
  "title_formulas": ["formula di titolo che funziona, con esempio", "..."],
  "hook_formulas": ["HOOK IN MAIUSCOLO CHE FUNZIONA", "..."],
  "avoid": ["cosa non rende", "..."],
  "format_advice": "singole vs compilation, durata ideale, 1-2 frasi",
  "search_queries": ["5-8 ricerche YouTube per trovare video a tema con questi argomenti", "..."],
  "twitch_logins": ["fino a 15 login Twitch esatti (minuscolo) di streamer che stanno esplodendo ora", "..."],
  "summary": "3 frasi: cosa sta funzionando ora e come cambiamo strategia"}}"""
    pb = None
    for _ in range(2):
        try:
            pb = _extract_json(ask_claude(prompt))
            break
        except Blocked:
            raise
        except Exception as ex:
            log.warning("Trend: analisi Haiku non valida (%s)", ex)
    if pb is None:
        return load()
    pb["updated"] = datetime.now().isoformat(timespec="minutes")
    pb["market_top"] = market[:10]
    pb["own"] = own[:20]
    PLAYBOOK.write_text(json.dumps(pb, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("Trend aggiornati: %s", pb.get("summary", "")[:200])
    return pb


def load() -> dict:
    found = [p for p in (PLAYBOOK, CLOUD_PLAYBOOK) if p.exists()]
    for p in sorted(found, key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
    return {}


def brief() -> str:
    """Testo breve del playbook da inserire nei prompt (vuoto se non c'è ancora)."""
    pb = load()
    if not pb:
        return "(nessun dato di tendenza ancora: usa solo i criteri sopra)"
    parts = [f"Aggiornato {pb.get('updated', '?')}. {pb.get('summary', '')}"]
    for k, lab in (("winning_topics", "Sta esplodendo"), ("hot_creators", "Creator che tirano"),
                   ("hook_formulas", "Hook che funzionano"), ("title_formulas", "Titoli che funzionano"),
                   ("avoid", "Non rende")):
        if pb.get(k):
            parts.append(f"{lab}: " + "; ".join(str(x) for x in pb[k][:6]))
    if pb.get("format_advice"):
        parts.append("Formato: " + str(pb["format_advice"]))
    return "\n".join(parts)


def extra_queries() -> list[str]:
    return [str(q) for q in (load().get("search_queries") or [])][:8]
