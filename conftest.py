"""Prüfstand für alle Tests: die echte App, ringsum nur Attrappen.

Getestet wird von außen: Taste drücken, Ton einspeisen, eingefügten Text ansehen.
Ersetzt sind nur Mikrofon, Tastatur, Zwischenablage, Tray, Sprachmodell, Key-Ablage und
Cloud-Anbieter (echter HTTP-Server auf 127.0.0.1). Jede andere Netzverbindung lässt den
Test scheitern.

VERTRAG – das müssen die neuen Teile einhalten, sonst laufen die Tests ins Leere:

Dateien
  %APPDATA%\\open-whisper\\settings.json  überstimmt config.json und wird zu Beginn jedes
                                        Diktats neu gelesen (kein Neustart nötig)
  %APPDATA%\\open-whisper\\history.json   vergangene Diktate
  API-Keys                              keyring, Dienst "open-whisper", Benutzer = Anbieter;
                                        ebenfalls je Diktat neu gelesen
  In den Projektordner schreibt die App nichts (außer config.json und app.log wie bisher).

Schlüssel in settings.json (dazu alle bisherigen aus config.json, z. B. max_seconds)
  asr                     "local" (Standard) | "mistral"
  asr_model               Modell für asr="mistral" (das lokale Modell bleibt "model")
  asr_timeout_seconds     danach wird lokal erkannt
  polish                  Glättung an/aus (true/false)
  polish_timeout_seconds  danach gilt der Rohtext
  provider                "mistral" | "openai" | "groq" | "google" | "deepseek" | "custom"
  models                  {Anbieter: Modell für die Glättung}
  provider_urls           {Anbieter: Basis-Adresse}, z. B. {"mistral": "http://127.0.0.1:1234/v1"}
  dictionary              [{"write": "Logikfusion", "heard": ["logik fusion"]}]
  snippets                [{"trigger": "meine signatur", "text": "Viele Grüße ..."}]
  history                 Verlauf an/aus (true/false)

Glättung            POST {Basis}/chat/completions, "Authorization: Bearer <Key>", Antwort am
                    Stück (kein Streaming). Anweisungen und Wörterbuch-Begriffe stehen in der
                    System-Nachricht, die LETZTE User-Nachricht enthält ausschließlich den zu
                    glättenden Text. Snippet-Texte gehen nie hinaus. Texte über 2.000 Zeichen
                    gehen in Abschnitten; scheitert einer, bleibt nur dieser roh.
Glättung entfällt   (gewollt, aber nicht möglich, oder die Antwort ist unbrauchbar): Rohtext
                    einfügen, Overlay zeigt einen Text mit "ohne Glättung".
Erkennung Mistral   POST {Basis}/audio/transcriptions als multipart: WAV im Teil "file",
                    Wörterbuch-Begriffe ("write") im Feld "context_bias". Scheitert sie, wird
                    dieselbe Aufnahme lokal erkannt. Umgekehrt nie: asr="local" heißt lokal.
Ohne Key            geht keine Anfrage hinaus. Nur "custom" darf ohne Key arbeiten (Ollama).
Stil je App         flow.context.active_window() -> (Programmname, Fenstertitel), z. B.
                    ("OUTLOOK.EXE", "Angebot - Nachricht"). Daraus wird eine Kategorie (Mail,
                    Chat, Code, Sonstiges) in der System-Nachricht. Der Titel geht nie hinaus.
                    Kein anderer Code fragt Windows nach dem aktiven Fenster.
Zeitwarnung         60 s vor max_seconds, gemessen am aufgenommenen Ton (nicht an der Uhr),
                    Overlay-Text mit "Minute".
Fehler              Overlay-Text mit "Fehler"; Erfolg beginnt weiter mit "Eingefügt".
Erneut versuchen    Tray-Eintrag, dessen Name "erneut" enthält; das Ergebnis wird eingefügt
                    oder liegt in der Zwischenablage. Geht auch nach einem Neustart der App
                    (bei history=false nur bis zum Beenden, denn dann bleibt nichts liegen).

Bestehende Namen, auf die sich der Prüfstand stützt: app.App (run, quit, root, state mit
"idle"/"recording"), app.Overlay, flow.config.CONFIG_PATH, flow.shortcuts.create_*_shortcut
sowie flow.recorder.Recorder (open, start, stop, close).
"""

