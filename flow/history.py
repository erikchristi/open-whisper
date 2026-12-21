"""Verlauf der Diktate und Sicherung der Aufnahmen: Ein Diktat geht nicht verloren.

Ablauf je Diktat: add() sichert die Aufnahme als WAV, noch bevor die Erkennung beginnt.
recognized() ergänzt den Text, done() löscht die Aufnahme. Bleibt ein Diktat unterwegs stehen
(Fehler, Absturz), findet retryable() es wieder, auch nach einem Neustart.

  %APPDATA%\\open-whisper\\history.json      Liste, ältestes zuerst: id, time, status, text, raw
  %APPDATA%\\open-whisper\\recordings\\*.wav  Aufnahmen ohne Ergebnis, Dateiname = id

Ist der Verlauf aus (keep=False), stehen Texte nur im Arbeitsspeicher, und close() löscht alle
Aufnahmen.
"""

import dataclasses
import datetime
import logging
import os
import threading
import wave

import numpy as np

from flow.config import data_dir, read_or_set_aside, write_json

log = logging.getLogger(__name__)

MAX_ENTRIES = 100
MAX_RECORDINGS = 10  # 20 Minuten Ton sind rund 38 MB

UNRECOGNIZED = "unrecognized"  # Aufnahme liegt da, noch kein Text
UNPASTED = "unpasted"          # Text ist da, aber noch nirgends eingefügt
DONE = "done"


@dataclasses.dataclass
class Entry:
    id: str
    time: str
    status: str = UNRECOGNIZED
    text: str = ""
    raw: str = ""


class History:
    """Darf aus jedem Thread benutzt werden. Probleme mit der Platte stehen im Log und halten
    kein Diktat auf."""

    def __init__(self, keep=True):
        self._lock = threading.Lock()
        self._file = data_dir() / "history.json"
        self._recordings = data_dir() / "recordings"
        self._memory_only = set()  # ids, die nie in die Datei dürfen
        self._entries = []
        try:
            for item in read_or_set_aside(self._file, list):
                if isinstance(item, dict) and isinstance(item.get("id"), str):
                    rest = (str(item.get(name, "")) for name in ("time", "status", "text", "raw"))
                    self._entries.append(Entry(item["id"], *rest))
        except OSError as exc:
            log.error("history.json ist nicht lesbar (%s)", exc)
        if not keep:
            self._delete_recordings()
        self._adopt_recordings()

    # ---- Ablauf eines Diktats ----

    def add(self, audio, sample_rate, keep):
        """Neues Diktat: sichert die Aufnahme (float32, mono) und liefert seinen Eintrag."""
        now = datetime.datetime.now().astimezone()
        entry = Entry(id=now.strftime("%Y%m%d-%H%M%S-%f"), time=now.isoformat(timespec="seconds"))
        try:
            self._write_wav(entry, audio, sample_rate)
        except OSError as exc:
            log.error("Aufnahme konnte nicht gesichert werden (%s)", exc)
        with self._lock:
            if not keep:
                self._memory_only.add(entry.id)
            self._entries.append(entry)
            self._trim()
            self._save()
        return entry

    def recognized(self, entry, text, raw):
        with self._lock:
            entry.text, entry.raw, entry.status = text, raw, UNPASTED
            self._save()

    def done(self, entry):
        """Der Text ist angekommen: Die Aufnahme wird nicht mehr gebraucht."""
        with self._lock:
            entry.status = DONE
            if entry.id in self._memory_only:
                self._entries.remove(entry)
            self._save()
            self._delete_wav(entry)

    def discard(self, entry):
        """Es wurde nichts gesprochen: Eintrag und Aufnahme verschwinden."""
        with self._lock:
            self._entries.remove(entry)
            self._save()
            self._delete_wav(entry)

    # ---- Erneut versuchen ----

    def retryable(self):
        """Das jüngste Diktat, dessen Text noch nicht angekommen ist, sonst None."""
        with self._lock:
            return next((e for e in reversed(self._entries) if self._can_retry(e)), None)

    def can_retry(self, entry):
        with self._lock:
            return self._can_retry(entry)

    def load_audio(self, entry):
        """Die gesicherte Aufnahme, wie add() sie bekommen hat (float32, mono)."""
        with wave.open(str(self._wav(entry)), "rb") as wav:
            pcm = np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16)
            return pcm.astype(np.float32) / 32767

    def entries(self):
        """Kopie aller Einträge, jüngster zuerst (für die Anzeige)."""
        with self._lock:
            return [dataclasses.replace(e) for e in reversed(self._entries)]

    def close(self, keep):
        """Beim Beenden: Ist der Verlauf aus, bleibt keine Aufnahme liegen."""
        if not keep:
            self._delete_recordings()

    # ---- intern ----

    def _can_retry(self, entry):
        return entry.status == UNPASTED or (entry.status == UNRECOGNIZED and self._wav(entry).exists())

    def _wav(self, entry):
        return self._recordings / f"{entry.id}.wav"

    def _write_wav(self, entry, audio, sample_rate):
        self._recordings.mkdir(parents=True, exist_ok=True)
        path = self._wav(entry)
        temp = path.with_suffix(".tmp")  # erst fertig schreiben: eine halbe WAV wäre wertlos
        with wave.open(str(temp), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(sample_rate)
            wav.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
        os.replace(temp, path)

    def _delete_wav(self, entry):
        try:
            self._wav(entry).unlink(missing_ok=True)
        except OSError as exc:
            log.error("Aufnahme konnte nicht gelöscht werden (%s)", exc)

    def _delete_recordings(self):
        for path in self._recordings.glob("*"):
            try:
                path.unlink()
            except OSError as exc:
                log.error("Aufnahme konnte nicht gelöscht werden (%s)", exc)

    def _adopt_recordings(self):
        """Nimmt Aufnahmen auf, zu denen ein Eintrag fehlt, etwa nach einer kaputten history.json."""
        known = {e.id for e in self._entries}
        for path in self._recordings.glob("*.wav"):
            if path.stem not in known:
                recorded = datetime.datetime.fromtimestamp(path.stat().st_mtime).astimezone()
                self._entries.append(Entry(id=path.stem, time=recorded.isoformat(timespec="seconds")))
        self._entries.sort(key=lambda e: e.id)

    def _trim(self):
        for entry in self._entries[:-MAX_ENTRIES]:
            self._delete_wav(entry)
            self._memory_only.discard(entry.id)
        del self._entries[:-MAX_ENTRIES]
        for entry in [e for e in self._entries if self._wav(e).exists()][:-MAX_RECORDINGS]:
            self._delete_wav(entry)

    def _save(self):
        try:
            write_json(self._file, [dataclasses.asdict(e) for e in self._entries if e.id not in self._memory_only])
        except OSError as exc:
            log.error("history.json konnte nicht geschrieben werden (%s)", exc)
