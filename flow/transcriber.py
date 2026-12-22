"""Parakeet-Wrapper (onnx-asr): Hintergrund-Load, CUDA→CPU-Fallback, Teilung langer Aufnahmen."""

import logging
import os
import threading

import numpy as np

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
MIN_SECONDS = 0.3  # kürzere Aufnahmen sind versehentliche Tastendrücke

# Längere Aufnahmen gehen in Stücken durchs Modell. Gemessen mit Parakeet v3 an 67 Minuten deutscher
# Sprache: Mit Stücken bis 40 s sind 5 % der Wörter falsch, bis 60 s schon 6 %, weil Wörter fehlen. Ab
# etwa 90 s reicht außerdem oft der Speicher einer 6-GB-Karte nicht, dann dauert es über 10-mal so lange.
# Kürzere Stücke (10 bis 20 s) verlieren nicht weniger Wörter: 46 statt 47 von 4356 bei echter Sprache,
# bei langen vorgelesenen Sätzen sind 15 bis 30 s sogar etwas besser.
MAX_PIECE = 30 * SAMPLE_RATE  # so lang darf ein Stück höchstens sein
MIN_PIECE = 15 * SAMPLE_RATE  # erst danach wird eine Sprechpause gesucht
MIN_REST = 5 * SAMPLE_RATE    # kürzer soll das letzte Stück nicht werden: Dem Modell fehlt sonst Zusammenhang
FRAME = 512                   # 32 ms, das Raster der Sprechpausen-Erkennung


def _add_cuda_dll_dirs():
    """DLL-Ordner der pip-Pakete von onnxruntime-gpu[cuda,cudnn] registrieren.

    onnxruntime-gpu braucht CUDA 13 (Runtime, cuBLAS, cuFFT, cuRAND, nvrtc, nvJitLink) und
    cuDNN 9. Die pip-Wheels legen die DLLs je nach Paket unter site-packages/nvidia/cu13/bin/x86_64
    oder nvidia/cudnn/bin ab – deshalb werden alle Ordner unter nvidia/ mit DLLs eingesammelt.
    Fehlt eine transitive Abhängigkeit, meldet Windows nur irreführend "Modul nicht gefunden".

    os.add_dll_directory() allein reicht nicht immer: manche DLLs werden erst zur Laufzeit
    über die klassische Windows-DLL-Suche (u.a. PATH) nachgeladen. Deshalb zusätzlich in
    PATH voranstellen.
    """
    import importlib.util

    try:
        spec = importlib.util.find_spec("nvidia")
    except (ImportError, ValueError):
        spec = None
    if not spec or not spec.submodule_search_locations:
        return

    dirs = []
    for root in spec.submodule_search_locations:
        for path, _subdirs, files in os.walk(root):
            if any(f.lower().endswith(".dll") for f in files):
                os.add_dll_directory(path)
                dirs.append(path)
                log.debug("DLL-Pfad registriert: %s", path)

    if dirs:
        os.environ["PATH"] = os.pathsep.join(dirs) + os.pathsep + os.environ["PATH"]


def _sessions(obj, depth=4, seen=None):
    """Sammelt alle onnxruntime-Sessions, die im onnx-asr-Modellobjekt stecken."""
    import onnxruntime as ort

    seen = seen if seen is not None else set()
    if depth < 0 or id(obj) in seen:
        return []
    seen.add(id(obj))
    if isinstance(obj, ort.InferenceSession):
        return [obj]
    found = []
    children = obj.values() if isinstance(obj, dict) else getattr(obj, "__dict__", {}).values()
    for child in children:
        found += _sessions(child, depth - 1, seen)
    return found


def _find_pause(speech, first, last):
    """Das Bild (32 ms) zwischen first und last, in dem am ehesten eine Pause ist.

    Es muss selbst still sein (3 Bilder), und je länger ringsum Ruhe herrscht, desto besser
    (9 und 25 Bilder): So endet ein Stück möglichst am Satzende. Ganz ohne Pause wird es die
    leiseste Stelle.
    """
    region = speech[max(0, first - 12) : last + 12]
    score = sum(np.convolve(region, np.ones(n) / n, "same") for n in (3, 9, 25))
    offset = first - max(0, first - 12)
    return first + int(np.argmin(score[offset : offset + last - first]))


