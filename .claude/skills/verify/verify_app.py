"""Die echte App prüfen, ohne Mikrofon, ohne Bildschirm und ohne den Rechner zu stören.

    verify_app.py overlay AUSGABE            Pille in jedem Zustand als PNG
    verify_app.py diktat  AUSGABE [--modell NAME]
                                             F8/F9 -> Aufnahme -> Modell -> Einfügen
    verify_app.py start   AUSGABE            app.py unverändert als Prozess starten
    verify_app.py einstellungen AUSGABE      Einstellungsfenster öffnen und bedienen, Bilder je Bereich

Alles läuft auf einem eigenen, unsichtbaren Windows-Desktop: Fenster, Tastatur-Hook und
Tray-Icon der App sind dort vom sichtbaren Desktop getrennt. Die Zwischenablage ist es
nicht (sie gilt für die ganze Sitzung), deshalb ersetzt "diktat" sie durch eine Attrappe.
"""

import argparse
import ctypes
import http.server
import json
import logging
import os
import queue
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

DESKTOP = "ow-verify"
MODEL_TIMEOUT = 900  # s: reicht auch für den ersten Download

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


# ---- unsichtbarer Desktop ----


class STARTUPINFO(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD), ("lpReserved2", ctypes.c_void_p),
        ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE),
    ]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
                ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD)]


user32.CreateDesktopW.restype = wintypes.HANDLE
user32.CreateDesktopW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p,
                                  wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
user32.GetThreadDesktop.restype = wintypes.HANDLE
user32.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                             wintypes.DWORD, ctypes.c_void_p]
kernel32.GetStdHandle.restype = wintypes.HANDLE
kernel32.SetHandleInformation.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD]
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]


def current_desktop():
    name = ctypes.create_unicode_buffer(256)
    user32.GetUserObjectInformationW(
        user32.GetThreadDesktop(kernel32.GetCurrentThreadId()), 2, name, 512, None)
    return name.value


def create_desktop():
    handle = user32.CreateDesktopW(DESKTOP, None, None, 0, 0x10000000, None)  # GENERIC_ALL
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    return handle


def spawn(*args):
    """Startet Python mit diesen Argumenten auf dem unsichtbaren Desktop."""
    si = STARTUPINFO(cb=ctypes.sizeof(STARTUPINFO), lpDesktop=f"WinSta0\\{DESKTOP}", dwFlags=0x100)
    for field, std in (("hStdInput", -10), ("hStdOutput", -11), ("hStdError", -12)):
        handle = kernel32.GetStdHandle(std)
        kernel32.SetHandleInformation(handle, 1, 1)  # vererbbar, damit die Ausgabe hier ankommt
        setattr(si, field, handle)
    pi = PROCESS_INFORMATION()
    cmd = ctypes.create_unicode_buffer(subprocess.list2cmdline([sys.executable, *map(str, args)]))
    if not kernel32.CreateProcessW(None, cmd, None, None, True, 0x08000000, None, str(ROOT),
                                   ctypes.byref(si), ctypes.byref(pi)):
        raise ctypes.WinError(ctypes.get_last_error())
    return pi


def wait_exit(pi, seconds):
    """Exit-Code, oder None falls der Prozess nach `seconds` noch läuft."""
    if kernel32.WaitForSingleObject(pi.hProcess, int(seconds * 1000)) != 0:
        return None
    code = wintypes.DWORD()
    kernel32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code))
    return code.value


def stop(pi):
    """Beendet einen von spawn() gestarteten Prozess, falls er noch läuft."""
    kernel32.TerminateProcess(pi.hProcess, 1)
    kernel32.WaitForSingleObject(pi.hProcess, 5000)


def isolate(profile):
    """Einstellungen, Verlauf und Keys des Nutzers für alle Kindprozesse unerreichbar machen."""
    os.environ["APPDATA"] = os.environ["LOCALAPPDATA"] = str(profile)
    os.environ["PYTHON_KEYRING_BACKEND"] = "keyring.backends.null.Keyring"
    for name in [n for n in os.environ if n.upper().endswith("_API_KEY")]:
        del os.environ[name]


# ---- Bilder ----


def capture(ov, path):
    """Aktuelles Bild der Pille samt Transparenz speichern.

    Auf dem unsichtbaren Desktop lässt sich ein Fenster mit Transparenz je Pixel nicht abfotografieren.
    Gespeichert wird deshalb genau das Bild, das die Pille an Windows übergibt; dass das Fenster
    wirklich offen ist, wird bei Windows nachgefragt. Das Ersatzfenster wird echt fotografiert.
    """
    from PIL import ImageGrab
    from flow.overlay import PILL_BG, TkWindow

    if isinstance(ov.win, TkWindow):
        ov.win.top.update_idletasks()
        img = ImageGrab.grab(window=int(ov.win.top.wm_frame(), 16)).convert("RGBA")
        img.putdata([(0, 0, 0, 0) if p[:3] == TkWindow.KEY else p for p in img.get_flattened_data()])
    elif ov.win.visible:
        present, seen = ov.win.present, []
        ov.win.present = lambda img, *place: (seen.append(img), present(img, *place))
        try:
            ov._tick()
            img = seen[-1] if seen else None
        finally:
            del ov.win.present
    else:
        img = None
    if not is_open(ov) or img is None or not any(p[:3] == PILL_BG for p in img.get_flattened_data()):
        raise RuntimeError(f"{path.name}: keine Pille im Bild")
    img.save(path)
    return img


def handle_of(ov):
    from flow.overlay import TkWindow

    return int(ov.win.top.wm_frame(), 16) if isinstance(ov.win, TkWindow) else ov.win.hwnd


def is_open(ov):
    return bool(user32.IsWindowVisible(wintypes.HWND(handle_of(ov))))


def pill_box(ov):
    """Lage der Pille in echten Pixeln, ohne den Rand für den Schatten."""
    from flow.overlay import SHADOW

    rect = wintypes.RECT()
    with ov.win.real_pixels():
        user32.GetWindowRect(wintypes.HWND(handle_of(ov)), ctypes.byref(rect))
    pad = round(SHADOW * ov._scale)
    return rect.left + pad, rect.top + pad, rect.right - pad, rect.bottom - pad


# ---- Unterbefehl overlay ----


