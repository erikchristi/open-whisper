"""Mikrofonaufnahme: dauerhaft offener Stream mit Pre-Roll-Ringpuffer.

Geräte werden mit ihrer nativen Abtastrate geöffnet (Resampling auf die Modell-Rate
passiert in stop()), bevorzugt über WASAPI. Nach dem Öffnen prüft eine Liveness-Probe,
ob wirklich Daten fließen — auf manchen Systemen (z. B. MME bei erzwungenen 16 kHz)
bleibt ein Stream sonst „aktiv“, liefert aber nie einen Callback.
"""

import collections
import logging
import threading
import time

import numpy as np
import sounddevice as sd
import soxr

log = logging.getLogger(__name__)

PROBE_TIMEOUT = 1.0  # s: Wartezeit auf den ersten Callback nach dem Öffnen
DEAD_AFTER = 1.5     # s: ohne Callback gilt ein "aktiver" Stream als tot
WARN_BEFORE = 60     # s: so lange vor dem Zeitlimit kommt on_warning


def resample(audio, src_rate, dst_rate):
    """Rechnet Mono-Audio auf eine andere Abtastrate um.

    Mit Tiefpass: Was die Zielrate nicht darstellen kann (bei 16 kHz alles über 8 kHz), fällt
    weg. Ohne ihn erschiene es gespiegelt mitten in der Sprache, etwa 10 kHz als 6 kHz.
    """
    return _resample_chunks([audio], src_rate, dst_rate)


def _resample_chunks(chunks, src_rate, dst_rate):
    """Wie resample(), für einen Ton in Blöcken. Er wird vorher nicht zusammengefügt: 20 Minuten
    in 48 kHz sind 230 MB, die sonst doppelt im Speicher lägen."""
    if src_rate == dst_rate:
        parts = chunks
    else:
        stream = soxr.ResampleStream(src_rate, dst_rate, 1, dtype="float32")
        parts = [stream.resample_chunk(chunk.astype(np.float32, copy=False)) for chunk in chunks]
        parts.append(stream.resample_chunk(np.zeros(0, dtype=np.float32), last=True))
    return np.concatenate(parts).astype(np.float32, copy=False) if parts else np.zeros(0, dtype=np.float32)


def input_devices():
    """Mikrofone für die Auswahl: [(Wert für input_device, Name), ...]. Blockiert kurz.

    Der Wert ist der Name samt Schnittstelle, denn die Nummern verschieben sich, sobald ein Gerät
    dazukommt. Windows meldet jedes Gerät je Schnittstelle einmal; WASAPI genügt.
    """
    apis = [api["name"] for api in sd.query_hostapis()]
    found = [(info["index"], info["name"], apis[info["hostapi"]]) for info in sd.query_devices()
             if info["max_input_channels"] > 0]
    found = [d for d in found if "WASAPI" in d[2]] or found
    full = [f"{name}, {api}" for _index, name, api in found]
    return [(value if full.count(value) == 1 else index, name if full.count(value) == 1 else f"{name} (Nr. {index})")
            for value, (index, name, _api) in zip(full, found, strict=True)]


