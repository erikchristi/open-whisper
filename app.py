"""Open Whisper: Diktieren in jede Windows-Anwendung.

F8 halten (Push-to-talk) oder F9 drücken (Toggle): Sprache aufnehmen, erkennen (lokal mit Parakeet
oder auf Wunsch durch Mistral), auf Wunsch glätten und an der Cursorposition einfügen.

    app.py                 die App im Tray
    app.py --file x.wav    eine Datei erkennen, Text auf stdout
"""

import argparse
import contextlib
import ctypes
import logging
import queue
import socket
import threading
import time
import tkinter as tk
from pathlib import Path

from flow import context, file_mode, hard_exit, hotkey, pipeline, polish, providers, shortcuts
from flow.config import history_is_off, load_config, save_settings, settings_problem
from flow.history import UNPASTED, History
from flow.hotkey import HotkeyManager
from flow.injector import copy_text, paste_text
from flow.overlay import Overlay
from flow.recorder import Recorder
from flow.transcriber import Transcriber
from flow.tray import Tray

log = logging.getLogger(__name__)

LOG_PATH = Path(__file__).resolve().parent / "app.log"
MIN_SECONDS = 0.3  # kürzer gedrückt ist aus Versehen gedrückt
RETRY_HINT = "im Tray „erneut versuchen“ wählen"
SINGLE_INSTANCE_PORT = 48653
QUIT_WAIT = 5  # s: so lange darf das Beenden auf das Einstellungsfenster warten