def run_overlay(out):
    import tkinter as tk

    from PIL import Image
    from flow import overlay
    from flow.overlay import SHADOW, UNTOUCHABLE, Overlay

    root = tk.Tk()
    root.withdraw()
    ov = Overlay(root)
    failed = []

    def check(ok, label):
        if not ok:
            failed.append(label)
        return "" if ok else f"  FEHLER: {label}"

    def run(seconds, level=None):
        """Lässt die Oberfläche laufen; level speist wie die App alle 50 ms einen Pegel ein."""
        end, due, n = time.monotonic() + seconds, 0.0, 0
        while time.monotonic() < end:
            if level is not None and time.monotonic() >= due:
                n, due = n + 1, time.monotonic() + 0.05
                ov.set_level(level * (0.2 + n % 12 / 12))
            root.update()
            time.sleep(0.005)

    def record(elapsed=0.0):
        ov.max_seconds = 1200
        ov.show_recording()
        ov._rec_started -= elapsed

    def warned():
        record(1140)
        ov.flash("Noch 1 Minute bis zum Zeitlimit", "busy", 200)

    hint = "– Aufnahme gesichert, im Tray „erneut versuchen“ wählen"
    states = {  # Name: (anzeigen, Pegel, Sekunden bis zum Bild)
        "aufnahme_beginn": (record, 0.0, 0.5),
        "aufnahme_sprache": (lambda: record(65), 0.08, 1.7),
        "nach_warnung": (warned, 0.08, 1.7),  # Meldung ist vorbei, die Aufnahme muss wieder da sein
        "transkribiere": (lambda: ov.show_busy("Transkribiere"), None, 0.5),
        "eingefuegt": (lambda: ov.show("Eingefügt", "ok"), None, 0.5),
        "nichts_erkannt": (lambda: ov.show("Nichts erkannt", "info"), None, 0.5),
        "beschaeftigt": (lambda: ov.show("Noch beschäftigt – gleich nochmal drücken", "busy"), None, 0.5),
        "fehler": (lambda: ov.show(f"Fehler: Modell nicht geladen {hint}", "error"), None, 0.5),
        "fehler_ueberlang": (lambda: ov.show("Fehler: " + "sehr lange Meldung " * 25 + hint, "error"), None, 0.5),
    }
    screen, update_window = overlay._screen, overlay.user32.UpdateLayeredWindow
    sheets = []
    for percent in (100, 125, 150, 200, "ersatz"):
        spare = percent == "ersatz"  # Windows lehnt die Transparenz ab: Das Ersatzfenster muss einspringen
        scale = 1.0 if spare else percent / 100
        overlay._screen = lambda *_args, scale=scale: (scale, *screen()[1:])
        if spare:
            logging.disable()  # die Meldung dazu ist hier gewollt
            overlay.user32.UpdateLayeredWindow = lambda *_args: 0
        print(f"--- {'Ersatzfenster' if spare else f'{percent} %'}")
        images = []
        for name, (show, level, seconds) in states.items():
            show()
            run(seconds, level)
            images.append(capture(ov, out / f"overlay_{percent}_{name}.png"))
            left, top, right, bottom = pill_box(ov)
            x1, y1, x2, y2 = screen()[1]
            style = user32.GetWindowLongW(wintypes.HWND(handle_of(ov)), -20)
            notes = (check(x1 <= left and right <= x2 and y1 <= top and bottom <= y2, f"{name} ragt aus dem Bild")
                     + check(style & UNTOUCHABLE == UNTOUCHABLE, f"{name} nimmt Klicks oder Fokus an")
                     + check((ov.win is not ov._layered) == spare, f"{name} im falschen Fenster")
                     + check(name != "nach_warnung" or ov._shown == overlay.RECORD, "nach der Warnung keine Aufnahme"))
            print(f"{name:18} {right - left}x{bottom - top} px, Position {left},{top}{notes}")
        ov.hide()
        run(0.5)
        print(f"{'nach hide()':18} {'ausgeblendet' if not is_open(ov) else ''}"
              f"{check(not is_open(ov), 'Pille bleibt sichtbar')}")

        gap, pad = round(12 * scale), round(SHADOW * scale)
        width = max(i.width for i in images)
        sheet = Image.new("RGB", (2 * width, sum(i.height - 2 * pad + gap for i in images) + 2 * pad), "#ffffff")
        sheet.paste("#101114", (width, 0, 2 * width, sheet.height))
        y = 0
        for img in images:
            for x in (0, width):
                sheet.paste(img, (x, y), img)
            y += img.height - 2 * pad + gap
        sheet.save(out / f"overlay_alle_{percent}.png")
        sheets.append(sheet)
    overlay._screen, overlay.user32.UpdateLayeredWindow = screen, update_window
    # Kanten: Anfang des Bogens bei 100 %, vierfach vergrößert
    sheets[0].crop((0, 0, 360, 190)).resize((1440, 760), Image.Resampling.NEAREST).save(out / "overlay_kanten.png")
    print(f"Bilder: {out}")
    print(f"FEHLER: {', '.join(failed)}" if failed else "OK: alle Zustände wie erwartet")
    return 1 if failed else 0


# ---- Unterbefehl diktat ----


class FakeMic(threading.Thread):
    """Speist wie ein Mikrofon dauernd 50-ms-Blöcke in Echtzeit ein (Stille oder ein WAV)."""

    def __init__(self, recorder, rate):
        super().__init__(daemon=True)
        self.rec, self.rate, self.block = recorder, rate, rate // 20
        self.todo = queue.Queue()

    def run(self):
        import numpy as np

        silence = np.zeros((self.block, 2), dtype=np.float32)
        due = time.monotonic()
        while True:
            chunk = silence if self.todo.empty() else self.todo.get()
            self.rec._callback(chunk, len(chunk), None, None)
            due += 0.05
            time.sleep(max(0.0, due - time.monotonic()))

    def play(self, audio):
        import numpy as np

        stereo = np.repeat(audio[:, None], 2, axis=1)
        for i in range(0, len(stereo), self.block):
            self.todo.put(stereo[i:i + self.block])
        while not self.todo.empty():
            time.sleep(0.05)
        time.sleep(0.3)


