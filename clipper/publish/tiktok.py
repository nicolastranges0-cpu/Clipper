"""Upload TikTok tramite TikTok Studio (web)."""
from __future__ import annotations

import re
from datetime import datetime

from playwright.sync_api import Page

from .browser import NeedsHuman, Unconfirmed, check_challenge, human_type, pause


def _dismiss_popups(page: Page):
    """Tour guidati e proposte di impostazioni: si chiudono senza cambiare nulla dell'account."""
    for _ in range(3):
        tour = page.locator("[class*=joyride] button").filter(has_text=re.compile(r"^(Ok|OK|Capito|Got it)$"))
        if tour.count() and tour.first.is_visible():
            tour.first.click()
            pause(0.5, 1)
        modal = page.locator(".TUXModal")
        if modal.count() and modal.first.is_visible():
            txt = modal.first.inner_text()
            if "programmat" in txt.lower() or "schedul" in txt.lower():
                modal.first.get_by_role("button", name=re.compile(r"^(Consenti|Allow)$")).first.click()
            else:  # es. "Attivare i controlli automatici?" -> non cambiamo impostazioni
                modal.first.get_by_role("button", name=re.compile(r"^(Annulla|Cancel|Non ora|Not now)$")).first.click()
            pause(0.5, 1)


def _schedule(page: Page, when: datetime):
    radio = page.locator("input[type=radio][value=schedule]").first
    if radio.get_attribute("aria-checked") != "true":
        radio.check(force=True)
    pause(1.5, 2.5)
    _dismiss_popups(page)  # consenso "salvataggio per la pubblicazione programmata"
    if radio.get_attribute("aria-checked") != "true":
        radio.check(force=True)
        pause(1, 2)
    vals = page.locator(".Picker__value")
    if when.date() != datetime.now().date():
        vals.nth(0).click()
        pause(0.8, 1.2)
        # calendario: clic sul numero del giorno (TikTok permette fino a 10 giorni avanti)
        day = page.locator("[class*=calendar] span, [class*=Calendar] span, [class*=day]").filter(
            has_text=re.compile(rf"^{when.day}$"))
        day.last.click()
        pause(0.8, 1.2)
    vals.nth(1).click()
    pause(0.8, 1.2)
    cols = page.locator(".TimePicker__panel").first.locator(".TimePicker__column")
    cols.nth(0).locator(".TimePicker__item", has_text=when.strftime("%H")).first.click()
    pause(0.4, 0.8)
    cols.nth(1).locator(".TimePicker__item", has_text=f"{when.minute // 5 * 5:02d}").first.click()
    pause(0.4, 0.8)
    page.get_by_text(re.compile(r"^(Quando pubblicare|When to post)$")).first.click()
    got = vals.all_inner_texts()
    if got[-1] != when.strftime("%H:%M"):
        raise RuntimeError(f"Programmazione TikTok non impostata (letto {got})")


def upload(page: Page, video: str, title: str, description: str, dry: bool = False,
           when: datetime | None = None) -> str | None:
    page.goto("https://www.tiktok.com/tiktokstudio/upload", wait_until="domcontentloaded")
    pause(4, 6)
    if "/login" in page.url:
        raise NeedsHuman("Login TikTok scaduto: esegui clipper.bat login")
    check_challenge(page)
    page.locator("input[type=file]").first.set_input_files(video, timeout=300_000)

    editor = page.locator("div[contenteditable='true']").first
    editor.wait_for(timeout=90_000)
    pause(3, 5)
    _dismiss_popups(page)
    editor.click()
    page.keyboard.press("Control+A")
    page.keyboard.press("Backspace")
    pause(0.5, 1)
    # gli hashtag aprono un menu di suggerimenti: Escape dopo ognuno
    for word in description[:2000].split(" "):
        human_type(page, word)
        if word.startswith("#"):
            pause(0.8, 1.4)
            page.keyboard.press("Escape")
        page.keyboard.type(" ")
    pause(2, 3)
    _dismiss_popups(page)
    if when and not dry:
        _schedule(page, when)

    post = page.locator("button[data-e2e='post_video_button']").first
    for _ in range(150):  # attende fine upload/controlli
        if post.is_enabled() and post.get_attribute("data-disabled") != "true":
            break
        page.wait_for_timeout(2000)
    check_challenge(page)
    if dry:
        page.wait_for_timeout(15_000)  # in prova lasciamo tutto pronto senza pubblicare
        return None
    post.click()
    try:
        pause(3, 5)
        _dismiss_popups(page)
        # eventuale popup "Pubblica ora"
        for txt in ("Pubblica ora", "Post now"):
            b = page.get_by_role("button", name=txt)
            if b.count():
                b.first.click()
        page.wait_for_timeout(8000)
    except Exception as ex:
        raise Unconfirmed(f"TikTok: invio partito ma non confermato ({str(ex)[:80]})") from ex
    check_challenge(page)
    return "https://www.tiktok.com/tiktokstudio/content"