import asyncio
import contextlib
import email
import http.server
import importlib.util
import io
import json
import os
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import types
import wave
from pathlib import Path

import numpy as np
import pytest

os.environ["PYSTRAY_BACKEND"] = "dummy"  # echte Menü-Klassen, aber kein Windows-Icon

import onnx_asr
import onnxruntime
import pystray
from onnx_asr.adapters import TextResultsAsrAdapter, VadAdapter
from onnx_asr.asr import Asr, TimestampedResult
from onnx_asr.vad import ProbabilityChunk, Vad

REPO = Path(__file__).resolve().parent
MODEL_RATE = 16000


# ---- Tonsprache: jedes Wort ist ein Ton mit eigener Frequenz (300 bis 3800 Hz) ----

WORDS = """
    ich du wir heute morgen gestern kommt geht bleibt die der das rechnung angebot termin
    kunde projekt bitte danke hallo welt und oder nicht noch schon bald später sofort
    ute minute eine wartet logik fusion öl heizöl ölig häute größe müller
    meine signatur server lokal eins zwei drei vier fünf sechs sieben acht neun zehn
    antworten senden prüfen anrufen
""".split()
FREQUENCY = {word: 300 + 50 * i for i, word in enumerate(WORDS)}
WORD_SECONDS, GAP_SECONDS = 0.3, 0.2


def speak(text, rate=MODEL_RATE):
    """Macht aus Text Ton: je Wort ein Ton, dahinter eine kurze Pause."""
    t = np.arange(int(WORD_SECONDS * rate)) / rate
    fade = np.minimum(1.0, np.minimum(t, t[::-1]) / 0.005)  # 5 ms, gegen Knacken
    gap = np.zeros(int(GAP_SECONDS * rate))
    parts = [np.zeros(0)]
    for word in text.split():
        parts += [0.3 * fade * np.sin(2 * np.pi * FREQUENCY[word] * t), gap]
    return np.concatenate(parts).astype(np.float32)


def listen(audio, rate=MODEL_RATE):
    """Gegenstück zu speak(): liest die Wörter per FFT wieder aus dem Ton.

    Fehlende, vertauschte, doppelte oder zerschnittene Wörter fallen dadurch im Text auf.
    """
    step = rate // 100
    n = len(audio) // step
    loud = np.abs(audio[: n * step]).reshape(n, step).max(axis=1) > 0.05
    edges = np.flatnonzero(np.diff(np.concatenate(([0], loud.astype(int), [0]))))
    words = []
    for start, end in zip(edges[::2], edges[1::2], strict=True):
        if end - start < 2:
            continue
        burst = audio[start * step : end * step]
        peak = np.argmax(np.abs(np.fft.rfft(burst, rate)))  # rate Punkte = 1-Hz-Raster
        word = min(FREQUENCY, key=lambda w: abs(FREQUENCY[w] - peak))
        words.append(word if abs(FREQUENCY[word] - peak) <= 20 else "<unverständlich>")
    return " ".join(words)


# ---- Sprachmodell: echte onnx-asr-Hülle (recognize, with_vad, ...), innen listen() ----