def run_diktat(out, model):
    import keyboard
    import numpy as np
    import pyperclip

    import app as app_module
    import test_pipeline as tp
    from flow.recorder import Recorder

    wav = Path(os.environ["APPDATA"]) / "sprache.wav"  # Wegwerf-Profil, main() löscht es
    tp.make_tts_wav(wav)
    speech, rate = tp.wav_to_float(wav)

    # Attrappen nur an den Rändern zu Windows; alles dazwischen ist der echte Code
    pasted, clip = [], {"text": "ALTER INHALT"}

    def fake_send(keys, *_args, **_kw):
        if keys != "ctrl+v":
            raise AssertionError(f"unerwartete Tasten: {keys}")
        pasted.append(clip["text"])

    keyboard.send = fake_send
    keyboard.write = lambda text, **_kw: pasted.append(text)
    pyperclip.copy = lambda text: clip.update(text=text)
    pyperclip.paste = lambda: clip["text"]

    def fake_open(rec):
        rec.capture_rate = rate
        rec._configure_frames()

    Recorder.open = fake_open
    Recorder._ensure_stream = lambda rec: None

    cfg = app_module.load_config()
    cfg["shortcuts_prompted"] = True  # nie Verknüpfungen anlegen
    cfg["hotkey_ptt"] = cfg["hotkey_ptt"] or "f8"  # Schritt 1 schaltet sie im Klon ab
    cfg["hotkey_toggle"] = cfg["hotkey_toggle"] or "f9"
    if model:
        cfg["model"] = model
    app_module.load_config = lambda: cfg
    app = app_module.App()
    app.tray.start = lambda: None  # Tray braucht die Taskleiste, die gibt es hier nicht

    pill = []

    def spy(name):
        real = getattr(app.overlay, name)

        def wrapped(*args):
            pill.append(args[0] if args else "Aufnahme")
            real(*args)

        setattr(app.overlay, name, wrapped)

    for name in ("show_recording", "show_busy", "flash"):
        spy(name)

    def key(name, kind):
        """Tastendruck durch den echten, von der App registrierten Tastatur-Hook schicken."""
        code = keyboard.key_to_scan_codes(name)[0]
        keyboard._listener.direct_callback(keyboard.KeyboardEvent(kind, code, name=name))

    def snap(name):
        done = threading.Event()
        app.ui(lambda: (capture(app.overlay, out / f"diktat_{name}.png"), done.set()))
        done.wait(5)

    def wait_for(cond, seconds):
        end = time.monotonic() + seconds
        while not cond() and time.monotonic() < end:
            time.sleep(0.05)
        return cond()

    mic = FakeMic(app.recorder, rate)
    ptt, toggle = cfg["hotkey_ptt"], cfg["hotkey_toggle"]
    failures = []

    def case(name, audio, hold, expect_text, expect_pill):
        pasted.clear()
        pill.clear()
        key(ptt if hold else toggle, "down")
        if not hold:
            key(toggle, "up")
        if not wait_for(lambda: app.state == "recording", 5):
            failures.append(name)
            print(f"\n[FEHLER] {name}: Taste startet keine Aufnahme (Zustand {app.state!r})")
            return
        if len(audio):  # sonst nur antippen: play() und snap() dauern länger als ein Antippen
            half = len(audio) // 2
            mic.play(audio[:half])
            snap(f"{name}_aufnahme")
            mic.play(audio[half:])
        if hold:
            key(ptt, "up")
        else:
            key(toggle, "down")
            key(toggle, "up")
        finished = wait_for(lambda: app.state == "idle", 60 if expect_text else 15)
        snap(f"{name}_ergebnis")
        text = pasted[0] if pasted else ""
        hits = sum(k in text.lower() for k in tp.KEYWORDS)
        ok = (len(pasted) == 1 and hits >= 2) if expect_text else not pasted
        ok = ok and finished and expect_pill in pill[-1] and clip["text"] == "ALTER INHALT"
        if not ok:
            failures.append(name)
        print(f"\n[{'OK' if ok else 'FEHLER'}] {name}")
        print(f"    Pille:     {' -> '.join(pill)}")
        if not finished:
            print(f"    App hängt im Zustand {app.state!r}, siehe diktat.log")
        print(f"    Eingefügt: {pasted if pasted else 'nichts'}")
        print(f"    Zwischenablage danach: {clip['text']!r}", flush=True)

    def drive():
        try:
            mic.start()
            if not wait_for(app.transcriber.ready.is_set, MODEL_TIMEOUT):
                raise TimeoutError("Modell nicht rechtzeitig bereit")
            time.sleep(1.0)  # Statusmeldung durch die UI-Queue, Pre-Roll gefüllt
            print(f"Status:   {app.status_text}")
            print(f"Pille:    {' -> '.join(pill)}")
            if app.transcriber.model is None:
                case("modell_fehlt", speech, True, False, "Fehler: Modell nicht geladen")
            else:
                case("f8_halten", speech, True, True, "Eingefügt")
                case("f9_umschalten", speech, False, True, "Eingefügt")
                case("stille", np.zeros(rate * 2, dtype=np.float32), True, False, "Nichts erkannt")
                case("nur_angetippt", np.zeros(0, dtype=np.float32), True, False, "Zu kurz")
        except Exception as exc:  # sonst liefe die App ohne Treiber endlos weiter
            failures.append(repr(exc))
            print(f"FEHLER im Ablauf: {exc!r}")
        app.ui(app.quit)

    logging.basicConfig(filename=out / "diktat.log", filemode="w", encoding="utf-8", level=logging.INFO)
    threading.Thread(target=drive, daemon=True).start()
    app.run()
    print(f"\n{'FEHLER: ' + ', '.join(failures) if failures else 'OK: alle Fälle wie erwartet'}")
    return 1 if failures else 0


# ---- Unterbefehl einstellungen ----


class FakeProvider(http.server.ThreadingHTTPServer):
    """Anbieter auf diesem Rechner. Kennt nur einen Key und merkt sich, was er zu sehen bekam."""

    KEY = "test-key-richtig"

    def __init__(self, models=("testmodell-gross", "testmodell-klein", "testmodell-mittel"), open_list=False):
        """open_list: Die Modell-Liste kommt auch ohne gültigen Key, wie bei OpenRouter."""
        self.seen, self.models, self.open_list = [], models, open_list
        self.go = threading.Event()  # solange nicht gesetzt, wartet jede Antwort
        self.go.set()
        super().__init__(("127.0.0.1", 0), FakeProviderAnswers)
        self.url = f"http://127.0.0.1:{self.server_port}/v1"
        threading.Thread(target=self.serve_forever, daemon=True).start()