class App:
    def __init__(self):
        self.cfg = load_config()  # Stand beim Start; je Diktat gilt self.dictation_cfg
        self.dictation_cfg = self.cfg
        self.dictation_window = ("", "")
        self.root = tk.Tk()
        self.root.withdraw()
        self.ui_queue = queue.Queue()
        self.overlay = Overlay(self.root)

        self.state = "idle"  # idle | recording | transcribing
        self.record_source = None  # "ptt" | "toggle"
        self._vu_job = None
        self.settings = None  # Einstellungsfenster, entsteht beim ersten Öffnen
        self.status_text = "Modell lädt …"

        # Die App stützt sich auf Recorder.sample_rate, pre_roll_seconds, max_seconds und
        # _configure_frames() (übernimmt max_seconds, auch bei offenem Stream) sowie auf on_warning.
        self.recorder = Recorder(
            sample_rate=self.cfg["sample_rate"],
            input_device=self.cfg["input_device"],
            max_seconds=self.cfg["max_seconds"],
            pre_roll_seconds=self.cfg["pre_roll_seconds"],
            on_limit=lambda: self.ui(self._stop_and_transcribe),
        )
        # Aus dem Audio-Thread, wenn noch so viele Sekunden bis zum Zeitlimit bleiben
        self.recorder.on_warning = lambda seconds: self.ui(lambda: self._warn_limit(seconds))
        self.transcriber = Transcriber(
            self.cfg,
            on_status=lambda text: self.ui(lambda: self._set_model_status(text)),
        )
        self.hotkeys = HotkeyManager(
            self.cfg,
            on_ptt_down=lambda: self.ui(self._ptt_down),
            on_ptt_up=lambda: self.ui(self._ptt_up),
            on_toggle=lambda: self.ui(self._toggle),
            on_cancel=lambda: self.ui(self._cancel),
            is_recording=lambda: self.state == "recording",
        )
        self.history = History(delete=history_is_off())
        self.tray = Tray(
            on_quit=lambda: self.ui(self._request_quit),
            get_status=lambda: self.status_text,
            on_settings=lambda: self.ui(self._open_settings),
            on_retry=lambda: self.ui(self._retry),
            can_retry=lambda: self.history.retryable() is not None,
        )

    # ---- Threading: alle Zustandsänderungen laufen über die Queue im Tk-Hauptthread ----

    def ui(self, fn):
        self.ui_queue.put(fn)

    def _poll_queue(self):
        try:
            while True:
                fn = self.ui_queue.get_nowait()
                try:
                    fn()
                except Exception:
                    log.exception("Fehler im UI-Callback")
        except queue.Empty:
            pass
        self.root.after(30, self._poll_queue)

    # ---- Zustandsmaschine ----

    def _ptt_down(self):
        if self.state == "transcribing":
            self._flash_busy()
            return
        if self.state != "idle":
            return
        self.record_source = "ptt"
        self._start_recording()

    def _ptt_up(self):
        if self.state == "recording" and self.record_source == "ptt":
            self._stop_and_transcribe()

    def _toggle(self):
        if self.state == "recording":
            self._stop_and_transcribe()
        elif self.state == "transcribing":
            self._flash_busy()
        elif self.state == "idle":
            self.record_source = "toggle"
            self._start_recording()

    def _flash_busy(self):
        self.overlay.flash("Noch beschäftigt – gleich nochmal drücken", "busy", 1200)

    def _start_recording(self):
        cfg = self.dictation_cfg = load_config()
        self.dictation_window = context.active_window()
        self.recorder.max_seconds = self.overlay.max_seconds = cfg["max_seconds"]
        self.recorder._configure_frames()
        try:
            self.recorder.start()
        except Exception as exc:
            log.exception("Mikrofon-Fehler")
            self.overlay.flash(f"Mikrofon-Fehler: {exc}", "error", 3500)
            return
        self.state = "recording"
        self.overlay.show_recording()
        if self._vu_job:  # nach Esc und sofortigem Neustart liefe sonst die alte Schleife mit
            self.root.after_cancel(self._vu_job)
        self._vu_tick()
        self.tray.set_state("recording")

    def _vu_tick(self):
        """Aktualisiert das VU-Meter, solange aufgenommen wird (läuft im Tk-Thread)."""
        self._vu_job = None
        if self.state != "recording":
            return
        self.overlay.set_level(self.recorder.level)
        self._vu_job = self.root.after(50, self._vu_tick)

    def _warn_limit(self, seconds):
        if self.state == "recording":
            minutes = max(1, round(seconds / 60))
            self.overlay.flash(f"Noch {minutes} Minute{'n' if minutes > 1 else ''} bis zum Zeitlimit", "busy", 4000)

    def _cancel(self):
        """Esc: Aufnahme verwerfen. Danach ist auch ein noch gehaltenes F8 wirkungslos."""
        if self.state != "recording":
            return
        self.state = "idle"
        try:
            self.recorder.stop()
        except Exception:
            log.exception("Fehler beim Beenden der abgebrochenen Aufnahme")
        self.overlay.flash("Abgebrochen – nichts eingefügt", "info", 1500)
        self.tray.set_state("idle")

    def _stop_and_transcribe(self):
        if self.state != "recording":
            return
        self.state = "idle"
        cfg, window = self.dictation_cfg, self.dictation_window
        audio, rate, problem = self._end_recording()
        if problem:
            self._run_in_background(lambda: self._rescue(audio, rate, cfg, problem))
        # Der Vorlauf stammt aus der Zeit vor dem Tastendruck und zählt nicht mit
        elif len(audio) / rate - self.recorder.pre_roll_seconds < MIN_SECONDS:
            self.overlay.flash("Zu kurz – nichts aufgenommen", "info", 1200)
        else:
            self._run_in_background(lambda: self._dictate(audio, cfg, window))
        self.tray.set_state("idle")  # zuletzt: Ein Tray-Fehler darf keine Aufnahme kosten

    def _end_recording(self):
        """Ergebnis: (Ton, Abtastrate, ""). Scheitert die Umrechnung zweimal, kommen stattdessen die
        rohen Blöcke in der Rate des Mikrofons und der Grund."""
        for _attempt in range(2):
            try:
                return self.recorder.stop(), self.recorder.sample_rate, ""
            except Exception as exc:
                log.exception("Aufnahme konnte nicht beendet werden")
                problem = _short(exc)
        return self.recorder.take_raw(), self.recorder.capture_rate, problem

    def _retry(self):
        """Tray: das jüngste Diktat ohne Ergebnis noch einmal verarbeiten, mit heutigen Einstellungen."""
        if self.state != "idle":
            self._flash_busy()
            return
        entry = self.history.retryable()
        if entry:
            cfg = load_config()
            self._run_in_background(lambda: self._recover(entry, cfg))

    # ---- Verarbeitung im Hintergrund ----

    def _run_in_background(self, job):
        """Führt job() in einem Thread aus und zeigt danach die gelieferte Meldung (Text, Art, ms).

        Egal, was dabei schiefgeht: Die App ist danach wieder bereit.
        """
        def run():
            try:
                message = job()
            except Exception as exc:
                log.exception("Verarbeitung fehlgeschlagen")
                message = (f"Fehler: {_short(exc)}", "error", 3500)
            self.ui(lambda: self._finish(*message))

        threading.Thread(target=run, daemon=True).start()
        self.state = "transcribing"  # _finish() läuft erst danach, über die Queue dieses Threads
        self.overlay.show_busy("Transkribiere" if self.transcriber.ready.is_set() else "Modell lädt noch")

    def _finish(self, text, kind, ms):
        self.state = "idle"
        if settings_problem():
            text, ms = f"{text} – {settings_problem()}", max(ms, 5000)
        self.overlay.flash(text, kind, ms)
        self.tray.refresh()  # "erneut versuchen" gibt es jetzt vielleicht (oder nicht mehr)
        if self.settings:
            self.settings.show_history()

    def _rescue(self, blocks, rate, cfg, problem):
        """Aufnahme, die sich nicht umrechnen ließ: roh sichern, der erneute Versuch rechnet sie um."""
        text = f"Fehler bei der Aufnahme: {problem}"
        if not blocks:
            return text, "error", 6000
        return self._kept(text, "error", self.history.add(blocks, rate, keep=cfg["history"]))

    def _dictate(self, audio, cfg, window):
        """Neues Diktat: sichern, erkennen, einfügen."""
        entry = self.history.add(audio, self.recorder.sample_rate, keep=cfg["history"])
        result, problem = self._recognize(entry, audio, cfg, window)
        if problem:
            return problem
        try:
            paste_text(result.text, cfg["paste_method"])
        except Exception:
            log.exception("Einfügen fehlgeschlagen")
            return f"Fehler beim Einfügen – Text gesichert, {RETRY_HINT}", "error", 6000
        self.history.done(entry)
        if result.hint:
            to_do = polish.NO_KEY in result.hint or providers.NO_CONSENT in result.hint
            return f"Eingefügt – {result.hint}", "ok", 5000 if to_do else 2500
        return "Eingefügt", "ok", 1000

    def _recover(self, entry, cfg):
        """Erneuter Versuch. Der Klick ins Tray hat der Zielanwendung den Fokus genommen,
        deshalb landet der Text in der Zwischenablage und nicht irgendwo im Bild."""
        self.history.tried(entry)
        if entry.status != UNPASTED:
            _result, problem = self._recognize(
                entry, self.history.load_audio(entry, cfg["sample_rate"]), cfg, window=("", ""))
            if problem:
                return problem
        copy_text(entry.text)
        self.history.done(entry)
        return "Text liegt in der Zwischenablage – mit Strg+V einfügen", "ok", 4000

    def _recognize(self, entry, audio, cfg, window):
        """Verarbeitet eine gesicherte Aufnahme und hält das Ergebnis im Verlauf fest.

        Ergebnis: (Result, None) oder, wenn kein Text herauskam, (None, Meldung).
        """
        try:
            result = pipeline.process(audio, cfg, self.transcriber, window)
        except Exception as exc:
            log.exception("Erkennung fehlgeschlagen")
            return None, self._kept(f"Fehler: {_short(exc)}", "error", entry)
        if result.text:
            self.history.recognized(entry, result.text, result.raw, keep=cfg["history"])
            return result, None
        if pipeline.has_sound(audio, self.recorder.sample_rate):
            return None, self._kept("Nichts erkannt", "info", entry)
        self.history.discard(entry)
        return None, ("Nichts erkannt", "info", 1500)

    def _kept(self, text, kind, entry):
        """Meldung ohne Text, aber mit dem Weg zurück zur Aufnahme."""
        where = "Aufnahme gesichert" if self.history.is_on_disk(entry) else "nicht auf Platte, nur bis zum Beenden"
        return f"{text} – {where}, {RETRY_HINT}", kind, 6000

    def _set_model_status(self, text):
        self.status_text = text
        if text.startswith("Bereit"):
            self.tray.set_state("idle")
            if self.state == "transcribing":  # das wartende Diktat ist jetzt dran
                self.overlay.show_busy("Transkribiere")
            else:
                self.overlay.flash(f"{text} – {self._how_to_dictate()}", "ok", 3000)
        elif text.startswith("Fehler"):
            self.tray.set_state("error")
            self.overlay.flash(f"{text} – Details in app.log", "error", 5000)
        else:
            self.tray.set_state("loading")

    def _how_to_dictate(self):
        ptt, toggle = self.cfg["hotkey_ptt"], self.cfg["hotkey_toggle"]
        ways = [ptt and f"{hotkey.label(ptt)} halten", toggle and f"{hotkey.label(toggle)} drücken"]
        return " oder ".join(filter(None, ways)) or "keine Taste eingestellt"

    # ---- Einstellungsfenster ----

    def _open_settings(self):
        try:
            if not self.settings:
                from flow.settings_window import SettingsWindow  # lädt customtkinter, das dauert etwas

                self.settings = SettingsWindow(
                    self.root, self.ui, self.history, self.hotkeys,
                    get_state=lambda: self.state, on_saved=self._settings_saved, notify=self.overlay.flash)
            self.settings.open()
        except Exception as exc:
            log.exception("Einstellungsfenster lässt sich nicht öffnen")
            reason = "bitte setup.bat ausführen" if isinstance(exc, ImportError) else _short(exc)
            self.overlay.flash(f"Fehler: Einstellungen nicht verfügbar, {reason}", "error", 6000)

    def _settings_saved(self, changes):
        """Übernimmt, was nicht ohnehin je Diktat neu gelesen wird. Das sind nur die Tasten."""
        self.tray.refresh()
        if not {"hotkey_ptt", "hotkey_toggle"} & changes.keys():
            return
        if self.state != "idle":  # sonst fehlte das Loslassen der gehaltenen Taste
            self.root.after(200, lambda: self._settings_saved(changes))
            return
        self.cfg = {**self.cfg, **{k: load_config()[k] for k in ("hotkey_ptt", "hotkey_toggle")}}
        failed = self.hotkeys.change(self.cfg["hotkey_ptt"], self.cfg["hotkey_toggle"])
        self._report_hotkeys(failed)

    def _report_hotkeys(self, failed):
        if failed:
            names = ", ".join(map(hotkey.label, failed))
            self.overlay.flash(f"Fehler: Taste {names} geht nicht, bitte in den Einstellungen ändern", "error", 8000)

    # ---- Verknüpfungen beim ersten Start ----

    def _ensure_shortcuts(self):
        """Legt beim allerersten Start still Desktop- und Startmenü-Verknüpfung an.

        Ohne Nachfrage: einmalig anlegen, in settings.json merken (shortcuts_prompted),
        danach nichts mehr tun. Vorhandene bleiben unberührt. Läuft im Tk-Hauptthread
        (per root.after eingeplant). Stimmt etwas mit den Einstellungen nicht, wartet das bis zu einem
        späteren Start: Speichern ersetzte sonst eine unlesbare settings.json, ohne dass es jemand will.
        """
        if self.cfg.get("shortcuts_prompted") or settings_problem():
            return
        created = []
        if shortcuts.create_desktop_shortcut():
            created.append("Desktop")
        if shortcuts.create_startmenu_shortcut():
            created.append("Startmenü")
        save_settings({"shortcuts_prompted": True})
        if created:
            self.overlay.flash("Verknüpfung angelegt: " + ", ".join(created), "ok", 2500)

    # ---- Lebenszyklus ----

    def run(self):
        failed_keys = self.hotkeys.register()
        self.tray.start()
        # Mikrofon vor dem Modell-Load öffnen: die Liveness-Probe braucht freie
        # Callbacks und würde neben der CUDA-Initialisierung fälschlich leer ausgehen
        try:
            self.recorder.open()
            self.overlay.flash("Lokales Diktat startet – Modell lädt …", "info", 2500)
        except Exception as exc:
            log.exception("Mikrofon-Stream konnte nicht geöffnet werden")
            self.overlay.flash(f"Mikrofon-Fehler: {exc}", "error", 4000)
        self._report_hotkeys(failed_keys)
        self.transcriber.load_async()
        self._poll_queue()
        # Verknüpfungen still anlegen, leicht verzögert (nach der Start-Overlay-Meldung)
        self.root.after(800, self._ensure_shortcuts)
        self.root.mainloop()

    def _request_quit(self, deadline=None):
        """Tray "Beenden": Das Einstellungsfenster fragt vorher nach ungespeicherten Änderungen."""
        deadline = deadline or time.monotonic() + QUIT_WAIT
        if self.settings and self.settings.saving and time.monotonic() < deadline:
            self.root.after(100, lambda: self._request_quit(deadline))
        elif self.settings and not self.settings.saving:
            self.settings.leave(self.quit)
        else:
            self.quit()

    def quit(self):
        log.info("Beende App")
        try:
            self._save_unfinished()
        except Exception:
            log.exception("Laufende Aufnahme konnte nicht gesichert werden")
        try:
            self.recorder.close()
        except Exception:
            pass
        try:
            HotkeyManager.unregister_all()
        except Exception:
            pass
        try:
            self.tray.stop()
        except Exception:
            pass
        self.root.destroy()

    def _save_unfinished(self):
        """Eine Aufnahme, die beim Beenden noch läuft, wartet beim nächsten Start im Tray."""
        delete = history_is_off()
        if self.state == "recording" and not delete:
            audio, rate, _problem = self._end_recording()
            if len(audio):
                self.history.add(audio, rate, keep=load_config()["history"])
        self.history.close(delete)


