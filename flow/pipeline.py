"""Weg eines Diktats von der Aufnahme zum fertigen Text: erkennen, dann bearbeiten."""

import logging
import traceback
from typing import NamedTuple

from flow import polish, recognition

log = logging.getLogger(__name__)


class Result(NamedTuple):
    text: str  # das wird eingefügt; leer, wenn nichts gesprochen wurde
    raw: str   # so kam es aus der Erkennung
    hint: str  # Zusatz für die Pille, meist leer


def process(audio, cfg, transcriber, window):
    """Verarbeitet eine Aufnahme mit den Einstellungen dieses Diktats.

    Eine Exception heißt, dass die Erkennung gescheitert ist. Scheitert erst die Bearbeitung,
    gilt der Rohtext.
    """
    raw, asr_hint = recognition.recognize(audio, cfg, transcriber)
    if not raw:
        return Result("", "", asr_hint)
    try:
        text, text_hint = polish.finish_text(raw, cfg, window)
    except Exception as exc:
        # ohne den Text der Exception: darin könnte bei Netzfehlern der Key stehen
        log.error("Bearbeitung gescheitert (%s)\n%s", type(exc).__name__, "".join(traceback.format_tb(exc.__traceback__)))
        text, text_hint = raw, "Text unbearbeitet"
    return Result(text, raw, ", ".join(filter(None, (asr_hint, text_hint))))
