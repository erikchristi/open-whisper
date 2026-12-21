"""Erkennung durch Mistral (Voxtral): schickt eine Aufnahme hoch und liefert den Text.

Der Key steht nur in der Kopfzeile der einen Anfrage. Fehlertexte von Bibliotheken und Server
können ihn enthalten; deshalb verlässt dieses Modul nur ein CloudError mit eigenem Text.
Weiterleitungen folgt http.client nicht, der Key geht also nie an einen anderen Rechner.
"""

import http.client
import io
import json
import logging
import time
import urllib.parse
import uuid
import wave

import numpy as np

log = logging.getLogger(__name__)

URL = "https://api.mistral.ai/v1"
DEFAULT_MODEL = "voxtral-mini-transcribe-3"
CONNECT_SECONDS = 10
BLOCK = 64 * 1024

REASONS = {401: "Key abgelehnt", 403: "Key abgelehnt", 402: "Guthaben aufgebraucht", 413: "Aufnahme zu groß",
           429: "Limit erreicht"}


class CloudError(Exception):
    """Warum es nicht ging, kurz und für den Nutzer lesbar."""


def transcribe(audio, sample_rate, key, model="", terms=(), url=URL, timeout=60):
    """Erkennt eine Aufnahme (float32, mono). terms: Wörter, die darin vorkommen könnten.

    timeout: so viele Sekunden darf nichts vorangehen. 20 Minuten Ton sind 38 MB, deshalb gibt es
    insgesamt mehr Zeit: timeout plus ein Fünftel der Aufnahmedauer (bei 20 Minuten 5 Minuten, das
    schafft ein Upload mit gut 1 Mbit/s). Danach ist der Rechner selbst schneller.
    """
    deadline = time.monotonic() + timeout + len(audio) / sample_rate / 5
    fields = [("model", model or DEFAULT_MODEL), *(("context_bias", term) for term in terms)]
    try:
        body, content_type = _multipart(fields, _wav(audio, sample_rate))
        started = time.monotonic()
        status, data = _post(f"{url.rstrip('/')}/audio/transcriptions", key, body, content_type, timeout, deadline)
        log.info("Mistral: Antwort %d nach %.1f s (%.1f MB)", status, time.monotonic() - started, len(body) / 1e6)
        if status != 200:
            raise CloudError(REASONS.get(status, f"Fehler {status}"))
        text = json.loads(data)["text"]
        if not isinstance(text, str):
            raise ValueError
        return text.strip()
    except CloudError:
        raise
    except TimeoutError:
        reason = "keine Antwort"
    except (OSError, http.client.HTTPException) as exc:
        broken = isinstance(exc, (http.client.HTTPException, ConnectionResetError, ConnectionAbortedError))
        reason = "Verbindung abgebrochen" if broken else "nicht erreichbar"
        log.warning("Mistral: Verbindung gescheitert (%s)", type(exc).__name__)
    except Exception as exc:
        reason = "unbrauchbare Antwort oder Einstellung"
        log.warning("Mistral: %s", type(exc).__name__)
    raise CloudError(reason)  # außerhalb von except: so hängt der ursprüngliche Fehler nicht daran


def _post(url, key, body, content_type, timeout, deadline):
    """Ergebnis: (Status, Antwort)."""
    parts = urllib.parse.urlsplit(url)
    kind = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    connection = kind(parts.hostname, parts.port, timeout=min(timeout, CONNECT_SECONDS))

    def blocks():
        for start in range(0, len(body), BLOCK):
            if time.monotonic() > deadline:
                raise TimeoutError
            yield body[start : start + BLOCK]

    try:
        connection.connect()
        connection.sock.settimeout(timeout)  # gilt für jeden Block einzeln
        try:
            connection.request("POST", parts.path, blocks(), {
                "Authorization": f"Bearer {key}", "Content-Type": content_type, "Content-Length": str(len(body))})
        except ConnectionError:
            pass  # wer die Anfrage ablehnt, legt oft mitten im Hochladen auf: Die Antwort nennt den Grund
        connection.sock.settimeout(max(1, deadline - time.monotonic()))
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def _multipart(fields, wav):
    boundary = uuid.uuid4().hex
    head = "".join(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
                   for name, value in fields)
    head += (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="diktat.wav"\r\n'
             "Content-Type: audio/wav\r\n\r\n")
    return b"".join((head.encode(), wav, f"\r\n--{boundary}--\r\n".encode())), f"multipart/form-data; boundary={boundary}"


def _wav(audio, sample_rate):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
    return buffer.getvalue()