def _short(exc):
    """Meldung einer Exception, gekürzt auf eine Länge, die in die Pille passt."""
    text = " ".join(str(exc).split()) or type(exc).__name__
    return text if len(text) <= 90 else text[:89] + "…"


def acquire_single_instance_lock():
    """Verhindert Doppelstart (zwei Instanzen würden doppelt einfügen)."""
    sock = socket.socket()
    try:
        sock.bind(("127.0.0.1", SINGLE_INSTANCE_PORT))
    except OSError:
        return None
    return sock


def setup_logging():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(LOG_PATH, encoding="utf-8"), logging.StreamHandler()],
    )


def enable_sharp_windows():
    """Windows skaliert die Fenster sonst als Bild hoch, das wird unscharf. Muss vor tk.Tk() laufen.
    customtkinter setzt später dieselbe Einstellung; das zweite Mal hat keine Wirkung."""
    with contextlib.suppress(Exception):
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)  # je Bildschirm


def main(argv=None):
    parser = argparse.ArgumentParser(prog="app.py", description="Open Whisper: Diktieren in jede Anwendung")
    parser.add_argument("--file", metavar="X.WAV", help="nur diese Datei erkennen und den Text ausgeben")
    args = parser.parse_args(argv)
    if args.file is not None:
        hard_exit(file_mode.run(args.file))
    setup_logging()
    lock = acquire_single_instance_lock()
    if lock is None:
        log.error("Lokales Diktat läuft bereits – zweite Instanz wird beendet.")
        return
    enable_sharp_windows()
    app = App()
    exit_code = 0
    try:
        app.run()
    except Exception:
        log.exception("Unerwarteter Fehler")
        exit_code = 1
    finally:
        lock.close()
    logging.shutdown()
    hard_exit(exit_code)


if __name__ == "__main__":
    main()