class FakeProviderAnswers(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        key = self.headers.get("Authorization", "").removeprefix("Bearer ")
        self.server.seen.append(key)
        self.server.go.wait(10)
        listing = self.path.endswith("/models")
        if key != self.server.KEY and not (listing and self.server.open_list):
            status, reply = 401, {"error": {"message": f"Incorrect API key provided: {key}"}}
        elif listing:
            status, reply = 200, {"data": [m if isinstance(m, dict) else {"id": m} for m in self.server.models]}
        else:
            text = json.loads(body)["messages"][-1]["content"]
            status, reply = 200, {"choices": [{"finish_reason": "stop", "message": {"content": text}}]}
        data = json.dumps(reply).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_POST = do_GET

    def log_message(self, *_args):
        pass


def run_einstellungen(out):
    import customtkinter as ctk
    import keyboard
    import keyring
    import numpy as np
    import pyperclip
    from keyring.backend import KeyringBackend
    from PIL import ImageGrab

    import app as app_module
    from flow import config, injector, overlay, providers
    from flow import recorder as recorder_module
    from testdata.openrouter import model_list

    logging.basicConfig(filename=out / "einstellungen.log", filemode="w", encoding="utf-8", level=logging.INFO)

    class MemoryKeyring(KeyringBackend):
        priority = 1
        keys = {}

        def get_password(self, service, user):
            return self.keys.get((service, user))

        def set_password(self, service, user, password):
            self.keys[service, user] = password

        def delete_password(self, service, user):
            del self.keys[service, user]

    keyring.set_keyring(MemoryKeyring())

    # Attrappen nur an den Rändern zu Windows: Mikrofon, Zwischenablage, Tastendruck in fremde Fenster, Modell
    clip = {"text": "ALTER INHALT"}
    pyperclip.copy = injector.pyperclip.copy = lambda text: clip.update(text=text)
    pyperclip.paste = injector.pyperclip.paste = lambda: clip["text"]
    names = ("Mikrofon (USB Audio)", "Headset (Bluetooth)",
             "Mikrofonarray am Bildschirm im Besprechungsraum mit Geräuschunterdrückung und Echo-Filter (USB Audio)")
    recorder_module.sd.query_hostapis = lambda *_args: [{"name": "Windows WASAPI"}]
    recorder_module.sd.query_devices = lambda *_args: [
        {"index": i, "name": name, "hostapi": 0, "max_input_channels": 1} for i, name in enumerate(names)]
    recorder_module.Recorder.open = recorder_module.Recorder._ensure_stream = lambda rec: None

    server = FakeProvider()
    # Erfundene Namen, dazu die echte Vorgabe. Mistral liegt für diesen Lauf auf diesem Rechner
    kinds = ("klein", "mittel", "gross", "code", "denker", "turbo")
    mistral = providers.PROVIDERS["mistral"]
    many = FakeProvider([mistral.model, *(f"beispiel-{kind}-{n}" for kind in kinds for n in range(2506, 2510))])
    providers.PROVIDERS["mistral"] = mistral._replace(url=many.url)
    router = FakeProvider(model_list(), open_list=True)  # Form, Zahl und Größe wie bei OpenRouter
    providers.PROVIDERS["openrouter"] = providers.PROVIDERS["openrouter"]._replace(url=router.url)
    settings_file = config.data_dir() / "settings.json"
    config.write_json(settings_file, {
        "shortcuts_prompted": True, "input_device": None, "hotkey_ptt": "f8", "hotkey_toggle": "f9",
        "dictionary": [{"write": "Logikfusion", "heard": ["logik fusion"]},
                       {"write": "Dr. Müller", "heard": ["doktor müller"]}],
        "snippets": [{"trigger": "meine signatur", "text": "Viele Grüße\nMax Mustermann\nTel. 030 1234567"}]})

    app = app_module.App()
    app.tray.start = lambda: None  # Tray braucht die Taskleiste, die gibt es hier nicht
    app.transcriber.load_async = lambda: None  # das echte Modell prüft "diktat"
    app.transcriber.ready.set()
    app.transcriber.transcribe = lambda _audio: "Diktat ins Fenster"
    app.root.mainloop = lambda: None  # stattdessen run() unten
    pill = []
    flash = app.overlay.flash
    app.overlay.flash = lambda text, *rest: (pill.append(text), flash(text, *rest))
    # Strg+V kommt hier nicht über Windows (das träfe den sichtbaren Desktop), sondern direkt an das Feld mit Fokus
    app.root.tk.createcommand("::tk::GetSelection", lambda *_args: clip["text"])
    keyboard.send = lambda _keys: app.ui(lambda: app.root.focus_get().event_generate("<<Paste>>"))

    failures = []

    def check(label, ok, detail=""):
        print(f"[{'OK' if ok else 'FEHLER'}] {label}{f': {detail}' if detail else ''}", flush=True)
        if not ok:
            failures.append(label)

    def run(until=lambda: False, seconds=10.0):
        end = time.monotonic() + seconds
        while not until() and time.monotonic() < end:
            app.root.update()
            time.sleep(0.005)
        return until()

    def tray_click(part):
        """Wie pystray: aus einem anderen Thread."""
        item = next(i for i in app.tray.icon.menu.items if part in str(i.text))
        threading.Thread(target=item, args=(app.tray.icon,)).start()

    def key(name, kind):
        """Durch den echten Hook der App; nur was er durchlässt, kommt beim Fenster an."""
        code = keyboard.key_to_scan_codes(name)[0]
        passes = keyboard._listener.direct_callback(keyboard.KeyboardEvent(kind, code, name=name))
        if passes:
            tk_name = {"esc": "Escape", "down": "Down", "up": "Up"}.get(name, name.upper())
            (app.root.focus_get() or window.win).event_generate(f"<Key{'Press' if kind == 'down' else 'Release'}-{tk_name}>")
        return passes

    def tap(name):
        passes = key(name, "down")
        run(seconds=0.1)
        key(name, "up")
        run(seconds=0.1)
        return passes

    def click(text):
        """Drückt den sichtbaren Knopf mit dieser Beschriftung."""
        run(seconds=0.1)
        found, todo = [], [window.win]
        while todo:
            widget = todo.pop()
            todo += widget.winfo_children()
            if isinstance(widget, ctk.CTkButton) and widget.cget("text") == text and widget.winfo_viewable():
                found.append(widget)
        if len(found) != 1:
            raise RuntimeError(f"{len(found)} Knöpfe mit der Beschriftung {text!r}")
        found[0].invoke()

    def shot(name):
        run(seconds=0.35)
        hwnd = int(window.win.wm_frame(), 16)
        img = ImageGrab.grab(window=hwnd).convert("RGB")
        if overlay.PILL_BG not in {color for _count, color in img.getcolors(1 << 24)}:
            raise RuntimeError(f"{name}: kein Fenster im Bild")
        img.save(out / f"einstellungen_{name}.png")

    def status():
        return window.status.cget("text")

    def click_field(box, x=None):
        """Klick auf den Pfeil eines Auswahlfelds, mit x auf die Stelle davor."""
        run(seconds=0.1)
        box._field.event_generate("<Button-1>", x=x or box.winfo_width() - 12, y=12)
        run(seconds=0.1)

    def list_text(box):
        canvas = box._list
        return "\n".join(canvas.itemcget(i, "text") for i in canvas.find_all() if canvas.type(i) == "text")

    def fits_field(box):
        """Liegt die offene Liste genau am Feld, ganz im Fenster und über allem anderen?"""
        panel, win = box._list, window.win
        top, bottom = panel.winfo_rooty(), panel.winfo_rooty() + panel.winfo_height()
        touches = bottom == box.winfo_rooty() if box._up else top == box.winfo_rooty() + box.winfo_height()
        flush = (panel.winfo_rootx(), panel.winfo_width()) == (box.winfo_rootx(), box.winfo_width())
        return (box.is_open and touches and flush
                and win.winfo_rooty() <= top and bottom <= win.winfo_rooty() + win.winfo_height()
                and win.winfo_containing(panel.winfo_rootx() + 20, top + 20) is panel)

    def slowest_call(seconds):
        """So lange wartet währenddessen ein Aufruf aus einem anderen Thread auf die Oberfläche (App.ui)."""
        waits, end = [], time.monotonic() + seconds

        def ask():
            while time.monotonic() < end:
                asked = time.monotonic()
                app.ui(lambda asked=asked: waits.append(time.monotonic() - asked))
                time.sleep(0.02)

        threading.Thread(target=ask).start()
        run(seconds=seconds + 0.2)
        return max(waits)

    def answers_fit(*texts):
        """Stehen genau diese Knöpfe von links nach rechts neben der Rückfrage, ohne Überlappung?"""
        left = window.status.winfo_rootx() + window.status.winfo_reqwidth()
        buttons = sorted(window._answers, key=lambda button: button.winfo_rootx())
        right = buttons[-1].winfo_rootx() + buttons[-1].winfo_width()
        return ([b.cget("text") for b in buttons] == list(texts) and left <= buttons[0].winfo_rootx()
                and right <= window.win.winfo_rootx() + window.win.winfo_width())

    app.run()
    started = time.monotonic()
    tray_click("Einstellungen")
    opened = run(lambda: app.settings and app.settings.visible)
    check("öffnet sich über das Tray", opened, f"nach {time.monotonic() - started:.1f} s")
    window = app.settings
    handle = window.win.winfo_id()
    tray_click("Einstellungen")
    run(seconds=0.5)
    windows = [w for w in app.root.winfo_children() if isinstance(w, ctk.CTkToplevel)]
    check("zweites Öffnen holt dasselbe Fenster", len(windows) == 1 and window.win.winfo_id() == handle and window.visible)

    # Diktate für den Verlauf, eins davon gescheitert
    second = np.full(16000, 0.1, dtype=np.float32)
    for text in ("Das Angebot geht morgen früh an den Kunden.", "Termin am Donnerstag um 14 Uhr bestätigt."):
        entry = app.history.add(second, 16000, keep=True)
        app.history.recognized(entry, text, text, keep=True)
        app.history.done(entry)
    app.history.add(second, 16000, keep=True)
    window.show_history()
    for page in window._pages:
        window.show_page(page)
        shot(page)
    window.show_page("erkennung")
    window._asr.set("mistral")
    shot("erkennung_mistral")
    window._asr.set("local")

    # Auswahllisten, bedient mit Klicks und Tasten
    window.show_page("glaettung")
    run(seconds=0.3)
    model = window.model_box
    check("Öffnen des Fensters fragt keinen Anbieter", many.seen == [])
    click_field(window.provider_box)
    check("Anbieter: Liste liegt am Feld", fits_field(window.provider_box),
          list_text(window.provider_box).replace("\n", ", "))
    shot("liste_anbieter")
    tap("esc")
    check("Esc schließt nur die Liste", not window.provider_box.is_open and window.visible and not window._question)
    click_field(model)
    check("ohne Key keine Anfrage", "Mit einem API-Key" in list_text(model) and many.seen == [])
    shot("liste_ohne_key")
    window._polish_key.entry.insert(0, "test-key-falsch")
    model.close()
    click_field(model)
    run(lambda: "abgelehnt" in list_text(model))
    check("Fehler steht in der Liste", "API-Key abgelehnt" in list_text(model) and "Noch einmal" in list_text(model))
    shot("liste_fehler")
    tap("esc")
    window._polish_key.entry.set(many.KEY)
    many.go.clear()
    click_field(model)
    check("Liste zeigt, dass sie lädt", "Lade Modelle …" in list_text(model) and fits_field(model))
    shot("liste_laedt")
    many.go.set()
    run(lambda: "beispiel" in list_text(model))
    check("25 Modelle, Vorgabe oben", len(model._shown) == 25 and model._shown[0] == mistral.model
          and "empfohlen" in list_text(model) and fits_field(model), f"{len(many.seen)} Anfragen")
    for name in ("down", "down", "down"):
        tap(name)
    shot("liste_modelle")
    wait = slowest_call(2.0)
    check("offene Liste hält die App nicht an", model.is_open and wait < 0.2, f"längste Wartezeit {wait * 1000:.0f} ms")
    pressed = time.monotonic()
    key("f8", "down")
    started = run(lambda: app.state == "recording" and is_open(app.overlay), 3)
    check("F8 startet bei offener Liste eine Aufnahme samt Pille", started and model.is_open,
          f"nach {(time.monotonic() - pressed) * 1000:.0f} ms")
    reached = tap("esc")
    run(lambda: app.state == "idle", 3)
    check("Esc gehört dann der Aufnahme, danach der Liste", not reached and model.is_open and app.state == "idle")
    key("f8", "up")
    tap("esc")
    check("jetzt ist die Liste zu, das Fenster offen", not model.is_open and window.visible)
    for letter in "code":
        model._entry.event_generate(f"<Key-{letter}>")
    run(seconds=0.2)
    check("Tippen filtert", model._shown == [f"beispiel-code-{n}" for n in range(2506, 2510)] and fits_field(model))
    shot("liste_gefiltert")
    for letter in "xy":
        model._entry.event_generate(f"<Key-{letter}>")
    run(seconds=0.2)
    check("kein Treffer behält die Eingabe", "Kein Treffer" in list_text(model) and model._entry.get() == "codexy")
    shot("liste_kein_treffer")
    click_field(model)
    check("der Pfeil zeigt wieder alle", len(model._shown) == 25 and model._entry.get() == "codexy")
    window.win.geometry(f"+{window.win.winfo_x() + 20}+{window.win.winfo_y()}")
    run(seconds=0.3)
    check("Verschieben schließt die Liste", not model.is_open)
    window._connections["mistral"].model.set("beispiel-mittel-2508")
    click_field(model)
    check("die gewählte Zeile ist zu sehen", "beispiel-mittel-2508" in list_text(model))
    shot("liste_gewaehlt")
    window.show_page("aufnahme")
    check("Bereichswechsel schließt die Liste", not model.is_open)
    click_field(window.mic_box)
    check("Mikrofon: lange Namen gekürzt", fits_field(window.mic_box) and "…" in list_text(window.mic_box))
    shot("liste_mikrofon")
    tap("esc")
    window._connections["mistral"].key.set("")
    window._connections["mistral"].model.set("")

    # Fehlerfall: Der Anbieter lehnt den Key ab
    window.show_page("glaettung")
    window._provider_label.set("Eigener Server")
    window._show_provider()
    window._connections["custom"].url.set(server.url)
    window._connections["custom"].model.set("testmodell-klein")
    window._polish_key.entry.insert(0, "test-key-falsch")
    click("Verbindung testen")
    run(lambda: "abgelehnt" in window.connection_note.cget("text"))
    check("falscher Key wird abgelehnt", window.connection_note.cget("text") == "API-Key abgelehnt",
          window.connection_note.cget("text"))
    check("und nicht gespeichert", not MemoryKeyring.keys and server.seen == ["test-key-falsch"])
    shot("glaettung_key_abgelehnt")

    window._polish_key.entry.set(server.KEY)
    click_field(model)
    run(lambda: "gross" in list_text(model))
    check("Liste des eigenen Servers", model._shown == list(server.models) and fits_field(model))
    shot("liste_eigener_server")
    tap("esc")
    window.win.geometry("900x560")  # so niedrig, dass unter dem Feld kein Platz mehr ist
    run(seconds=0.3)
    click_field(model)
    check("ohne Platz darunter klappt die Liste nach oben", model._up and fits_field(model))
    shot("liste_nach_oben")
    tap("esc")
    window.win.geometry(f"900x{window._height}")
    run(seconds=0.3)
    click("Verbindung testen")
    run(lambda: "steht" in window.connection_note.cget("text"))
    note = window.connection_note.cget("text")
    check("Verbindung testen", "Verbindung steht" in note, note)

    window.show_page("aufnahme")
    window.capture_buttons["hotkey_ptt"].invoke()
    shot("aufnahme_taste_druecken")
    check("beim Wählen startet F7 keine Aufnahme", tap("f7") and app.state == "idle" and window._ptt.get() == "F7")
    click("Speichern")
    run(lambda: "Gespeichert" in status() and not window.saving)
    saved = json.loads(settings_file.read_text(encoding="utf-8"))
    check("Speichern", saved["hotkey_ptt"] == "f7" and saved["provider"] == "custom", status())
    check("Key liegt nur im keyring", MemoryKeyring.keys == {("open-whisper", "custom"): server.KEY}
          and not [p for p in config.data_dir().rglob("*") if p.is_file() and server.KEY.encode() in p.read_bytes()])
    window.show_page("glaettung")
    shot("glaettung_key_gespeichert")

    # Neue Adresse, der gespeicherte Key gehört aber zur alten: Rückfrage mit drei Knöpfen
    window._connections["custom"].url.set("https://neu.example/v1")
    click("Speichern")
    run(seconds=0.2)
    check("neue Adresse: Rückfrage mit drei Knöpfen, alles hat Platz",
          answers_fit("Key löschen", "Key dorthin senden", "Abbrechen"), status())
    shot("adresse_rueckfrage")
    click("Abbrechen")
    saved = json.loads(settings_file.read_text(encoding="utf-8"))
    check("Abbrechen lässt Key und Adresse, wie sie waren",
          saved["provider_urls"] == {"custom": server.url} and len(MemoryKeyring.keys) == 1 and len(server.seen) == 3,
          f"{len(server.seen)} Anfragen")
    window._connections["custom"].url.set(server.url)

    # Diktieren in ein Feld des Fensters, mit der neuen Taste
    window.show_page("woerterbuch")
    click("Neu")
    run(seconds=0.2)
    key("f7", "down")
    run(lambda: app.state == "recording", 3)
    for _ in range(20):
        app.recorder._callback(np.full((1600, 1), 0.1, dtype=np.float32), 1600, None, None)
    key("f7", "up")
    run(lambda: "Diktat ins Fenster" in window.dictionary.main.get())
    run(lambda: app.state == "idle")
    check("Diktat landet im Feld des Fensters", window.dictionary.main.get() == "Diktat ins Fenster", pill[-1])
    check("alte Taste F8 ist frei", tap("f8") and app.state == "idle")

    # Esc: erst der Aufnahme, dann dem Fenster
    key("f9", "down")
    key("f9", "up")
    run(lambda: app.state == "recording", 3)
    reached = tap("esc")
    run(lambda: app.state == "idle", 3)
    check("Esc bricht die Aufnahme ab, das Fenster bleibt offen", not reached and window.visible and not window._question)
    tap("esc")
    check("Esc im Leerlauf fragt nach ungespeicherten Änderungen", window.visible and bool(window._question), status())
    shot("rueckfrage")
    click("Verwerfen")
    check("Verwerfen schließt, ohne zu speichern",
          not window.visible and "Diktat ins Fenster" not in settings_file.read_text(encoding="utf-8"))

    # Fehlerfall: kaputte Datei
    good = settings_file.read_bytes()
    config._last_good = None
    settings_file.write_text("{kaputt", encoding="utf-8")
    tray_click("Einstellungen")
    run(lambda: window.visible)
    check("unlesbare settings.json wird gemeldet", "nicht lesbar" in status(), status())
    shot("datei_unlesbar")
    click("Speichern")
    run(seconds=0.2)
    fits = answers_fit("Verlauf einschalten", "Aufnahmen löschen", "Abbrechen")
    check("Rückfrage, bevor die gesicherte Aufnahme verloren geht, alles hat Platz",
          "1 gesicherte Aufnahme gelöscht" in status() and fits, status())
    shot("aufnahmen_rueckfrage")
    click("Abbrechen")
    check("Abbrechen speichert nichts", settings_file.read_text(encoding="utf-8") == "{kaputt" and window.visible)
    window.close()
    settings_file.write_bytes(good)

    # OpenRouter: erst der Hinweis, dann die lange Liste
    def pick_openrouter():
        """Wie mit den Pfeiltasten: Liste auf, zum Eintrag, Enter."""
        box = window.provider_box
        click_field(box)
        while box._shown[box._active] != "OpenRouter":
            tap("down" if box._active < box._shown.index("OpenRouter") else "up")
        (app.root.focus_get() or window.win).event_generate("<Key-Return>")
        run(seconds=0.2)

    def card_fits():
        """Liegt der Hinweis über allem außer der Fußzeile, und passt die Karte ganz hinein?"""
        cover, win = window.notice.cover, window.win
        card = cover.winfo_children()[-1]
        left, top, footer = card.winfo_rootx(), card.winfo_rooty(), window.footer.winfo_rooty()
        inside = left > win.winfo_rootx() and top > win.winfo_rooty() and top + card.winfo_height() < footer
        spots = [(win.winfo_rootx() + 60, win.winfo_rooty() + 120), (left - 10, top + 40), (left + 60, top + 60)]
        return inside and all(str(win.winfo_containing(*spot)).startswith(str(cover)) for spot in spots)

    before_router = settings_file.read_bytes()
    window.open()
    window.show_page("glaettung")
    run(seconds=0.3)
    chosen = window._provider
    pick_openrouter()
    check("OpenRouter: Hinweis liegt über den Feldern", window.notice.is_open and card_fits())
    check("Hinweis hat den Fokus", str(app.root.focus_get()).startswith(str(window.notice.cover)), str(app.root.focus_get()))
    shot("openrouter_hinweis")
    app.root.focus_get().event_generate("<Key-Tab>")
    run(seconds=0.1)
    check("Tab führt nicht zu den Feldern dahinter", str(app.root.focus_get()).startswith(str(window.notice.cover)))
    wait = slowest_call(1.0)
    pressed = time.monotonic()
    key("f7", "down")
    started = run(lambda: app.state == "recording" and is_open(app.overlay), 3)
    check("Aufnahme samt Pille startet bei offenem Hinweis", started and wait < 0.2,
          f"nach {(time.monotonic() - pressed) * 1000:.0f} ms, sonst längste Wartezeit {wait * 1000:.0f} ms")
    reached = tap("esc")
    run(lambda: app.state == "idle", 3)
    key("f7", "up")
    check("Esc gehört dann der Aufnahme", not reached and window.notice.is_open and app.state == "idle")
    tap("esc")
    check("Esc im Hinweis: voriger Anbieter, nichts gespeichert, keine Anfrage",
          not window.notice.is_open and window.visible and window._provider == chosen and not window.is_dirty()
          and settings_file.read_bytes() == before_router and router.seen == [], f"{len(router.seen)} Anfragen")
    pick_openrouter()
    app.root.focus_get().event_generate("<Key-Return>")
    run(seconds=0.2)
    check("Enter heißt Verstanden", not window.notice.is_open and window._provider == "openrouter" and router.seen == [])
    shot("openrouter")
    window._polish_key.entry.insert(0, "test-key-falsch")
    asked = time.monotonic()
    click_field(model)
    run(lambda: "Liste neu laden" in list_text(model))
    asked = time.monotonic() - asked
    check("OpenRouter: lange Liste, und sie bestätigt den Key nicht",
          len(router.models) == 488 and 330 < len(model._shown) < 360 and fits_field(model)
          and "Verbindung testen" in list_text(model), f"{len(model._shown)} Modelle nach {asked:.1f} s")
    shot("openrouter_liste")
    slowest = 0
    for letter in "mistral 3b":
        typed = time.monotonic()
        model._entry.event_generate("<Key-space>" if letter == " " else f"<Key-{letter}>")
        app.root.update()
        slowest = max(slowest, time.monotonic() - typed)
    run(seconds=0.2)
    check("OpenRouter: Teilworte filtern flüssig", "mistralai/ministral-3b-2512" in model._shown and slowest < 0.1
          and all("mistral" in name and "3b" in name for name in model._shown),
          f"{len(model._shown)} Treffer, langsamste Taste {slowest * 1000:.0f} ms")
    shot("openrouter_gefiltert")
    tap("esc")
    window._connections["openrouter"].model.set("")
    click("Verbindung testen")
    run(lambda: "abgelehnt" in window.connection_note.cget("text"))
    check("Verbindung testen prüft den Key wirklich", window.connection_note.cget("text") == "API-Key abgelehnt")
    shot("openrouter_key_abgelehnt")

    # Nur kostenlose Modelle
    def click_free():
        window.free_button._face.event_generate("<Button-1>", x=20, y=10)
        run(seconds=0.2)

    def page_fits():
        """Ist auch die unterste Zeile der Seite über der Fußzeile ganz zu sehen?"""
        row = window.test_button
        return row.winfo_height() == window.save_button.winfo_height() and (  # sonst hat pack ihn gequetscht
            row.winfo_rooty() + row.winfo_height() <= window.footer.winfo_rooty())

    asked = len(router.seen)
    shot("kostenlos_aus")
    click_free()
    check("Nur kostenlose: Klick klappt die gefilterte Liste auf", window.free_button.on and fits_field(model)
          and len(model._shown) == 13 and all(name.endswith("free") for name in model._shown) and model._rows >= 6
          and "kostenlos" in list_text(model) and len(router.seen) == asked, f"{len(model._shown)} Modelle")
    shot("kostenlos_liste")
    for letter in "glm":
        model._entry.event_generate(f"<Key-{letter}>")
    run(seconds=0.2)
    check("Tippen sucht nur darin", model._shown == ["z-ai/glm-5.3:free"])
    shot("kostenlos_gefiltert")
    tap("esc")
    window._connections["openrouter"].model.set("")
    run(seconds=0.2)
    check("Vorgabe kostet, das steht da, und alles hat Platz", window.paid_note.winfo_viewable() and page_fits())
    shot("kostenlos_an")
    click_field(model)
    tap("down")
    model._keys.event_generate("<Key-Return>")
    run(seconds=0.2)
    check("kostenloses Modell gewählt", window._connections["openrouter"].model.get() == model._shown[0]
          and not window.paid_note.winfo_viewable() and page_fits(), window._connections["openrouter"].model.get())
    shot("kostenlos_gewaehlt")
    while app.root.focus_get() is not window.free_button._face:
        app.root.focus_get().tk_focusPrev().focus_set()
        run(seconds=0.02)
    app.root.focus_get().event_generate("<Key-space>")
    run(seconds=0.2)
    check("Leertaste schaltet aus, die Zeile zum Training bleibt", not window.free_button.on
          and "Training" in window.model_note.cget("text"))
    shot("kostenlos_aus_mit_fokus")
    window._connections["openrouter"].key.set("")
    window.close()
    click("Verwerfen")
    check("verworfen: Zustimmung nicht gespeichert", settings_file.read_bytes() == before_router)

    # Anderer Bildschirm mit 150 %: Alles wächst genau einmal mit
    window.open()
    run(seconds=0.5)
    scale = window.win._get_window_scaling()
    before = window.win.winfo_width(), window.save_button.winfo_height()
    ctk.ScalingTracker.get_window_dpi_scaling = classmethod(lambda _cls, _window: scale * 1.5)
    run(lambda: window.win._get_window_scaling() == scale * 1.5)
    run(seconds=1.5)
    after = window.win.winfo_width(), window.save_button.winfo_height()
    grown = [b / a for a, b in zip(before, after, strict=True)]
    check("Skalierung mal 1,5", all(abs(factor - 1.5) < 0.05 for factor in grown), f"{before} -> {after}")
    for page in window._pages:
        window.show_page(page)
        shot(f"150_{page}")
    window.show_page("glaettung")
    click_field(window.provider_box)
    check("150 %: Anbieter-Liste liegt am Feld", fits_field(window.provider_box))
    shot("150_liste_anbieter")
    tap("esc")
    window._provider_label.set("Mistral")
    window._show_provider()
    window._connections["mistral"].key.set(many.KEY)
    click_field(model)
    run(lambda: "beispiel" in list_text(model))
    check("150 %: Modell-Liste liegt am Feld", fits_field(model))
    shot("150_liste_modelle")
    tap("esc")
    window._connections["mistral"].key.set("")
    pick_openrouter()
    check("150 %: Hinweis liegt über den Feldern", window.notice.is_open and card_fits())
    shot("150_openrouter_hinweis")
    app.root.focus_get().event_generate("<Key-Return>")
    run(seconds=0.2)
    shot("150_openrouter")
    window._connections["openrouter"].key.set("egal")
    click_free()
    run(lambda: "Liste neu laden" in list_text(model))
    check("150 %: kostenlose Modelle", len(model._shown) == 13 and fits_field(model))
    shot("150_kostenlos_liste")
    tap("esc")
    check("150 %: alles hat Platz", window.paid_note.winfo_viewable() and page_fits())
    shot("150_kostenlos_an")
    window._connections["openrouter"].key.set("")
    window.close()
    app.quit()
    log_file = (out / "einstellungen.log").read_text(encoding="utf-8")
    check("kein Key und kein Fehler im Log", "test-key" not in log_file and "Traceback" not in log_file)
    print(f"Bilder: {out}")
    print(f"FEHLER: {', '.join(failures)}" if failures else "OK: alle Fälle wie erwartet")
    return 1 if failures else 0


# ---- Unterbefehl start ----


def run_start(out):
    from app import LOG_PATH, SINGLE_INSTANCE_PORT

    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    if not cfg.get("shortcuts_prompted") or cfg.get("input_device") != 9999:
        print("ABBRUCH: config.json ist nicht abgesichert (SKILL.md, Schritt 1).")
        return 2

    def port_free():
        with socket.socket() as s:
            return s.connect_ex(("127.0.0.1", SINGLE_INSTANCE_PORT)) != 0 and _can_bind(SINGLE_INSTANCE_PORT)

    if not port_free():
        print("ABBRUCH: Die App läuft schon auf diesem Rechner. Nicht beenden, sondern den Nutzer fragen.")
        return 2

    LOG_PATH.unlink(missing_ok=True)

    def log_text():
        return LOG_PATH.read_text(encoding="utf-8") if LOG_PATH.exists() else ""

    started = [spawn("app.py")]
    first = started[0]
    print(f"app.py gestartet (PID {first.dwProcessId})", flush=True)
    try:
        end = time.monotonic() + MODEL_TIMEOUT
        while "Modell bereit" not in log_text() and "Kein Modell geladen" not in log_text():
            if wait_exit(first, 0.3) is not None or time.monotonic() > end:
                print("FEHLER: App beendet oder Modell nicht rechtzeitig bereit")
                return 1
        ready = "Modell bereit" in log_text()
        started.append(spawn("app.py"))
        blocked = wait_exit(started[1], 30) == 0 and "läuft bereits" in log_text()
        alive = wait_exit(first, 1) is None
    finally:
        for pi in started:
            stop(pi)
    time.sleep(1)
    stopped = port_free()
    (out / "app.log").write_text(log_text(), encoding="utf-8")
    for label, ok in (("Modell bereit", ready), ("Zweitstart abgewiesen", blocked),
                      ("App lief bis zum Stopp", alive), ("Prozess beendet, Port frei", stopped)):
        print(f"[{'OK' if ok else 'FEHLER'}] {label}")
    return 0 if ready and blocked and alive and stopped else 1


def _can_bind(port):
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def main():
    p = argparse.ArgumentParser()
    p.add_argument("befehl", choices=("overlay", "diktat", "start", "einstellungen"))
    p.add_argument("ausgabe", type=Path)
    p.add_argument("--modell")
    args = p.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    out = args.ausgabe.resolve()
    out.mkdir(parents=True, exist_ok=True)

    if current_desktop() == DESKTOP:
        runs = {"overlay": run_overlay, "einstellungen": run_einstellungen,
                "diktat": lambda out: run_diktat(out, args.modell)}
        code = runs[args.befehl](out)
        from flow import hard_exit
        hard_exit(code)

    create_desktop()  # bleibt bestehen, solange dieser Prozess lebt
    profile = Path(tempfile.mkdtemp(prefix="ow-verify-"))
    isolate(profile)
    try:
        if args.befehl == "start":
            return run_start(out)
        extra = ["--modell", args.modell] if args.modell else []
        pi = spawn(__file__, args.befehl, out, *extra)
        try:
            code = wait_exit(pi, MODEL_TIMEOUT + 300)
        finally:
            stop(pi)
        return 1 if code is None else code
    finally:
        shutil.rmtree(profile, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
