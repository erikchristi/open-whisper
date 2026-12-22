"""app.py --file x.wav: eine Datei erkennen statt ins Mikrofon zu sprechen.

Der Text geht nach stdout, alles andere nach stderr. Es gelten dieselben Einstellungen wie beim
Diktieren, auch Mistral und Glättung. Läuft neben der App: kein Mikrofon, keine Tasten, kein
Fenster, kein Verlauf.
"""

import io
import logging
import struct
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
        audio, file_note = read_wav(path, cfg["sample_rate"])
        transcriber = Transcriber(cfg)
        transcriber.load_async()
        result = pipeline.process(audio, cfg, transcriber, window=("", ""))
    except FileProblem as exc:
        return _fail(exc)
    except Exception as exc:
        return _fail(" ".join(str(exc).split()) or type(exc).__name__)
    for note in (file_note, settings_problem(), result.hint, "" if result.text else "Nichts erkannt"):
        if note:
            print(f"Hinweis: {note}", file=sys.stderr)
    if result.text:
        print(result.text)
    return 0


def _fail(reason):
    print(f"Fehler: {reason}", file=sys.stderr)
    return 1


def read_wav(path, sample_rate):
    """Liest eine PCM-WAV-Datei. Ergebnis: (Ton als float32, mono, in dieser Abtastrate; Hinweis oder "")."""
    name = Path(path).name
    try:
        raw, missing = _with_true_length(Path(path).read_bytes())
        with wave.open(io.BytesIO(raw), "rb") as wav:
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
    note = f"{name} ist abgeschnitten, erkannt wird nur der vorhandene Teil" if missing else ""
    return resample(audio.reshape(-1, channels).mean(axis=1), rate, sample_rate), note


UNKNOWN_LENGTH = 0x7FFFF000  # ab hier hat ein Programm die Länge nicht gekannt und einen Höchstwert eingetragen


def _with_true_length(raw):
    """Berichtigt die Längen im Kopf nach dem, was wirklich in der Datei steht. Ergebnis: (Datei, fehlt am
    Ende etwas?). Programme, die in eine Leitung schreiben, tragen dort 0 oder einen Höchstwert ein."""
    pos = 12
    while (chunk := _chunk(raw, pos)) and chunk[0] != b"data":
        pos += 8 + chunk[1] + chunk[1] % 2
    if raw[:4] != b"RIFF" or not chunk:
        return raw, False  # wave.open sagt, was daran nicht stimmt
    size, there = chunk[1], len(raw) - pos - 8
    if size == 0 and _only_chunks(raw, pos + 8):
        there = 0
    fixed = bytearray(raw)
    struct.pack_into("<I", fixed, 4, min(len(raw) - 8, 0xFFFFFFFF))
    struct.pack_into("<I", fixed, pos + 4, min(there, size or there))
    return fixed, there < size < UNKNOWN_LENGTH


def _chunk(raw, pos):
    """(Name, Länge) des Abschnitts an dieser Stelle, None am Ende der Datei."""
    return struct.unpack_from("<4sI", raw, pos) if pos + 8 <= len(raw) else None


def _only_chunks(raw, pos):
    """Stehen ab hier nur noch weitere Abschnitte (Titel, Marken), also kein Ton?"""
    while chunk := _chunk(raw, pos):
        if not chunk[0].isascii() or not chunk[0].decode("ascii").isprintable():
            return False
        pos += 8 + chunk[1] + chunk[1] % 2
    return pos >= len(raw) and pos <= len(raw) + 1