def _explain(exc):
    """Fehler beim Laden so, dass der Nutzer weiß, was zu tun ist. Unbekanntes bleibt, wie es ist."""
    names = {type(e).__name__ for e in (exc, exc.__cause__, exc.__context__) if e}
    if isinstance(exc, ImportError):
        return f"Programmteile fehlen, bitte setup.bat ausführen ({exc})"
    if names & {"LocalEntryNotFoundError", "ConnectError", "ConnectTimeout", "ConnectionError", "OfflineModeIsEnabled"}:
        return "Download gescheitert, bitte Internet prüfen und App neu starten"
    return str(exc) or type(exc).__name__


class Transcriber:
    """Lädt das Parakeet-Modell asynchron; transcribe() wartet bis es bereit ist."""

    def __init__(self, cfg, on_status=None):
        self.cfg = cfg
        self.on_status = on_status or (lambda text: None)
        self.model = None
        self.vad = None  # findet Sprechpausen; ohne sie entscheidet die Lautstärke
        self.device = None
        self.model_name = None
        self.load_error = None  # Grund als Text, wenn kein Modell geladen ist
        self.ready = threading.Event()

    def load_async(self):
        threading.Thread(target=self._load, name="model-load", daemon=True).start()

    def _load(self):
        """Was auch schiefgeht: ready wird gesetzt, sonst wartete jedes Diktat ewig."""
        try:
            self._load_model()
        except Exception as exc:
            log.exception("Modell-Load abgebrochen")
            self.load_error = _explain(exc)
        finally:
            self.ready.set()
        if self.model is None:
            log.error("Kein Modell geladen: %s", self.load_error)
            self.on_status("Fehler: Modell konnte nicht geladen werden")
            return
        self.on_status(f"Bereit – {self.model_name} ({self.device})")
        self._load_vad()

    def _load_vad(self):
        """Die Sprechpausen-Erkennung ist klein (2 MB) und läuft auf der CPU. Sie kommt nach dem
        Modell, damit kein Diktat auf sie wartet."""
        try:
            import onnx_asr

            self.vad = onnx_asr.load_vad("silero-vad", providers=["CPUExecutionProvider"])
        except Exception as exc:
            log.warning("Sprechpausen-Erkennung fehlt, geteilt wird nach Lautstärke: %s", exc)

    def _load_model(self):
        import onnx_asr
        import onnxruntime as ort

        ort.set_default_logger_severity(3)  # nur Fehler; Warnungen gehen sonst ungefiltert auf stderr
        want = self.cfg["device"]
        candidates = []
        if want in ("auto", "cuda"):
            if "CUDAExecutionProvider" in ort.get_available_providers():
                candidates.append(("cuda", "CUDAExecutionProvider", self.cfg["quantization_gpu"]))
            else:
                log.info("onnxruntime ohne CUDA-Unterstützung – überspringe GPU.")
        if want in ("auto", "cpu"):
            candidates.append(("cpu", "CPUExecutionProvider", self.cfg["quantization_cpu"]))

        if not candidates:
            self.load_error = ("GPU-Unterstützung fehlt, setup.bat ausführen oder device auf auto"
                               if want == "cuda" else f"Unbekannter Wert für device: {want}")
        model_name = self.cfg["model"]
        for device, provider, quantization in candidates:
            try:
                self.on_status(f"Lade Modell {model_name} ({device}) …")
                log.info("Lade Modell %s auf %s (Quantisierung: %s)", model_name, device, quantization)
                if device == "cuda":
                    _add_cuda_dll_dirs()
                    ort.preload_dlls()
                model = onnx_asr.load_model(model_name, quantization=quantization, providers=[provider])
                # onnxruntime fällt still auf die CPU zurück, wenn CUDA-DLLs fehlen
                if device == "cuda" and not any(
                    provider in s.get_providers() for s in _sessions(model)
                ):
                    raise RuntimeError("CUDA-Provider nicht aktiv (CUDA 13 / cuDNN 9 fehlen?)")
                # Warmup deckt CUDA-Fehler auf, die erst bei der ersten Inferenz auftreten
                model.recognize(np.zeros(int(0.5 * SAMPLE_RATE), dtype=np.float32), sample_rate=SAMPLE_RATE)
                self.model = model
                self.device = device
                self.model_name = model_name
                self.load_error = None
                log.info("Modell bereit: %s auf %s", model_name, device)
                return
            except Exception as exc:
                log.warning("Modell-Load auf %s fehlgeschlagen: %s", device, exc)
                self.load_error = _explain(exc)

    def transcribe(self, audio):
        """Transkribiert float32-Mono-Audio (16 kHz) zu Text."""
        self.ready.wait()
        if self.model is None:
            raise RuntimeError(f"Modell nicht geladen: {self.load_error}")
        if len(audio) < MIN_SECONDS * SAMPLE_RATE:
            return ""
        pieces = self._split(audio.astype(np.float32, copy=False))
        text = " ".join(filter(None, map(self._recognize, pieces)))
        log.info("Transkribiert: %d Zeichen aus %d Stück(en)", len(text), len(pieces))
        return text

    def _recognize(self, piece):
        """Ein Stück erkennen. Reicht dafür der Grafikspeicher nicht, weil gerade andere Programme
        ihn belegen, klappt es mit kürzeren Stücken vielleicht noch."""
        try:
            return self.model.recognize(piece, sample_rate=SAMPLE_RATE).strip()
        except Exception as exc:
            if len(piece) < 2 * MIN_REST:
                raise
            log.warning("%.0f s am Stück gescheitert, versuche es in zwei Hälften: %s", len(piece) / SAMPLE_RATE, exc)
        middle = len(piece) // 2
        cut = _find_pause(self._speech(piece), (middle - MIN_REST // 2) // FRAME, (middle + MIN_REST // 2) // FRAME) * FRAME
        return " ".join(filter(None, (self._recognize(piece[:cut]), self._recognize(piece[cut:]))))

    def _split(self, audio):
        """Teilt lange Aufnahmen in Sprechpausen. Die Stücke ergeben zusammen wieder die ganze
        Aufnahme: Auch was die Pausen-Erkennung für Stille hält, geht ins Modell. Leise oder kurz
        Gesprochenes kann so nicht verloren gehen."""
        if len(audio) <= MAX_PIECE:
            return [audio]
        speech = self._speech(audio)
        pieces = []
        while len(audio) > MAX_PIECE:
            last = min(MAX_PIECE, len(audio) - MIN_REST) // FRAME
            cut = _find_pause(speech, MIN_PIECE // FRAME, last)
            pieces.append(audio[: cut * FRAME])
            audio, speech = audio[cut * FRAME :], speech[cut:]
        return [*pieces, audio]

    def _speech(self, audio):
        """Je Bild (32 ms) ein Maß dafür, wie sehr dort gesprochen wird: Wahrscheinlichkeit laut
        Pausen-Erkennung, dazu mit weniger Gewicht die Lautstärke."""
        frames = np.pad(audio, (0, -len(audio) % FRAME)).reshape(-1, FRAME)
        level = 20 * np.log10(np.sqrt(np.mean(frames**2, axis=1)) + 1e-6)
        speech = 0.3 * (level - level.min()) / (np.ptp(level) + 1e-6)
        if self.vad:
            try:
                # in Blöcken nebeneinander, das ist viermal so schnell wie am Stück
                blocks = [audio[i : i + 1000 * FRAME] for i in range(0, len(audio), 1000 * FRAME)]
                for i, result in self.vad.process(blocks, sample_rate=SAMPLE_RATE, batch_size=16):
                    speech[1000 * i :][: len(result.probabilities)] += result.probabilities
            except Exception as exc:
                log.warning("Sprechpausen-Erkennung gescheitert, geteilt wird nach Lautstärke: %s", exc)
        return speech