class FakeAsr(Asr):
    """Versteht die Tonsprache. Wie die echte Grafikkarte scheitert es an langen Stücken."""

    MAX_SECONDS = 180

    def __init__(self):
        self.fail = None    # Exception, die bei jeder Erkennung ausgelöst wird
        self.spelling = {}  # so schreibt das Modell ein Wort, z. B. {"signatur": "Signatur."}

    def recognize_batch(self, waveforms, waveforms_len, /, **kwargs):
        if self.fail:
            raise self.fail
        if waveforms.shape[1] > self.MAX_SECONDS * MODEL_RATE:
            raise RuntimeError(f"Failed to allocate memory ({waveforms.shape[1] / MODEL_RATE:.0f} s Audio)")
        return iter([TimestampedResult(self._write(row[:n])) for row, n in zip(waveforms, waveforms_len, strict=True)])

    def _write(self, audio):
        return " ".join(self.spelling.get(word, word) for word in listen(audio).split())


class FakeVad(Vad):
    """Sprechpausen-Erkennung über die Lautstärke; das Zerteilen macht echter onnx-asr-Code."""

    def iter_probabilities(self, stream, sample_rate):
        for start, window in stream.windows(512, 512):
            speech = np.abs(window).max(axis=1, keepdims=True) > 0.02
            yield ProbabilityChunk(start, 512, speech.astype(np.float32))


def no_resampling(waveforms, lengths, rate):
    assert rate == MODEL_RATE, f"Das Modell bekam {rate} Hz statt {MODEL_RATE} Hz"
    return waveforms, lengths


# ---- Geräte ----

