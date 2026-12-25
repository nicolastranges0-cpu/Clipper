"""Upload Instagram Reels dal sito web."""
from __future__ import annotations

import re

from playwright.sync_api import Page

from .browser import NeedsHuman, Unconfirmed, check_challenge, human_type, pause

NEXT = re.compile(r"^(Avanti|Next)$")
SHARE = re.compile(r"^(Condividi|Share)$")


def _click_text(page: Page, rx, timeout=30_000):
    page.get_by_role("button", name=rx).or_(page.get_by_text(rx)).first.click(timeout=timeout)


def upload(page: Page, video: str, title: str, description: str, dry: bool = False) -> str | None:
    page.goto("https://www.instagram.com/", wait_until="domcontentloaded")
    pause(4, 6)
    if "/accounts/login" in page.url:
        raise NeedsHuman("Login Instagram scaduto: esegui clipper.bat login")
    check_challenge(page)

    page.locator("svg[aria-label='Nuovo post'], svg[aria-label='New post'], svg[aria-label='Post'], svg[aria-label='Crea'], svg[aria-label='Create']").first.click()
    pause(1.5, 2.5)
    # nelle versioni recenti compare un sottomenu Post / Diretta
    sub = page.get_by_text(re.compile(r"^Post$"))
    for k in range(sub.count()):
        if sub.nth(k).is_visible():
            sub.nth(k).click()
            pause()
            break
    page.locator("div[role='dialog'] input[type=file], input[type=file]").first.set_input_files(video, timeout=300_000)
    pause(4, 6)
    ok = page.get_by_role("button", name=re.compile(r"^OK$"))
    if ok.count():
        ok.first.click()  # "I video ora sono condivisi come reel"
        pause()

    # formato originale (9:16)
    try:
        page.locator("svg[aria-label*='ritaglio'], svg[aria-label*='crop'], svg[aria-label*='Crop']").first.click(timeout=5000)
        pause()
        page.get_by_text(re.compile(r"^(Originale|Original)$")).first.click(timeout=5000)
        pause()
    except Exception:
        pass

    _click_text(page, NEXT)
    pause(2, 3)
    _click_text(page, NEXT)
    pause(2, 3)

    cap = page.locator("div[role='dialog'] div[contenteditable='true']").first
    cap.click()
    human_type(page, description[:2100])
    pause(1, 2)
    check_challenge(page)
    if dry:
        page.wait_for_timeout(15_000)
        return None
    _click_text(page, SHARE)
    # attende conferma
    page.get_by_text(re.compile(r"(reel è stato condiviso|reel has been shared|post è stato condiviso|post has been shared)", re.I)) \
        .first.wait_for(timeout=300_000)
    pause(2, 3)
    return "https://www.instagram.com/"


# ---------------------------------------------------------------------------
# Programmazione nativa tramite Meta Business Suite (instagram.com non la permette)
# ---------------------------------------------------------------------------
MBS_HOME = "https://business.facebook.com/latest/home"
MONTHS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _mbs_dismiss(page: Page):
    """Popup informativi di Business Suite (tour, novità): si chiudono senza cambiare nulla."""
    for _ in range(3):
        hit = False
        for name in ("Dismiss", "Done", "Not now", "Chiudi", "Ignora", "Fine"):
            b = page.get_by_role("button", name=name, exact=True)
            for i in range(b.count()):
                if b.nth(i).is_visible():
                    b.nth(i).click()
                    pause(0.6, 1)
                    hit = True
                    break
        if not hit:
            return


def upload_scheduled(page: Page, video: str, title: str, description: str, dry: bool = False,
                     when=None) -> str | None:
    """Create reel -> video -> didascalia -> Next x2 -> Schedule (data + ora a 12 ore) -> Schedule."""
    if when is None or dry:
        return upload(page, video, title, description, dry=dry)
    page.goto(MBS_HOME, wait_until="domcontentloaded")
    pause(5, 7)
    if "loginpage" in page.url or "/login" in page.url:
        raise NeedsHuman("Accesso a Meta Business Suite scaduto: apri 'Stream Chaos - Social' e accedi con Instagram")
    check_challenge(page)
    _mbs_dismiss(page)
    page.get_by_text(re.compile(r"^(Create reel|Crea reel)$")).first.click()
    pause(5, 7)
    with page.expect_file_chooser(timeout=30_000) as fc:
        page.get_by_role("button", name=re.compile(r"^(Add video|Aggiungi video)$", re.I)).first.click()
    fc.value.set_files(video, timeout=300_000)
    page.get_by_text(re.compile(r"\d+ x \d+")).first.wait_for(timeout=180_000)
    pause(3, 5)
    page.locator("div[contenteditable='true']").first.click()
    pause(0.5, 1)
    human_type(page, description[:2100])
    pause(1, 2)
    for _ in range(2):
        nx = page.get_by_role("button", name=re.compile(r"^(Next|Avanti)$"))
        [nx.nth(i) for i in range(nx.count()) if nx.nth(i).is_visible()][-1].click()
        pause(3, 5)
    check_challenge(page)
    _mbs_dismiss(page)
    page.get_by_text(re.compile(r"^(Schedule|Programma)$")).first.click()
    pause(1.5, 2.5)

    date_in = page.locator("input[placeholder='mm/dd/yyyy'], input[placeholder='mm/gg/aaaa'], input[placeholder='gg/mm/aaaa']").first
    want_date = f"{MONTHS_EN[when.month - 1]} {when.day}, {when.year}"
    if date_in.input_value() != want_date:
        date_in.click()
        page.keyboard.press("Control+A")
        page.keyboard.type(when.strftime("%m/%d/%Y"))
        page.keyboard.press("Enter")
        pause(1, 1.5)
        page.get_by_text(re.compile(r"^(Scheduling options|Opzioni di pianificazione)$")).first.click()
    h12 = when.hour % 12 or 12
    want_time = f"{h12:02d} : {when.minute:02d} {'PM' if when.hour >= 12 else 'AM'}"
    for attempt in range(3):  # i campi a volte perdono un tasto: si verifica e si riprova
        for sel, val in (("input[aria-label=hours], input[aria-label=ore]", f"{h12:02d}"),
                         ("input[aria-label=minutes], input[aria-label=minuti]", f"{when.minute:02d}"),
                         ("input[aria-label=meridiem]", "P" if when.hour >= 12 else "A")):
            page.locator(sel).first.click()
            pause(0.3, 0.5)
            for _ in range(2):  # svuota il campo: al nuovo tentativo le cifre non si accodano
                page.keyboard.press("Backspace")
            pause(0.2, 0.4)
            page.keyboard.type(val, delay=250)
            pause(0.3, 0.5)
        pause(0.8, 1.2)
        txt = page.locator("body").inner_text()
        i = max(txt.find("Time input"), txt.find("Inserimento orario"))
        got = re.sub(r"[\s​|]+", " ", txt[i:i + 40])
        if want_time in got.replace(":", " : ").replace("  ", " "):
            break
    else:
        raise RuntimeError(f"Ora Instagram non impostata (letto: {got})")
    if date_in.input_value() != want_date:
        raise RuntimeError(f"Data Instagram non impostata (letto: {date_in.input_value()})")
    btn = page.get_by_role("button", name=re.compile(r"^(Schedule|Programma)$"))
    btn.nth(btn.count() - 1).click()
    try:
        page.wait_for_url(re.compile(r"scheduled_posts|content"), timeout=180_000)
    except Exception as ex:
        raise Unconfirmed("Instagram: invio partito ma non confermato, controlla in Business Suite") from ex
    pause(2, 3)
    return "https://business.facebook.com/latest/content_calendar"
