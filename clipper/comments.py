"""Agente dei commenti: legge quelli senza risposta su Buffer e invia le risposte scritte dalla sessione Claude.

  prepare  scarica i commenti nuovi in data/comments/in.json
  [la sessione Claude scrive data/comments/answers.json seguendo cloud/COMMENTI.md]
  send     controlla le risposte e le invia; state/comments.json ricorda solo gli id (niente nomi né testi)
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

import httpx

from .config import DATA, ROOT, cfg, log
from .publish import buffer
from .publish.errors import NeedsHuman

DIR = DATA / "comments"
SEEN = ROOT / "state" / "comments.json"

INBOX = """query($i: EngagementInboxByChannelIdsInput!) { engagementInboxByChannelIds(first: 100, input: $i) {
  edges { node { ... on Comment { id text serviceType postId publishedAt isOwnEngagement isHidden isDeleted
    author { username } } } } } }"""
REPLY = """mutation($i: ReplyToEngagementInput!) { replyToEngagement(input: $i) { __typename
  ... on LimitReachedError { message } ... on VoidMutationError { message } } }"""

# niente link, menzioni, hashtag o recapiti: è ciò che un commento ostile proverebbe a farci pubblicare
_FORBIDDEN = re.compile(r"https?:|www\.|\b[\w-]+\.(?:com|it|net|org|io|gg|ly|me|tv|co|xyz)\b|[@#]\w|\d{6,}", re.I)


def _opt() -> dict:
    return {"max_per_run": 15, "max_age_hours": 72, "max_chars": 180, **(cfg().get("comments") or {})}


def _seen() -> list[str]:
    return json.loads(SEEN.read_text(encoding="utf-8")) if SEEN.exists() else []


def _remember(cid: str):
    ids = [x for x in _seen() if x != cid] + [cid]
    SEEN.parent.mkdir(exist_ok=True)
    SEEN.write_text(json.dumps(ids[-3000:], indent=0), encoding="utf-8", newline="\n")


def _titles() -> dict[str, str]:
    """id del post su Buffer -> titolo della nostra clip."""
    f = ROOT / "state" / "state.json"
    st = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    clips = {c["id"]: c.get("title") for c in st.get("clips", [])}
    return {p["url"][7:]: clips.get(p["clip_id"]) or "" for p in st.get("posts", [])
            if str(p.get("url") or "").startswith("buffer:")}


def prepare():
    o, seen, titles = _opt(), set(_seen()), _titles()
    since = datetime.now(timezone.utc) - timedelta(hours=o["max_age_hours"])
    data = buffer._gql(INBOX, {"i": {
        "organizationId": buffer._org(), "engagementType": "comment",
        "filters": {"status": "unreplied", "publishedAt": {"start": since.strftime("%Y-%m-%dT%H:%M:%S.000Z")}}}})
    out, users = [], set()
    for e in data["engagementInboxByChannelIds"]["edges"]:
        c = e["node"]
        user = (c.get("serviceType"), (c.get("author") or {}).get("username"))
        if (not (c.get("text") or "").strip() or c["id"] in seen or user in users
                or c.get("isOwnEngagement") or c.get("isHidden") or c.get("isDeleted")):
            continue
        users.add(user)  # una sola risposta a persona per giro
        out.append({"id": c["id"], "social": c.get("serviceType"), "clip": titles.get(c.get("postId"), ""),
                    "commento": c["text"][:500]})
    out = out[: o["max_per_run"] * 2]
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / "answers.json").unlink(missing_ok=True)
    (DIR / "in.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    log.info("Commenti da valutare: %d in %s", len(out), DIR / "in.json")


def _problem(text: str, used: set[str], o: dict) -> str | None:
    if not text:
        return "vuota"
    if len(text) > o["max_chars"]:
        return "troppo lunga"
    if _FORBIDDEN.search(text):
        return "contiene link, menzioni, hashtag o numeri"
    if text.lower() in used:
        return "identica a un'altra"
    return None


def send(dry: bool = False) -> int:
    o = _opt()
    known = {c["id"] for c in json.loads((DIR / "in.json").read_text(encoding="utf-8"))}
    f = DIR / "answers.json"
    answers = json.loads(f.read_text(encoding="utf-8")) if f.exists() else []
    seen, used, sent = set(_seen()), set(), 0
    for a in answers:
        cid, text = a.get("id"), " ".join(str(a.get("risposta") or "").split())
        if cid not in known or cid in seen:
            log.warning("Risposta ignorata: commento sconosciuto o già trattato")
            continue
        if a.get("salta"):
            if not dry:
                _remember(cid)
            continue
        why = _problem(text, used, o)
        if why:
            log.warning("Risposta scartata: %s", why)
            continue
        if sent >= o["max_per_run"]:
            break
        used.add(text.lower())
        if dry:
            log.info("Prova, non inviata: %s", text)
            sent += 1
            continue
        _remember(cid)  # prima dell'invio: se la conferma si perde, non si risponde due volte
        seen.add(cid)
        try:
            r = buffer._gql(REPLY, {"i": {"engagementId": cid, "engagementType": "comment", "text": text}}
                            )["replyToEngagement"]
        except NeedsHuman:
            raise
        except (httpx.HTTPError, RuntimeError) as ex:
            log.warning("Risposta non confermata, non la ripeto: %s", str(ex)[:150])
            if "Too many" in str(ex):
                break
            continue
        if r["__typename"] == "LimitReachedError":
            log.warning("Limite giornaliero di Buffer raggiunto: %s", r.get("message"))
            break
        if r["__typename"] != "ReplyToEngagementSuccess":
            log.warning("Buffer ha rifiutato la risposta: %s", r.get("message"))
            continue
        sent += 1
    if not dry:
        f.unlink(missing_ok=True)  # rilanciare send non deve ripartire dalle stesse risposte
    log.info("Risposte %s: %d", "di prova" if dry else "inviate", sent)
    return sent
