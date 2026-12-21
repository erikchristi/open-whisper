"""Weg eines Diktats von der Aufnahme zum fertigen Text: erkennen, dann bearbeiten."""

import logging
import traceback
from typing import NamedTuple

import numpy as np

from flow import polish, recognition

log = logging.getLogger(__name__)


class Result(NamedTuple):
    text: str  # das wird eingefügt; leer, wenn nichts gesprochen wurde
    raw: str   # so kam es aus der Erkennung
    hint: str  # Zusatz für die Pille, meist leer


def process(audio, cfg, transcriber, window):
    """Verarbeitet eine Aufnahme mit den Einstellungen dieses Diktats.

    Eine Exception heißt, dass die Erkennung gescheitert ist. Scheitert erst die Bearbeitung
    oder liefert sie keinen Text, gilt der Rohtext.
    """
    raw, asr_hint = recognition.recognize(audio, cfg, transcriber)
    if not raw.strip():
        return Result("", "", asr_hint)
    try:
        text, text_hint = polish.finish_text(raw, cfg, window)
        if not (isinstance(text, str) and text.strip() and isinstance(text_hint, str)):
            raise ValueError
    except Exception as exc:
        # ohne den Text der Exception: darin könnte bei Netzfehlern der Key stehen
        log.error("Bearbeitung gescheitert (%s)\n%s", type(exc).__name__, "".join(traceback.format_tb(exc.__traceback__)))
        text, text_hint = raw, "Text unbearbeitet"
    return Result(text, raw, ", ".join(filter(None, (asr_hint, text_hint))))


def has_sound(audio, sample_rate):
    """Ist mindestens 0,3 s lang mehr als Grundrauschen zu hören? Ein Tastenklick reicht nicht."""
    step = sample_rate // 10
    blocks = audio[: len(audio) // step * step].reshape(-1, step)
    return int((np.sqrt(np.mean(blocks**2, axis=1)) > 0.01).sum()) >= 3
