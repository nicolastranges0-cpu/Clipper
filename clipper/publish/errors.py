"""Errori di pubblicazione comuni a browser e API."""


class NeedsHuman(Exception):
    """Login scaduto, CAPTCHA o verifica: serve il tuo intervento, non lo aggiriamo."""


class Unconfirmed(Exception):
    """L'invio è partito ma la piattaforma non ha mostrato la conferma: il video quasi certamente c'è.
    NON si ricarica (era la causa dei video doppi e tripli sul canale)."""
