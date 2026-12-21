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


def capture(win, path):
    """Fenster per PrintWindow aufnehmen: nur die Pille, nie der übrige Bildschirm."""
    from PIL import ImageGrab
    from flow.overlay import PILL_BG, TRANSPARENT_KEY

    win.update_idletasks()
    img = ImageGrab.grab(window=int(win.wm_frame(), 16)).convert("RGBA")
    key = tuple(int(TRANSPARENT_KEY[i:i + 2], 16) for i in (1, 3, 5))
    bg = tuple(int(PILL_BG[i:i + 2], 16) for i in (1, 3, 5))
    pixels = [img.getpixel((x, y)) for y in range(img.height) for x in range(img.width)]
    img.putdata([(0, 0, 0, 0) if p[:3] == key else p for p in pixels])
    if not any(p[:3] == bg for p in pixels):
        raise RuntimeError(f"{path.name}: Aufnahme ist leer, keine Pille im Bild")
    img.save(path)
    return img


# ---- Unterbefehl overlay ----


def run_overlay(out):
    import tkinter as tk

    from PIL import Image
    from flow.overlay import Overlay

    root = tk.Tk()
    root.withdraw()
    ov = Overlay(root)

    def speech():
        ov.show_recording()
        ov._rec_started -= 65  # Timer auf 1:05
        for i in range(24):
            ov.set_level(0.02 + 0.06 * (i % 6) / 5)

    states = {
        "aufnahme_stille": ov.show_recording,
        "aufnahme_sprache": speech,
        "transkribiere": lambda: ov.show_busy("Transkribiere"),
        "eingefuegt": lambda: ov.show("Eingefügt", "ok"),
        "nichts_erkannt": lambda: ov.show("Nichts erkannt", "info"),
        "fehler": lambda: ov.show("Fehler: Modell nicht geladen", "error"),
        "fehler_ueberlang": lambda: ov.show("Fehler: " + "sehr lange Meldung " * 25, "error"),
    }
    images, failed = [], False
    screen = root.winfo_screenwidth()
    for name, show in states.items():
        show()
        end = time.monotonic() + 0.4  # Einblenden abwarten
        while time.monotonic() < end:
            root.update()
            time.sleep(0.01)
        img = capture(ov.win, out / f"overlay_{name}.png")
        note = ""
        if img.width > screen:
            known = name == "fehler_ueberlang"  # Ist-Zustand; "known" entfernen, sobald behoben
            failed = failed or not known
            note = f"  {'BEKANNT' if known else 'FEHLER'}: breiter als der Bildschirm ({screen} px)"
        print(f"{name:18} {img.width}x{img.height} px, Position {ov.win.winfo_x()},{ov.win.winfo_y()}{note}")
        images.append(img)

    ov.hide()
    end = time.monotonic() + 0.5
    while time.monotonic() < end:
        root.update()
    hidden = ov.win.state() == "withdrawn"
    print(f"{'nach hide()':18} {'ausgeblendet' if hidden else 'FEHLER: Pille bleibt sichtbar'}")

    small = [i for i in images if i.width <= screen]
    sheet = Image.new("RGB", (max(i.width for i in small) + 40, 60 * len(small) + 10), "#7d8590")
    for n, img in enumerate(small):
        sheet.paste(img, (20, 60 * n + 13), img)
    sheet.resize((sheet.width * 2, sheet.height * 2)).save(out / "overlay_alle.png")
    print(f"Bilder: {out}")
    return 0 if hidden and not failed else 1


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
        app.ui(lambda: (capture(app.overlay.win, out / f"diktat_{name}.png"), done.set()))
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
