"""Upload YouTube Shorts tramite YouTube Studio."""
from __future__ import annotations

import re
from datetime import datetime

from playwright.sync_api import Page

MESI = ["gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic"]

from .browser import NeedsHuman, Unconfirmed, check_challenge, human_type, pause


def upload(page: Page, video: str, title: str, description: str, dry: bool = False,
           when: datetime | None = None) -> str | None:
    page.goto("https://www.youtube.com/upload", wait_until="domcontentloaded")
    pause(3, 5)
    if "accounts.google.com" in page.url:
        raise NeedsHuman("Login YouTube scaduto: esegui clipper.bat login")
    check_challenge(page)
    page.locator("input[type=file]").first.set_input_files(video, timeout=300_000)

    title_box = page.locator("#title-textarea #textbox").first
    title_box.wait_for(timeout=90_000)
    pause(2, 4)
    title_box.click()
    page.keyboard.press("Control+A")
    page.keyboard.press("Backspace")
    t = title[:90]
    if "#shorts" not in t.lower():
        t = (t + " #Shorts")[:100]
    human_type(page, t)
    pause()

    desc = page.locator("#description-textarea #textbox").first
    desc.click()
    human_type(page, description[:4500])
    pause()
    # l'ultimo hashtag apre un menu di suggerimenti che copre il resto: si chiude cliccando
    # sul titolo (NON con Esc, che chiuderebbe tutta la finestra di caricamento)
    page.keyboard.type(" ")
    pause(0.5, 0.8)
    page.get_by_text(re.compile(r"^(Dettagli|Details)$")).first.click(position={"x": 5, "y": 5})
    pause(0.8, 1.2)

    page.locator("tp-yt-paper-radio-button[name='VIDEO_MADE_FOR_KIDS_NOT_MFK']").first.click()
    pause()
    for _ in range(3):
        page.locator("#next-button").first.click()
        pause(1.5, 3)

    if when and not dry:
        _schedule(page, when)
    else:
        vis = "PRIVATE" if dry else "PUBLIC"
        page.locator(f"tp-yt-paper-radio-button[name='{vis}']").first.click()
    pause()

    link = None
    try:
        link = page.locator("a.style-scope.ytcp-video-info").first.get_attribute("href", timeout=20_000)
    except Exception:
        pass

    done = page.locator("#done-button").first
    # aspetta che il caricamento finisca (il bottone si abilita)
    for _ in range(180):
        if done.get_attribute("aria-disabled") != "true":
            break
        page.wait_for_timeout(2000)
    check_challenge(page)
    done.click()
    if when and not dry:
        ok = page.get_by_text(re.compile(r"Video programmato|Video scheduled", re.I)).first
        try:
            ok.wait_for(timeout=60_000)
        except Exception as ex:
            raise Unconfirmed("YouTube non ha mostrato la conferma: controlla in Studio, non ricarico") from ex
    else:
        page.wait_for_timeout(6000)
    return link


def _schedule(page: Page, when: datetime):
    """Visibilità > Programmazione: data (es. '19 nov 2026') e ora (HH:MM, ora locale)."""
    page.locator("#second-container-expand-button").first.click()
    pause(1, 2)
    sch = page.locator("ytcp-visibility-scheduler").first
    sch.locator("#datepicker-trigger").first.click()
    pause(0.8, 1.5)
    di = page.locator("ytcp-date-picker input").first
    di.fill(f"{when.day} {MESI[when.month - 1]} {when.year}")
    di.press("Enter")
    pause(0.8, 1.5)
    ti = sch.locator("#time-of-day-container input").first
    ti.click()
    ti.fill(when.strftime("%H:%M"))
    ti.press("Enter")
    pause(0.8, 1.5)
    # NON premere Esc: chiuderebbe tutta la finestra di caricamento
    page.locator("ytcp-uploads-review").first.click(position={"x": 5, "y": 5})
    got = sch.locator("#time-of-day-container input").first.input_value()
    if got != when.strftime("%H:%M"):
        raise RuntimeError(f"Ora di programmazione non impostata (letta {got})")
