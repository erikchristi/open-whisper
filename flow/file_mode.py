"""app.py --file x.wav: eine Datei erkennen statt ins Mikrofon zu sprechen.

Der Text geht nach stdout, alles andere nach stderr. Es gelten dieselben Einstellungen wie beim
Diktieren, auch Mistral und Glättung. Läuft neben der App: kein Mikrofon, keine Tasten, kein
Fenster, kein Verlauf.
"""

import logging
import sys
import wave
from pathlib import Path

import numpy as np

from flow import pipeline
from flow.config import load_config, settings_problem
from flow.recorder import resample
from flow.transcriber import Transcriber


class FileProblem(Exception):
    """Mit der Datei stimmt etwas nicht; der Text ist für den Nutzer."""


def run(path):
    """Ergebnis: der Exit-Code, 0 oder 1."""
    logging.basicConfig(level=logging.WARNING, format="%(message)s", stream=sys.stderr)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):  # umgeleitet schriebe Windows sonst in cp1252
            stream.reconfigure(encoding="utf-8")
    try:
        cfg = load_config()
        audio = read_wav(path, cfg["sample_rate"])
        transcriber = Transcriber(cfg)
        transcriber.load_async()
        result = pipeline.process(audio, cfg, transcriber, window=("", ""))
    except FileProblem as exc:
        return _fail(exc)
    except Exception as exc:
        return _fail(" ".join(str(exc).split()) or type(exc).__name__)
    for note in (settings_problem(), result.hint, "" if result.text else "Nichts erkannt"):
        if note:
            print(f"Hinweis: {note}", file=sys.stderr)
    if result.text:
        print(result.text)
    return 0


def _fail(reason):
    print(f"Fehler: {reason}", file=sys.stderr)
    return 1


def read_wav(path, sample_rate):
    """Liest eine PCM-WAV-Datei als float32, mono, in dieser Abtastrate."""
    name = Path(path).name
    try:
        with wave.open(str(path), "rb") as wav:
            channels, width, rate = wav.getnchannels(), wav.getsampwidth(), wav.getframerate()
            data = wav.readframes(wav.getnframes())
    except FileNotFoundError:
        raise FileProblem(f"Datei nicht gefunden: {path}") from None
    except (wave.Error, EOFError):
        raise FileProblem(f"{name} ist keine lesbare WAV-Datei (gebraucht wird unkomprimiertes PCM)") from None
    except OSError as exc:
        raise FileProblem(f"{name} lässt sich nicht öffnen ({exc.strerror})") from None
    data = np.frombuffer(data, np.uint8)
    data = data[: len(data) // (width * channels) * width * channels]  # abgeschnittene Datei
    if not len(data) or not rate:
        raise FileProblem(f"{name} enthält keinen Ton")
    if width == 1:  # als einzige Breite ohne Vorzeichen
        audio = (data.astype(np.float32) - 128) / 128
    else:  # auf 32 Bit bringen, die fehlenden unteren Bytes sind 0
        wide = np.zeros((len(data) // width, 4), np.uint8)
        wide[:, 4 - width:] = data.reshape(-1, width)
        audio = wide.view("<i4")[:, 0].astype(np.float32) / 2**31
    return resample(audio.reshape(-1, channels).mean(axis=1), rate, sample_rate)
