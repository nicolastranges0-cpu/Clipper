"""Step 4 - trascrizione solo delle finestre candidate (Groq Whisper, gratis e veloce)."""
from __future__ import annotations

import os

from .config import NETWORK_SECRET, TMP_DIR, Blocked, cfg, log
from .media import run_ffmpeg, stream_inputs


class TranscribeUnavailable(Blocked):
    """Quota giornaliera Groq esaurita: ci si ferma, si riprende al prossimo giro."""


def clean_words(words: list[dict]) -> list[dict]:
    """Whisper a cavallo di due frasi accavalla i tempi o allunga una parola di secondi: li rimette in fila,
    altrimenti due sottotitoli finiscono uno sopra l'altro."""
    out, prev = [], 0.0
    for w in words:
        st, en = max(w["start"], prev), w["end"]
        if en - st > 1.5:  # parola gonfiata dal silenzio che la precede
            st = en - 0.8
        en = max(en, st + 0.08)
        out.append({**w, "start": round(st, 3), "end": round(en, 3)})
        prev = en
    return out


def extract_audio(url: str, start: float, end: float, out_name: str) -> str:
    out = TMP_DIR / out_name
    # file locale (audio già scaricato per l'analisi) = taglio istantaneo; altrimenti stream remoto
    inp = ["-i", url] if os.path.exists(url) else stream_inputs(url, "audio")[0]
    # -ss prima di -i = seek veloce senza scaricare tutto
    inp = inp[:-2] + ["-ss", f"{start:.2f}"] + inp[-2:]
    run_ffmpeg([*inp, "-t", f"{end - start:.2f}", "-vn", "-ac", "1", "-ar", "16000",
                "-c:a", "libmp3lame", "-b:a", "48k", str(out)], timeout=900)
    return str(out)


def _create(client, kwargs):
    from groq import RateLimitError

    t = cfg()["transcribe"]
    last = None
    for m in dict.fromkeys([t["groq_model"], t.get("groq_fallback_model") or t["groq_model"]]):
        try:
            return client.audio.transcriptions.create(**{**kwargs, "model": m})
        except RateLimitError as ex:
            last = ex
            log.warning("Groq: limite raggiunto per %s", m)
    raise TranscribeUnavailable(f"Quota Groq esaurita: {str(last)[:200]}")


def transcribe(path: str, lang: str | None = None) -> dict:
    """Ritorna {'language', 'text', 'words': [{word,start,end}], 'segments': [...]}"""
    key = os.environ.get("GROQ_API_KEY")
    if key:
        from groq import Groq, Omit

        hide = {"default_headers": {"Authorization": Omit()}} if key == NETWORK_SECRET else {}
        client = Groq(api_key=key, max_retries=1, **hide)
        with open(path, "rb") as f:
            kwargs = dict(file=(os.path.basename(path), f.read()),
                          model=cfg()["transcribe"]["groq_model"],
                          response_format="verbose_json",
                          timestamp_granularities=["word", "segment"])
            if lang:
                kwargs["language"] = lang
            r = _create(client, kwargs)
        d = r.model_dump() if hasattr(r, "model_dump") else dict(r)
        words = [{"word": w["word"].strip(), "start": float(w["start"]), "end": float(w["end"])}
                 for w in (d.get("words") or [])]
        segs = [{"start": float(s["start"]), "end": float(s["end"]), "text": s["text"].strip()}
                for s in (d.get("segments") or [])]
        return {"language": d.get("language"), "text": d.get("text", ""), "words": clean_words(words), "segments": segs}

    # Fallback locale (lento su PC scarsi): pip install faster-whisper
    try:
        from faster_whisper import WhisperModel
    except ImportError as ex:
        raise RuntimeError("Imposta GROQ_API_KEY nel file .env (gratis su console.groq.com)") from ex
    log.info("Trascrizione locale con faster-whisper tiny (lento)")
    model = WhisperModel("tiny", device="cpu", compute_type="int8", cpu_threads=2)
    segments, info = model.transcribe(path, language=lang, word_timestamps=True)
    words, segs = [], []
    for s in segments:
        segs.append({"start": s.start, "end": s.end, "text": s.text.strip()})
        for w in s.words or []:
            words.append({"word": w.word.strip(), "start": w.start, "end": w.end})
    return {"language": info.language, "text": " ".join(s["text"] for s in segs),
            "words": clean_words(words), "segments": segs}
