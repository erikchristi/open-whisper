"""Erkennung durch Mistral (Voxtral): schickt eine Aufnahme hoch und liefert den Text.

Der Key steht nur in der Kopfzeile der einen Anfrage. Fehlertexte von Bibliotheken und Server
können ihn enthalten; deshalb verlässt dieses Modul nur ein CloudError mit eigenem Text.
Weiterleitungen folgt http.client nicht, der Key geht also nie an einen anderen Rechner. Ohne https
geht nichts hinaus, außer an Rechner im eigenen Netz.
"""

import http.client
import io
import ipaddress
import json
import logging
import socket
import time
import urllib.parse
import uuid
import wave
from concurrent.futures import ThreadPoolExecutor

import numpy as np

log = logging.getLogger(__name__)

URL = "https://api.mistral.ai/v1"
DEFAULT_MODEL = "voxtral-mini-transcribe-3"
CONNECT_SECONDS = 10
BLOCK = 64 * 1024
MAX_REPLY = 4_000_000  # Byte; der Text von 20 Minuten hat etwa 20.000

REASONS = {401: "Key abgelehnt", 403: "Key abgelehnt", 402: "Guthaben aufgebraucht", 413: "Aufnahme zu groß",
           429: "Limit erreicht"}


class CloudError(Exception):
    """Warum es nicht ging, kurz und für den Nutzer lesbar."""


def transcribe(audio, sample_rate, key, model="", terms=(), url=URL, timeout=60):
    """Erkennt eine Aufnahme (float32, mono). terms: Wörter, die darin vorkommen könnten.

    timeout: so viele Sekunden darf das Hochladen stocken. 20 Minuten Ton sind 38 MB, deshalb gilt
    für alles zusammen, auch das Warten auf die Antwort, eine längere Frist: timeout plus ein
    Fünftel der Aufnahmedauer (bei 20 Minuten 5 Minuten, das schafft ein Upload mit gut 1 Mbit/s).
    """
    started = time.monotonic()
    deadline = started + timeout + len(audio) / sample_rate / 5
    fields = [("model", model or DEFAULT_MODEL), *(("context_bias", term) for term in terms)]
    connection = None
    # Eigener Thread, damit die Frist auch gilt, wenn der Server Kopfzeilen tröpfelt oder die
    # Namensauflösung hängt: Das bemerkt kein Socket-Timeout.
    pool = ThreadPoolExecutor(1)
    try:
        connection, path = _connection(url, min(timeout, CONNECT_SECONDS))
        if not (key.isascii() and key.isprintable()):
            raise CloudError("Key enthält ungültige Zeichen")
        body, content_type = _multipart(fields, _wav(audio, sample_rate))
        headers = {"Authorization": f"Bearer {key}", "Content-Type": content_type, "Content-Length": str(len(body))}
        job = pool.submit(_post, connection, path, body, headers, timeout, deadline)
        status, data = job.result(max(0, deadline - time.monotonic()))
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
        reason = "unbrauchbare Antwort"
        log.warning("Mistral: %s", type(exc).__name__)
    finally:
        pool.shutdown(wait=False)
        _hang_up(connection)
    raise CloudError(reason)  # außerhalb von except: so hängt der ursprüngliche Fehler nicht daran


class _LocalConnection(http.client.HTTPConnection):
    """Unverschlüsselt nur zu Rechnern im eigenen Netz, geprüft an der wirklichen Gegenstelle."""

    def connect(self):
        super().connect()
        if ipaddress.ip_address(self.sock.getpeername()[0].split("%")[0]).is_global:
            self.close()
            raise CloudError("ohne https:// nur im eigenen Netz")


def _connection(url, timeout):
    """Ergebnis: (noch nicht geöffnete Verbindung, Pfad der Anfrage)."""
    try:
        parts = urllib.parse.urlsplit(url.strip())
        kind = {"https": http.client.HTTPSConnection, "http": _LocalConnection}[parts.scheme]
        if not parts.hostname or parts.query or parts.fragment or "@" in parts.netloc:
            raise ValueError
        return kind(parts.hostname, parts.port, timeout=timeout), f"{parts.path.rstrip('/')}/audio/transcriptions"
    except (ValueError, KeyError, AttributeError, http.client.InvalidURL):
        pass
    raise CloudError("Adresse ungültig")


def _post(connection, path, body, headers, timeout, deadline):
    """Ergebnis: (Status, Antwort)."""
    def blocks():
        for start in range(0, len(body), BLOCK):
            if time.monotonic() > deadline:
                raise TimeoutError
            yield body[start : start + BLOCK]

    connection.connect()
    connection.sock.settimeout(timeout)  # gilt für jeden Block einzeln
    try:
        connection.request("POST", path, blocks(), headers)
    except ConnectionError:
        pass  # wer die Anfrage ablehnt, legt oft mitten im Hochladen auf: Die Antwort nennt den Grund
    connection.sock.settimeout(max(0.1, deadline - time.monotonic()))
    data = b""
    with connection.getresponse() as response:
        while chunk := response.read1(BLOCK):
            data += chunk
            if time.monotonic() > deadline:
                raise TimeoutError
            if len(data) > MAX_REPLY:
                raise ValueError
        if response.length:  # weniger als angekündigt; read1() meldet das nicht
            raise http.client.IncompleteRead(b"")
        return response.status, data


def _hang_up(connection):
    """Beendet auch eine Übertragung, die im anderen Thread noch läuft."""
    sock = connection and connection.sock
    if sock:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass  # schon getrennt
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