class Mic:
    """Ersatz für sounddevice. Die Geräterate lässt sich vor dem Öffnen ändern."""

    def __init__(self):
        self.rate = MODEL_RATE
        self.stream = None
        mic = self

        class InputStream:
            def __init__(self, callback=None, **kwargs):
                self.callback = callback
                self.active = False

            def start(self):
                self.active = True
                mic.stream = self
                mic.feed(np.zeros(mic.rate // 10, dtype=np.float32))  # Lebenszeichen für open()

            def stop(self):
                self.active = False

            close = abort = stop

        info = {"name": "Testmikrofon", "index": 0, "hostapi": 0, "max_input_channels": 1}
        api = {"name": "Windows WASAPI", "devices": [0], "default_input_device": 0}
        self.module = types.ModuleType("sounddevice")
        self.module.InputStream = InputStream
        self.module.PortAudioError = type("PortAudioError", (Exception,), {})
        self.module.default = types.SimpleNamespace(device=[0, -1])
        self.module.query_devices = lambda device=None, kind=None: {**info, "default_samplerate": float(self.rate)}
        self.module.query_hostapis = lambda index=None: [api] if index is None else api

    def feed(self, audio):
        """Liefert Ton in 100-ms-Blöcken an die App, viel schneller als in Echtzeit."""
        size = self.rate // 10
        for i in range(0, len(audio), size):
            block = audio[i : i + size].reshape(-1, 1).astype(np.float32)
            self.stream.callback(block, len(block), None, None)
            block[:] = 0  # PortAudio verwendet den Puffer wieder; wer nicht kopiert, verliert Ton


class Keys:
    """Ersatz für keyboard: merkt sich angemeldete Tasten und was eingefügt wurde."""

    def __init__(self, clipboard):
        self.pasted = []
        self.held = set()  # gerade gedrückte Tasten
        self.hooks = {}    # Handle -> (Art, Tasten oder None für alle, "down"/"up"/"both", Callback, suppress)
        m = self.module = types.ModuleType("keyboard")
        m.KEY_DOWN, m.KEY_UP = "down", "up"
        m.on_press_key = lambda key, cb, suppress=False: self._add(key, "down", cb, suppress)
        m.on_release_key = lambda key, cb, suppress=False: self._add(key, "up", cb, suppress)
        m.hook_key = lambda key, cb, suppress=False: self._add(key, "both", cb, suppress)
        m.on_press = lambda cb, suppress=False: self._add(None, "down", cb, suppress)
        m.on_release = lambda cb, suppress=False: self._add(None, "up", cb, suppress)
        m.hook = lambda cb, suppress=False, on_remove=None: self._add(None, "both", cb, suppress)
        m.add_hotkey = lambda key, cb, args=(), suppress=False, timeout=1, trigger_on_release=False: self._add(
            key, "up" if trigger_on_release else "down", lambda _event: cb(*args), suppress, "hotkey", cb)
        m.unhook = m.unhook_key = m.remove_hotkey = m.clear_hotkey = self._remove
        m.unhook_all = m.unhook_all_hotkeys = self.hooks.clear
        m.is_pressed = lambda key: self._name(key) in self.held
        m.send = m.press_and_release = lambda key, *a, **k: key == "ctrl+v" and self.pasted.append(clipboard.text)
        m.write = lambda text, *a, **k: self.pasted.append(text)

    @staticmethod
    def _name(key):
        return {"escape": "esc"}.get(str(key).lower(), str(key).lower())

    def _add(self, key, on, callback, suppress, kind="key", original=None):
        def handle():
            self._remove(handle)
        handle.names = (handle, original or callback, key)
        keys = None if key is None else {self._name(part) for part in key.split("+")}
        self.hooks[handle] = (kind, keys, on, callback, suppress)
        return handle

    def _remove(self, wanted):
        found = [h for h in self.hooks if any(wanted is n or wanted == n for n in h.names)]
        if not found:
            raise KeyError(wanted)  # wie das Original
        for h in found:
            del self.hooks[h]

    def _event(self, key, direction):
        """Regeln wie im Original (keyboard 0.13.5, _KeyboardListener.direct_callback):

        - Eine abgefangene Taste (suppress) kommt nur durch, wenn der Callback True liefert.
        - add_hotkey("esc") feuert nur, wenn GENAU Esc gedrückt ist, nicht bei gehaltenem F8.
          on_press_key("esc") feuert immer.
        """
        event = types.SimpleNamespace(name=key, event_type=direction, scan_code=hash(key))
        if direction == "down":
            self.held.add(key)
        held = set(self.held)
        if direction == "up":
            self.held.discard(key)

        def call(kind, suppress):
            for hook_kind, keys, on, callback, hook_suppress in list(self.hooks.values()):
                pressed = keys is None or (key in keys if kind == "key" else keys == held)
                if (hook_kind, hook_suppress) == (kind, suppress) and pressed and on in (direction, "both"):
                    yield bool(callback(event))

        if not all(call("key", True)):
            return False
        passes = all(list(call("hotkey", True)))
        list(call("key", False))
        list(call("hotkey", False))
        return passes

    def down(self, key):
        """Taste drücken. True = sie kommt auch in der aktiven Anwendung an."""
        return self._event(key, "down")

    def up(self, key):
        return self._event(key, "up")

    def tap(self, key):
        passes = self.down(key)
        self.up(key)
        return passes


class Clipboard:
    """Ersatz für pyperclip."""

    def __init__(self):
        self.text = ""
        self.module = types.ModuleType("pyperclip")
        self.module.PyperclipException = RuntimeError
        self.module.copy = lambda text: setattr(self, "text", text)
        self.module.paste = lambda: self.text


class Keyring:
    """Ersatz für die Windows-Anmeldeinformationsverwaltung."""

    def __init__(self):
        self.keys = {}
        errors = self.errors = types.ModuleType("keyring.errors")
        errors.KeyringError = type("KeyringError", (Exception,), {})
        errors.PasswordDeleteError = type("PasswordDeleteError", (errors.KeyringError,), {})
        errors.PasswordSetError = type("PasswordSetError", (errors.KeyringError,), {})
        errors.NoKeyringError = type("NoKeyringError", (errors.KeyringError, RuntimeError), {})
        self.module = types.ModuleType("keyring")
        self.module.errors = errors
        self.module.get_password = lambda service, user: self.keys.get((service, user))
        self.module.set_password = lambda service, user, key: self.keys.update({(service, user): key})
        self.module.delete_password = self._delete

    def _delete(self, service, user):
        if self.keys.pop((service, user), None) is None:
            raise self.errors.PasswordDeleteError(user)


class TrayIcon(pystray.Icon):
    """Tray-Icon ohne Windows. Das Menü besteht aus den echten pystray-Klassen."""

    current = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        TrayIcon.current = self

    def _nothing(self, *args, **kwargs):
        pass

    run = run_detached = stop = update_menu = notify = remove_notification = _nothing


class OverlaySpy:
    """Ersatz für die Pille: nimmt jeden Aufruf an und merkt sich alle Texte darin."""

    def __init__(self, *args, **kwargs):
        self.texts = []

    def __getattr__(self, name):
        def record(*args, **kwargs):
            self.texts += [v for v in (*args, *kwargs.values()) if isinstance(v, str)]
        return record

    def shows(self, part):
        return any(part.lower() in text.lower() for text in self.texts)


# ---- Cloud-Anbieter ----

class Request:
    def __init__(self, handler):
        self.path = handler.path.split("?")[0]
        self.headers = handler.headers
        self.body = handler.rfile.read(int(self.headers.get("Content-Length", 0)))
        # alles, was der Anbieter zu sehen bekam, samt Adresszeile
        self.raw = f"{handler.requestline}\n{self.headers}".encode() + self.body
        self.key = self.headers.get("Authorization", "").removeprefix("Bearer ")

    def json(self):
        return json.loads(self.body)

    @property
    def text(self):
        """Glättung: der zu glättende Text (letzte User-Nachricht)."""
        return self.json()["messages"][-1]["content"]

    @property
    def instructions(self):
        """Glättung: die System-Nachricht."""
        return " ".join(m["content"] for m in self.json()["messages"] if m["role"] == "system")

    def form(self):
        """Multipart-Felder als Liste (Name, Inhalt)."""
        head = f"Content-Type: {self.headers['Content-Type']}\r\n\r\n".encode()
        parts = email.message_from_bytes(head + self.body).get_payload()
        return [(p.get_param("name", header="content-disposition"), p.get_payload(decode=True)) for p in parts]


class Provider:
    """Schein-Anbieter mit den Adressen von OpenAI/Mistral. Protokolliert jede Anfrage.

    Glättet zu "Großer Anfang und Punkt."; bei der Erkennung antwortet er
    "server " + gehörte Wörter, damit sich sein Text vom lokalen unterscheidet.
    """

    def __init__(self):
        self.requests = []
        self.polish = lambda text: text[:1].upper() + text[1:] + "."  # ValueError = Antwort 500
        self.finish_reason = "stop"
        self._problem = None
        self._closing = threading.Event()
        provider = self

        class Server(http.server.ThreadingHTTPServer):
            def server_bind(self):  # ohne die langsame Namensauflösung des Originals
                socketserver.TCPServer.server_bind(self)
                self.server_name, self.server_port = self.server_address

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                provider._answer(self)

            do_POST = do_GET

            def log_message(self, *args):
                pass

        self._server = Server(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_port}/v1"
        self.thread = threading.Thread(target=self._server.serve_forever, args=(0.02,), daemon=True)
        self.thread.start()

    def fail(self, problem):
        """Ab jetzt: "server aus", "keine Antwort", "kein JSON" oder ein Statuscode wie "401"."""
        self._problem = problem
        if problem == "server aus":
            self.close()

    @property
    def chats(self):
        return [r for r in self.requests if r.path == "/v1/chat/completions"]

    @property
    def transcriptions(self):
        return [r for r in self.requests if r.path == "/v1/audio/transcriptions"]

    def _answer(self, handler):
        request = Request(handler)
        self.requests.append(request)
        if self._problem == "keine Antwort":
            self._closing.wait(120)
            return
        status, reply = 200, {}
        if self._problem and self._problem.isdigit():  # spiegelt den Key zurück, wie manche Anbieter
            status = int(self._problem)
            reply = {"error": {"message": f"Abgelehnt: {request.headers.get('Authorization')}"}}
        elif request.path == "/v1/chat/completions":
            try:
                answer = self.polish(request.text)
            except ValueError:
                status, answer = 500, None
            reply = {"choices": [{"index": 0, "finish_reason": self.finish_reason,
                                  "message": {"role": "assistant", "content": answer}}]}
        elif request.path == "/v1/audio/transcriptions":
            with wave.open(io.BytesIO(dict(request.form())["file"])) as wav:
                pcm = np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16)
                reply = {"text": "server " + listen(pcm / 32768, wav.getframerate())}
        elif request.path == "/v1/models":
            reply = {"object": "list", "data": [{"id": "testmodell", "object": "model"}]}
        else:
            status = 404
        data = b"<html>Wartungsarbeiten</html>" if self._problem == "kein JSON" else json.dumps(reply).encode()
        with contextlib.suppress(ConnectionError):  # App hat schon aufgelegt
            handler.send_response(status)
            handler.send_header("Content-Type", "application/json")
            handler.send_header("Content-Length", str(len(data)))
            handler.end_headers()
            handler.wfile.write(data)

    def close(self):
        """Server aus: danach lehnt der Rechner Verbindungen zu dieser Adresse ab."""
        if not self._closing.is_set():
            self._closing.set()
            self._server.shutdown()
            self._server.server_close()


# ---- Prüfstand ----

class Rig:
    """Startet und bedient die App so, wie ein Mensch es täte."""

    def __init__(self, monkeypatch, tmp_path):
        self._monkeypatch = monkeypatch
        self.home = tmp_path  # alles, was die App auf die Platte schreiben kann, liegt hier
        self.data = tmp_path / "AppData" / "Roaming" / "open-whisper"
        self.config_path = tmp_path / "config.json"
        self.window = ("notepad.exe", "Unbenannt")  # aktives Fenster: Programm, Titel
        self.app = None
        self.overlay = None
        self._key = "f9"
        self._servers = []
        self._threads_before = set(threading.enumerate())

        self.mic, self.clipboard, self.keyring, self.asr = Mic(), Clipboard(), Keyring(), FakeAsr()
        self.keys = Keys(self.clipboard)
        self.pasted = self.keys.pasted
        for name, module in {
            "sounddevice": self.mic.module, "keyboard": self.keys.module, "pyperclip": self.clipboard.module,
            "keyring": self.keyring.module, "keyring.errors": self.keyring.errors,
        }.items():
            monkeypatch.setitem(sys.modules, name, module)
        model = TextResultsAsrAdapter(self.asr, no_resampling)
        for module in (onnx_asr, onnx_asr.loader):
            monkeypatch.setattr(module, "load_model", lambda *a, **k: model)
            monkeypatch.setattr(module, "load_vad", lambda *a, **k: VadAdapter(FakeVad(), lambda rate: no_resampling))
        monkeypatch.setattr(onnxruntime, "get_available_providers", lambda: ["CPUExecutionProvider"])
        monkeypatch.setattr(pystray, "Icon", TrayIcon)

    # -- Einstellungen --

    def config(self, **changes):
        """Ändert die (kopierte) config.json."""
        self._update(self.config_path, changes)

    def settings(self, **changes):
        """Ändert settings.json, so wie es das Einstellungsfenster tun wird."""
        self._update(self.data / "settings.json", changes)

    @staticmethod
    def _update(path, changes):
        path.parent.mkdir(parents=True, exist_ok=True)
        old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        path.write_text(json.dumps({**old, **changes}, ensure_ascii=False), encoding="utf-8")

    def provider(self, name, key):
        """Startet einen Schein-Anbieter und trägt Adresse und Key ein (key=None: kein Key)."""
        server = Provider()
        self._servers.append(server)
        self._threads_before.add(server.thread)
        urls = {}
        if (self.data / "settings.json").exists():
            urls = json.loads((self.data / "settings.json").read_text(encoding="utf-8")).get("provider_urls", {})
        self.settings(provider_urls={**urls, name: server.url})
        self.set_key(name, key)
        return server

    def set_key(self, name, key):
        """Speichert, ersetzt oder löscht (None) den Key eines Anbieters."""
        self.keyring.keys["open-whisper", name] = key

    # -- Bedienung --

    def start(self):
        """Startet die App wie in einem neuen Prozess: Module frisch laden, dann App.run()."""
        drop_app_modules()
        patch = self._monkeypatch.setattr
        patch(tempfile, "tempdir", os.environ["TEMP"])  # erst hier, pytest braucht selbst Temp-Dateien
        patch(importlib.import_module("flow.config"), "CONFIG_PATH", self.config_path)
        shortcuts = importlib.import_module("flow.shortcuts")
        patch(shortcuts, "create_desktop_shortcut", lambda: False)
        patch(shortcuts, "create_startmenu_shortcut", lambda: False)
        if importlib.util.find_spec("flow.context"):  # kommt erst mit Thread C
            patch(importlib.import_module("flow.context"), "active_window", lambda: self.window)
        module = importlib.import_module("app")
        patch(module, "Overlay", OverlaySpy)
        self.app = module.App()
        self.overlay = self.app.overlay
        self.app.run()  # mainloop() kehrt sofort zurück, wait() übernimmt

    def wait(self, condition, what, timeout=30):
        """Lässt die Oberfläche laufen, bis condition() gilt; sonst scheitert der Test."""
        deadline = time.monotonic() + timeout
        while not condition():
            if time.monotonic() >= deadline:
                raise AssertionError(f"{what} (Zustand: {self.app.state}, Overlay: {self.overlay.texts[-3:]})")
            self.app.root.update()
            time.sleep(0.005)

    def pass_time(self, seconds):
        """Lässt die Oberfläche eine Weile laufen."""
        end = time.monotonic() + seconds
        self.wait(lambda: time.monotonic() >= end, "")

    def begin(self, key="f9"):
        """Aufnahme starten, nach 1 s Ruhe (der Vorlauf enthält sonst noch das letzte Wort)."""
        self._key = key
        self.silence(1)
        self.keys.down(key)
        if key == "f9":
            self.keys.up(key)
        self.wait(lambda: self.app.state == "recording", "Aufnahme startet nicht", timeout=5)

    def feed(self, audio):
        """Ton einspeisen; die Oberfläche kommt alle 5 s Ton zum Zug."""
        size = 5 * self.mic.rate
        for i in range(0, len(audio), size):
            self.mic.feed(audio[i : i + size])
            self.app.root.update()

    def say(self, text):
        self.feed(speak(text, self.mic.rate))

    def silence(self, seconds):
        self.feed(np.zeros(int(seconds * self.mic.rate), dtype=np.float32))

    def finish(self, timeout=30):
        """Aufnahme beenden (F9 erneut drücken bzw. F8 loslassen) und auf Leerlauf warten."""
        if self.app.state == "recording":
            if self._key == "f9":
                self.keys.tap("f9")
            else:
                self.keys.up("f8")
            self.wait(lambda: self.app.state != "recording", "Aufnahme endet nicht", timeout=5)
        self.wait(lambda: self.app.state == "idle", "App hängt nach dem Diktat fest", timeout)

    def dictate(self, text, key="f9", timeout=30):
        """Ein ganzes Diktat. Ergebnis: Liste der dabei eingefügten Texte."""
        before = len(self.pasted)
        self.begin(key)
        self.say(text)
        self.finish(timeout)
        return self.pasted[before:]

    def click_tray(self, part):
        """Klickt den Tray-Eintrag, dessen Name part enthält."""
        icon, labels = TrayIcon.current, []
        items = list(icon.menu.items)
        for item in items:
            items += item.submenu.items if item.submenu else ()
            labels.append(str(item.text))
            if part in labels[-1].lower() and item.visible and item.enabled:
                item(icon)
                return
        raise AssertionError(f"Kein Tray-Eintrag mit '{part}', vorhanden: {labels}")

    def files_containing(self, text):
        """Alle Dateien in APPDATA, TEMP und config.json, in denen text vorkommt."""
        return [p for p in self.home.rglob("*") if p.is_file() and text.encode() in p.read_bytes()]

    # -- Ende --

    _tcl_interpreters = []  # nie freigeben: Tcl stürzt ab, wenn das ein fremder Thread erledigt

    def close(self):
        """Beendet Server und App."""
        for server in self._servers:
            server.close()
        self.quit()

    def quit(self):
        """Beendet die App und wartet, bis keine Hintergrundarbeit mehr läuft."""
        for thread in set(threading.enumerate()) - self._threads_before:
            thread.join(timeout=5)
        if self.app:
            self._tcl_interpreters.append(self.app.root.tk)
            self.app.quit()
            self.app = None


def drop_app_modules():
    return {n: sys.modules.pop(n) for n in list(sys.modules) if n == "app" or n.split(".")[0] == "flow"}


def project_files():
    """Dateien im Projektordner mit Änderungszeit, ohne Zwischenspeicher und Umgebungen."""
    found = {}
    for folder, subfolders, names in os.walk(REPO):
        subfolders[:] = [n for n in subfolders if not n.startswith(".") and n not in ("__pycache__", "testdata")]
        found.update({p: p.stat().st_mtime_ns for n in names if (p := Path(folder, n)).name != "app.log"})
    return found


@pytest.fixture
def rig(isolated):
    return isolated


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """Gilt für jeden Test: eigene Ordner, frische Module, kein Netz, keine Programmstarts."""
    roaming, local, temp = (tmp_path / "AppData" / name for name in ("Roaming", "Local", "Temp"))
    for name, path in {"APPDATA": roaming, "LOCALAPPDATA": local, "USERPROFILE": tmp_path,
                       "TEMP": temp, "TMP": temp}.items():
        path.mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv(name, str(path))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")

    # Netz: nur der eigene Rechner. Versuche nach draußen werden gemerkt und am Ende gemeldet,
    # auch wenn die App den Fehler verschluckt.
    blocked = []

    def local_only(real, host_of):
        def guarded(*args, **kwargs):
            host = host_of(*args)
            host = host.decode() if isinstance(host, bytes) else host
            if host not in ("127.0.0.1", "::1", "localhost", None, ""):
                blocked.append(host)
                raise OSError(f"Netz ist im Test gesperrt: {host}")
            return real(*args, **kwargs)
        return guarded

    for name in ("connect", "connect_ex"):
        real = getattr(socket.socket, name)
        monkeypatch.setattr(socket.socket, name, local_only(real, lambda _sock, address: address[0]))
    monkeypatch.setattr(socket, "getaddrinfo", local_only(socket.getaddrinfo, lambda host, *_: host))
    proactor = asyncio.windows_events.IocpProactor  # asyncio verbindet sich an socket.connect vorbei
    monkeypatch.setattr(proactor, "connect", local_only(proactor.connect, lambda _self, _sock, address: address[0]))

    def no_programs(*args, **kwargs):
        raise AssertionError(f"Tests dürfen keine Programme starten: {args}")

    monkeypatch.setattr(subprocess, "Popen", no_programs)
    monkeypatch.setattr(tk.Tk, "mainloop", lambda self, n=0: None)

    modules, files = drop_app_modules(), project_files()
    rig = Rig(monkeypatch, tmp_path)
    rig.config_path.write_bytes((REPO / "config.json").read_bytes())
    rig.settings(polish=False)  # Tests, die Glättung brauchen, schalten sie ein

    yield rig

    rig.close()
    drop_app_modules()
    sys.modules.update(modules)
    assert not blocked, f"Verbindungsversuche ins Internet: {blocked}"
    changed = [path.name for path, _ in files.items() ^ project_files().items()]
    assert not changed, f"Die App hat in den Projektordner geschrieben: {changed}"


# test_recorder.py importiert flow.recorder schon beim Einsammeln: auch dort kein echtes Gerät
sys.modules.setdefault("sounddevice", Mic().module)
