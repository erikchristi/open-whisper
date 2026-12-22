"""Die echte App prüfen, ohne Mikrofon, ohne Bildschirm und ohne den Rechner zu stören.

    verify_app.py overlay AUSGABE            Pille in jedem Zustand als PNG
    verify_app.py diktat  AUSGABE [--modell NAME]
                                             F8/F9 -> Aufnahme -> Modell -> Einfügen
    verify_app.py start   AUSGABE            app.py unverändert als Prozess starten

Alles läuft auf einem eigenen, unsichtbaren Windows-Desktop: Fenster, Tastatur-Hook und
Tray-Icon der App sind dort vom sichtbaren Desktop getrennt. Die Zwischenablage ist es
nicht (sie gilt für die ganze Sitzung), deshalb ersetzt "diktat" sie durch eine Attrappe.
"""

import argparse
import ctypes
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
    p.add_argument("befehl", choices=("overlay", "diktat", "start"))
    p.add_argument("ausgabe", type=Path)
    p.add_argument("--modell")
    args = p.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    out = args.ausgabe.resolve()
    out.mkdir(parents=True, exist_ok=True)

    if current_desktop() == DESKTOP:
        code = run_overlay(out) if args.befehl == "overlay" else run_diktat(out, args.modell)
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