class Recorder:
    """Hält den Input-Stream dauerhaft offen; start()/stop() kippen nur ein Sammel-Flag.

    Der Callback läuft permanent, füttert einen Ringpuffer von pre_roll_seconds Länge
    und misst den aktuellen Pegel (self.level, RMS) für das VU-Meter. on_limit wird
    (einmalig, aus dem Audio-Thread) gerufen, wenn max_seconds erreicht ist, on_warning(Sekunden)
    ebenso WARN_BEFORE Sekunden davor. Gezählt wird der aufgenommene Ton, nicht die Uhr. Ist
    max_seconds nicht länger als WARN_BEFORE, gibt es keine Warnung.
    """

    def __init__(self, sample_rate=16000, input_device=None, max_seconds=120,
                 pre_roll_seconds=0.4, on_limit=None):
        self.sample_rate = sample_rate          # Zielrate (Parakeet: 16 kHz)
        self.capture_rate = sample_rate         # tatsächliche Geräterate, in open() gesetzt
        self.input_device = input_device
        self.max_seconds = max_seconds
        self.pre_roll_seconds = pre_roll_seconds
        self.on_limit = on_limit
        self.on_warning = None                  # on_warning(Sekunden bis zum Zeitlimit)
        self.level = 0.0                        # RMS des letzten Callbacks (VU-Meter)
        self.device_label = "kein Gerät"
        self._configure_frames()
        self._stream = None
        self._pre_roll = collections.deque()
        self._pre_roll_held = 0
        self._chunks = []
        self._frames = 0
        self._collecting = False
        self._limit_fired = False
        self._warning_fired = False
        self._last_data = 0.0                   # time.monotonic() des letzten Callbacks
        self._lock = threading.Lock()

    def _configure_frames(self):
        self.pre_roll_frames = int(self.pre_roll_seconds * self.capture_rate)
        self.max_frames = int(self.max_seconds * self.capture_rate)
        self.warn_frames = self.max_frames - WARN_BEFORE * self.capture_rate  # <= 0: keine Warnung

    @property
    def is_recording(self):
        return self._collecting

    # ---- Stream-Verwaltung ----

    def _candidates(self):
        """Aufnahme-Konfigurationen in Prioritätsreihenfolge: (device, rate, channels, label).

        Immer native Rate und native Kanalzahl (max. 2) — WASAPI-Shared-Mode liefert
        z. B. oft nur Daten, wenn die Kanalzahl dem Mix-Format entspricht.
        """

        def native(device):
            info = sd.query_devices(device, "input")  # ein Headset heißt als Ausgabe oft genauso
            return int(info["default_samplerate"]), min(2, info["max_input_channels"])

        cands = []
        if self.input_device is not None:
            rate, ch = native(self.input_device)
            cands.append((self.input_device, rate, ch, "konfiguriertes Gerät"))
            return cands
        # WASAPI-Standardeingang zuerst — zuverlässigste Host-API auf modernem Windows
        for api in sd.query_hostapis():
            if "WASAPI" in api["name"] and api["default_input_device"] >= 0:
                idx = api["default_input_device"]
                rate, ch = native(idx)
                cands.append((idx, rate, ch, "WASAPI-Standard"))
        # Fallbacks: PortAudio-Default (meist MME) mit nativer, dann mit Zielrate
        default_in = sd.default.device[0]
        if isinstance(default_in, int) and default_in >= 0:
            rate, ch = native(default_in)
            cands.append((default_in, rate, ch, "System-Standard"))
            cands.append((default_in, self.sample_rate, ch, "System-Standard (Zielrate)"))
        return cands

    def open(self):
        """Öffnet den dauerhaften Input-Stream; probiert Kandidaten durch, bis einer
        nachweislich Daten liefert."""
        if self._stream is not None:
            return
        errors = []
        for device, rate, channels, label in self._candidates():
            with self._lock:
                self._pre_roll.clear()
                self._pre_roll_held = 0
                self.capture_rate = rate
                self._configure_frames()
            self._last_data = 0.0
            try:
                stream = sd.InputStream(
                    samplerate=rate, channels=channels, dtype="float32",
                    device=device, callback=self._callback,
                )
                stream.start()
            except Exception as exc:
                errors.append(f"{label}: {exc}")
                log.warning("Kandidat %s nicht nutzbar: %s", label, exc)
                continue
            # Liveness-Probe: fließen wirklich Daten?
            deadline = time.monotonic() + PROBE_TIMEOUT
            while time.monotonic() < deadline and self._last_data == 0.0:
                time.sleep(0.05)
            if self._last_data == 0.0:
                errors.append(f"{label}: Stream liefert keine Daten")
                log.warning("Kandidat %s: Stream aktiv, aber keine Daten – verworfen", label)
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass
                continue
            self._stream = stream
            name = sd.query_devices(device, "input")["name"]
            self.device_label = f"{name} @ {rate} Hz/{channels}ch ({label})"
            log.info("Mikrofon-Stream aktiv: %s", self.device_label)
            return
        raise RuntimeError("Kein Mikrofon liefert Daten – " + "; ".join(errors))

    def close(self):
        with self._lock:
            self._collecting = False
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            finally:
                self._stream = None
            self.level = 0.0
            log.info("Mikrofon-Stream geschlossen")

    def _ensure_stream(self):
        """Öffnet den Stream neu, falls er fehlt oder keine Daten mehr liefert
        (z. B. nach Gerätewechsel — Windows lässt tote Streams „aktiv“ erscheinen)."""
        if self._stream is not None:
            silent_for = time.monotonic() - self._last_data
            if self._stream.active and silent_for < DEAD_AFTER:
                return
            log.warning("Mikrofon-Stream tot (letzte Daten vor %.1f s) – öffne neu", silent_for)
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        self.open()

    # ---- Aufnahme ----

    def start(self):
        self._ensure_stream()
        self._begin_collect()

    def _begin_collect(self):
        with self._lock:
            if self._collecting:
                return
            self._chunks = list(self._pre_roll)
            self._frames = sum(len(c) for c in self._chunks)
            self._limit_fired = self._warning_fired = False
            self._collecting = True
        log.info("Aufnahme gestartet (Pre-Roll: %.2f s)", self._frames / self.capture_rate)

    def stop(self):
        """Beendet das Sammeln und liefert das Audio (auf sample_rate resampelt);
        der Stream bleibt offen.

        Scheitert die Umrechnung, liegen die Blöcke noch bis zum nächsten start() hier: Ein zweiter
        Aufruf versucht es noch einmal, take_raw() liefert sie, wie sie sind."""
        with self._lock:
            self._collecting = False
        audio = _resample_chunks(self._chunks, self.capture_rate, self.sample_rate)
        self._chunks = []
        log.info("Aufnahme beendet: %.1f s", len(audio) / self.sample_rate)
        return audio

    def take_raw(self):
        """Nach gescheitertem stop(): die Blöcke der Aufnahme in capture_rate. Danach sind sie hier weg."""
        blocks, self._chunks = self._chunks, []
        return blocks

    def _callback(self, indata, frames, time_info, status):
        if status:
            log.warning("Audio-Status: %s", status)
        self._last_data = time.monotonic()
        chunk = indata.mean(axis=1) if indata.shape[1] > 1 else indata[:, 0].copy()
        self.level = float(np.sqrt(np.mean(chunk * chunk)))
        fire_limit = fire_warning = False
        with self._lock:
            self._pre_roll.append(chunk)
            self._pre_roll_held += len(chunk)
            # trimmen, solange der Puffer auch ohne den ältesten Block lang genug bleibt
            while self._pre_roll and self._pre_roll_held - len(self._pre_roll[0]) >= self.pre_roll_frames:
                self._pre_roll_held -= len(self._pre_roll.popleft())
            if self._collecting:
                if self._frames >= self.max_frames:
                    if not self._limit_fired:
                        self._limit_fired = True
                        fire_limit = True
                else:
                    self._chunks.append(chunk)
                    self._frames += len(chunk)
                    if 0 < self.warn_frames <= self._frames and not self._warning_fired:
                        self._warning_fired = fire_warning = True
        if fire_warning and self.on_warning:
            self.on_warning(WARN_BEFORE)
        if fire_limit:
            log.info("Zeitlimit erreicht (%d s)", self.max_frames // self.capture_rate)
            if self.on_limit:
                self.on_limit()
