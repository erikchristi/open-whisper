"""Text an der Cursorposition der aktiven Anwendung einfügen."""

import logging
import time

import keyboard
import pyperclip

log = logging.getLogger(__name__)


def paste_text(text, method="clipboard"):
    """Fügt Text in die aktive App ein. Eine Exception heißt: nicht eingefügt.

    "clipboard": Zwischenablage sichern → Text kopieren → Strg+V → Zwischenablage
    wiederherstellen. Schnell und robust auch bei langen Texten.
    "type": Zeichenweise tippen – langsamer, aber lässt die Zwischenablage unberührt.
    """
    if not text:
        return
    if method == "type":
        keyboard.write(text, delay=0.005)
        log.info("Text getippt (%d Zeichen)", len(text))
        return

    old_clip = None
    try:
        old_clip = pyperclip.paste()
    except Exception:
        pass
    try:
        pyperclip.copy(text)
        time.sleep(0.05)
        keyboard.send("ctrl+v")
        time.sleep(_settle_seconds(text))
    finally:
        _restore(old_clip, text)
    log.info("Text eingefügt (%d Zeichen)", len(text))


def copy_text(text):
    """Legt Text in die Zwischenablage und lässt ihn dort."""
    pyperclip.copy(text)
    log.info("Text in die Zwischenablage gelegt (%d Zeichen)", len(text))


def _settle_seconds(text):
    """Zeit, bis die Ziel-App die Zwischenablage gelesen hat. Kommt der alte Inhalt zu früh
    zurück, fügt sie den ein. Lange Texte brauchen mehr: 20 Minuten Diktat (16.000 Zeichen) 1,9 s."""
    return min(0.3 + len(text) / 10_000, 3.0)


def _restore(old_clip, text):
    """Stellt die Zwischenablage wieder her, außer jemand hat inzwischen etwas anderes kopiert."""
    try:
        if old_clip and pyperclip.paste() == text:
            pyperclip.copy(old_clip)
    except Exception:
        log.warning("Zwischenablage konnte nicht wiederhergestellt werden")
