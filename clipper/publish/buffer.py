"""Pubblicazione con l'API ufficiale di Buffer: funziona anche dal cloud, senza browser né password.

Piano gratuito: 3 canali (YouTube, TikTok, Instagram business/creator) e 10 post in coda per canale.
Serve BUFFER_API_KEY (https://publish.buffer.com/settings/api) con permessi per post e assets:write.
"""
from __future__ import annotations

import base64
import os
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

import httpx

from ..config import NETWORK_SECRET, cfg, log
from .errors import NeedsHuman, Unconfirmed

API = "https://api.buffer.com"
UPLOADS = "https://uploads.buffer.com/uploads"


def _headers() -> dict:
    key = os.environ.get("BUFFER_API_KEY")
    if not key:
        raise NeedsHuman("Manca BUFFER_API_KEY")
    if key == NETWORK_SECRET:
        return {}
    return {"Authorization": f"Bearer {key}"}


def _gql(query: str, variables: dict | None = None) -> dict:
    r = httpx.post(API, json={"query": query, "variables": variables or {}}, headers=_headers(), timeout=60)
    if r.status_code in (401, 403):
        raise NeedsHuman("Buffer rifiuta la chiave: ricreala con i permessi per post e assets:write")
    r.raise_for_status()
    d = r.json()
    if d.get("errors"):
        raise RuntimeError("Buffer: " + "; ".join(str(e.get("message")) for e in d["errors"])[:400])
    return d["data"]


@lru_cache(maxsize=1)
def _org() -> str:
    orgs = _gql("query { account { organizations { id name } } }")["account"]["organizations"]
    if not orgs:
        raise NeedsHuman("Nessuna organizzazione nell'account Buffer")
    return orgs[0]["id"]


@lru_cache(maxsize=1)
def channels() -> dict[str, str]:
    """servizio (youtube, tiktok, instagram) -> id canale Buffer."""
    rows = _gql("query($o: OrganizationId!) { channels(input: {organizationId: $o}) { id name service } }",
                {"o": _org()})["channels"]
    return {c["service"].lower(): c["id"] for c in rows}


def _upload(path: str) -> str:
    data = Path(path).read_bytes()
    if len(data) > 100 * 1024 * 1024:
        raise RuntimeError("Video oltre 100 MB: troppo grande per un solo invio a Buffer")
    b64 = lambda s: base64.b64encode(s.encode()).decode()
    r = httpx.post(UPLOADS, content=data, timeout=600, headers={
        **_headers(), "Tus-Resumable": "1.0.0", "Content-Type": "application/offset+octet-stream",
        "Upload-Metadata": f"filename {b64(Path(path).parent.name + '.mp4')},organizationId {b64(_org())}",
        "Upload-Length": str(len(data))})
    if r.status_code == 403:
        raise NeedsHuman("La chiave Buffer non ha il permesso assets:write")
    r.raise_for_status()
    return r.json()["id"]


def _metadata(platform: str, title: str) -> dict | None:
    if platform == "youtube":
        return {"youtube": {"title": title[:100], "type": "short", "privacy": "public", "madeForKids": False,
                            "categoryId": str(cfg()["publish"].get("youtube_category", "24"))}}
    if platform == "instagram":
        return {"instagram": {"type": "reel", "shouldShareToFeed": True}}
    return None


CREATE = """mutation($input: CreatePostInput!) { createPost(input: $input) {
  ... on PostActionSuccess { post { id dueAt } }
  ... on MutationError { message } } }"""


def uploader(platform: str):
    def upload(_page, video: str, title: str, description: str, dry: bool = False,
               when: datetime | None = None) -> str | None:
        ch = channels().get(platform)
        if not ch:
            raise NeedsHuman(f"Canale {platform} non collegato su Buffer")
        if dry:
            log.info("Buffer: %s pronto (prova, niente invio)", platform)
            return None
        when = when or datetime.now() + timedelta(minutes=10)
        inp = {"text": description[:2100], "channelId": ch, "schedulingType": "automatic",
               "mode": "customScheduled",
               "dueAt": when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
               "assets": [{"video": {"id": _upload(video)}}]}
        meta = _metadata(platform, title)
        if meta:
            inp["metadata"] = meta
        try:
            res = _gql(CREATE, {"input": inp})["createPost"]
        except (httpx.TimeoutException, httpx.RemoteProtocolError) as ex:
            raise Unconfirmed(f"Buffer: risposta persa ({ex}), controlla la coda") from ex
        if not res.get("post"):
            raise RuntimeError(f"Buffer: {res.get('message')}")
        return f"buffer:{res['post']['id']}"
    return upload
