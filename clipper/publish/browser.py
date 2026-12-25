"""Browser persistente (Edge/Chrome) con i tuoi login: niente API dei social, niente password nel codice."""
from __future__ import annotations

import random
import re
import time

from playwright.sync_api import BrowserContext, Page, sync_playwright

from ..config import BROWSER_PROFILE, cfg, log
from .errors import NeedsHuman, Unconfirmed  # noqa: F401


def open_context(pw) -> BrowserContext:
    # profilo dedicato per browser (Chrome non permette l'automazione sul tuo profilo personale)
    channel = cfg()["publish"].get("browser_channel") or "chromium"
    profile = BROWSER_PROFILE / channel
    profile.mkdir(parents=True, exist_ok=True)
    return pw.chromium.launch_persistent_context(
        str(profile),
        channel=None if channel == "chromium" else channel,
        headless=False,
        viewport={"width": 1366, "height": 860},
        locale="it-IT",
        args=["--disable-blink-features=AutomationControlled"],
    )


def pause(a: float = 0.8, b: float = 2.2):
    time.sleep(random.uniform(a, b))


def human_type(page: Page, text: str):
    for ch in text:
        if ch == "\n":
            page.keyboard.press("Shift+Enter")
        else:
            page.keyboard.type(ch)
        time.sleep(random.uniform(0.02, 0.09))


CHALLENGE = re.compile(r"captcha|verify you are human|verifica di essere|unusual activity|attività insolita|"
                       r"drag the slider|trascina il cursore|confirm it's you|conferma la tua identità", re.I)


def check_challenge(page: Page):
    try:
        txt = page.inner_text("body", timeout=3000)[:20000]
    except Exception:
        return
    if CHALLENGE.search(txt) or page.locator("iframe[src*='captcha']").count():
        raise NeedsHuman("Verifica/CAPTCHA rilevata: completala a mano nel browser (clipper.bat login)")


def login_session():
    """Apre le pagine di login: accedi a mano una volta, poi chiudi il browser."""
    with sync_playwright() as pw:
        ctx = open_context(pw)
        urls = ["https://studio.youtube.com", "https://www.tiktok.com/login", "https://www.instagram.com/accounts/login/"]
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(urls[0])
        for u in urls[1:]:
            ctx.new_page().goto(u)
        log.info("Fai il login sui 3 siti nel browser aperto, poi CHIUDI il browser.")
        try:
            while ctx.pages:
                time.sleep(1)
                ctx.pages[0].title()
        except Exception:
            pass
        try:
            ctx.close()
        except Exception:
            pass


CDP_PORT = 9333  # porta locale: il clipper può guidare la finestra che hai aperto


def connect_open_chrome(pw):
    """Si aggancia al Chrome del clipper aperto con open_social (None se non è aperto)."""
    try:
        browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{CDP_PORT}", timeout=5000)
        return browser.contexts[0]
    except Exception:
        return None


SOCIAL_UPLOAD_URLS = [
    "https://www.youtube.com/upload",                 # apre YouTube Studio sulla finestra di caricamento
    "https://www.tiktok.com/tiktokstudio/upload",
    "https://www.instagram.com/",                     # Instagram: poi "+ Crea" in alto a sinistra
]


def _chrome_exe() -> str:
    import os
    import shutil
    for c in (r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
              r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
              r"%LocalAppData%\Google\Chrome\Application\chrome.exe"):
        path = os.path.expandvars(c)
        if os.path.exists(path):
            return path
    return shutil.which("chrome") or "chrome"


def profile_in_use() -> bool:
    """True se il Chrome del clipper è già aperto (il profilo è bloccato)."""
    lock = BROWSER_PROFILE / (cfg()["publish"].get("browser_channel") or "chromium") / "lockfile"
    if not lock.exists():
        return False
    try:
        with open(lock, "a"):
            pass
        return False
    except PermissionError:
        return True


def open_social():
    """Apre il TUO Chrome sul profilo del clipper (già loggato) nelle pagine di caricamento dei 3 social."""
    import subprocess
    profile = BROWSER_PROFILE / (cfg()["publish"].get("browser_channel") or "chromium")
    subprocess.Popen([_chrome_exe(), f"--user-data-dir={profile}", "--no-first-run",
                      f"--remote-debugging-port={CDP_PORT}", "--remote-debugging-address=127.0.0.1",
                      "--no-default-browser-check", "--new-window", *SOCIAL_UPLOAD_URLS],
                     creationflags=0x00000008 | 0x00000200)  # DETACHED + NEW_PROCESS_GROUP
    log.info("Chrome del clipper aperto su YouTube, TikTok e Instagram")
