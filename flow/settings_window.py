"""Einstellungsfenster (customtkinter), geöffnet über das Tray.

Alles hier läuft im Tk-Hauptthread, dem auch das Diktieren gehört. Deshalb gilt: Netz, Key-Ablage
und Gerätesuche laufen über _background() in einem eigenen Thread, und es gibt keine modalen
Dialoge. Rückfragen stehen in der Fußzeile, der Hinweis zu OpenRouter liegt als Karte über den
Feldern. Die App arbeitet dabei weiter.

Das Fenster wird beim Schließen nur versteckt und beim Öffnen neu befüllt. customtkinter lässt
nach dem Zerstören eines Fensters Zeitgeber zurück, die dann ins Leere laufen.

Regeln für API-Keys:
- Gespeichert wird nur über flow.secrets. Ein gespeicherter Key kommt nie ins Fenster, nur die
  Auskunft, ob es einen gibt.
- Jeder Anbieter hat ein eigenes Eingabefeld im Speicher (_Connection.key). Beim Anbieterwechsel
  bleibt Getipptes also bei seinem Anbieter.
- Zeigt die Adresse auf einen anderen Rechner als bisher, geht ein gespeicherter Key dorthin erst
  mit, wenn der Nutzer das ausdrücklich bestätigt.
"""

import copy
import ctypes
import datetime
import logging
import threading
import tkinter as tk
from pathlib import Path
from urllib.parse import urlsplit

import customtkinter as ctk

from flow import hotkey, providers, secrets
from flow.config import DEFAULTS, history_is_off, load_config, repairable, save_settings, settings_problem
from flow.history import UNPASTED, UNRECOGNIZED
from flow.injector import copy_text
from flow.overlay import COLORS
from flow.recorder import input_devices
from flow.select_box import BG, EDGE, ERROR, FIELD, HOVER, MUTED, OK, SURFACE, TEXT, SelectBox, ToggleButton

log = logging.getLogger(__name__)


WARN = "#%02x%02x%02x" % COLORS["busy"]
WIDTH, HEIGHT = 900, 660
NAV_WIDTH, MARGIN = 176, 28
FOOTER_WIDTH = WIDTH - NAV_WIDTH - 2 * MARGIN
ICON = Path(__file__).resolve().parent.parent / "open-whisper.ico"

STANDARD_MIC = "Standard (von Windows)"
SPOKEN = "Treffen wir uns um zwei, äh nein, um drei?"  # Beispiel: Ergebnis der Erkennung, Anfang der Glättung
CAPTURE_MS = 8000  # so lange wartet "Taste drücken"
SHIFT, CONTROL, ALT = 0x1, 0x4, 0x20000  # event.state
MODIFIER_KEYS = ("Shift", "Control", "Alt", "Win", "Caps_Lock", "Num_Lock", "ISO_Level3")
LOCAL_URL = providers.PROVIDERS["custom"].url
ENTER, VK_RETURN = ("Return", "KP_Enter"), 0x0D


# Optionen, die man im Fenster sieht und die es deshalb ersetzen darf, wenn sie unbrauchbar sind
VISIBLE = {"asr", "polish", "provider", "models", "provider_urls", "input_device", "hotkey_ptt", "hotkey_toggle",
           "max_seconds", "dictionary", "snippets", "history"}


class _Connection:
    """Was für einen Anbieter gerade im Fenster steht, auch wenn ein anderer ausgewählt ist."""

    def __init__(self, master):
        self.key = tk.StringVar(master)  # neu eingetippter Key; der gespeicherte steht hier nie
        self.url = tk.StringVar(master)
        self.model = tk.StringVar(master)
        self.models = []                 # vom Anbieter geladene Modell-Liste
        self.free = set()                # davon die kostenlosen
        self.key_saved = None            # True | False | None (noch unbekannt)

    def new_key(self):
        return "".join(self.key.get().split())


class _Problem(Exception):
    """Eine Eingabe taugt nicht. Text für den Nutzer, dazu der Bereich, in dem sie steht."""

    def __init__(self, page, text):
        super().__init__(text)
        self.page = page


class SettingsWindow:
    """ui(fn) führt fn im Tk-Thread aus (App.ui). on_saved(Änderungen) meldet der App, was neu ist;
    notify(Text, Art, ms) zeigt eine Meldung in der Pille, wenn das Fenster schon zu ist."""

    def __init__(self, root, ui, history, hotkeys, get_state, on_saved, notify):
        self._ui, self._history, self._hotkeys = ui, history, hotkeys
        self._get_state, self._on_saved, self._notify = get_state, on_saved, notify
        self._base = load_config()  # Stand, mit dem die Eingaben verglichen werden
        self._session = 0           # zählt jedes Öffnen; Antworten aus einem früheren verfallen
        self._request = 0           # ebenso für den Verbindungstest
        self._listing = 0           # und für die Modell-Liste
        self._listing_runs = False
        self.visible = False
        self.saving = False
        self._sent = None           # _entered() beim Klick auf "Speichern", solange gespeichert wird
        self._leave_next = None     # so geht es nach dem Speichern weiter, wenn inzwischen jemand schließen wollte
        self._answers = []          # Knöpfe der offenen Rückfrage
        self._question = None       # Aktion für "Abbrechen", solange eine Rückfrage offen ist
        self._captured = None       # Hotkey-Feld, das auf einen Tastendruck wartet
        self._capture_job = None
        self._key_seen = False
        self._loading = False
        self._accepted = False      # Hinweis zu OpenRouter bestätigt, gespeichert oder gerade eben
        self._shown_provider = None
        self._asked_for = None      # Anbieter, um den es im offenen Hinweis geht

        ctk.set_appearance_mode("dark")
        self.win = ctk.CTkToplevel(root, fg_color=BG)
        self.win.withdraw()
        self.win.title("Open Whisper: Einstellungen")
        if ICON.exists():
            self.win.iconbitmap(str(ICON))
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.win.bind("<Escape>", self._escape)
        self.win.bind("<KeyPress>", self._key_pressed)
        self.win.bind("<KeyRelease>", self._key_released)
        self.win.bind("<FocusOut>", lambda event: event.widget is self.win and self._end_capture())
        self._font = ctk.CTkFont("Segoe UI", 14)
        self._small = ctk.CTkFont("Segoe UI", 13)
        self._bold = ctk.CTkFont("Segoe UI", 14, "bold")
        self._title = ctk.CTkFont("Segoe UI", 21, "bold")

        scale = self.win._get_window_scaling()
        self._height = min(HEIGHT, int(root.winfo_screenheight() / scale) - 90)
        x = max(0, (root.winfo_screenwidth() - round(WIDTH * scale)) // 2)
        y = max(0, (root.winfo_screenheight() - round(self._height * scale)) // 3)
        self.win.geometry(f"{WIDTH}x{self._height}+{x}+{y}")
        self.win.minsize(WIDTH, min(520, self._height))

        self._make_variables()
        self._build()

    # ---- Öffnen und Schließen ----

    def open(self):
        """Öffnet das Fenster mit den gespeicherten Werten oder holt das offene nach vorn."""
        if not self.visible:
            self._fill()
            self.visible = True
        self._to_front()

    def _to_front(self):
        self.win.deiconify()
        self.win.attributes("-topmost", True)  # Windows lässt lift() allein oft nicht zu
        self.win.lift()
        self.win.attributes("-topmost", False)
        self.win.focus_force()

    def close(self):
        """Fenster-X und Esc."""
        self.leave(lambda: None)

    def leave(self, then):
        """Schließt das Fenster und ruft then(). Bei ungespeicherten Änderungen fragt es vorher."""
        self._end_capture()
        if self.visible and self.saving and self._unsent():
            self._leave_next = then  # fragt, sobald das Speichern fertig ist
            self._say("Speichere … Danach geht es mit deinen neuen Änderungen weiter.", MUTED)
        elif not self.visible or self.saving or not self.is_dirty():
            self._hide()  # ein Fehler beim Speichern meldet sich dann in der Pille
            then()
        else:
            self._to_front()
            self._ask("Du hast Änderungen, die noch nicht gespeichert sind.",
                      ("Speichern", lambda: self.save(then=lambda: self.leave(then))),
                      ("Verwerfen", lambda: (self._hide(), then())))

    def _hide(self):
        self._session += 1
        self._close_lists()
        self._answered()
        if not self.saving:
            for connection in self._connections.values():
                connection.key.set("")
        self.visible = False
        self.win.withdraw()

    def _escape(self, _event):
        """Während einer Aufnahme gehört Esc der Aufnahme (dann kommt es hier gar nicht an)."""
        if self._captured:
            self._end_capture()
        elif self._question:
            self._question()
        elif self._get_state() == "recording":
            pass
        elif self.notice.is_open:
            self._decline()
        else:
            self.close()
        return "break"

    # ---- Hintergrund ----

    def _background(self, job, done, always=False):
        """job() in einem eigenen Thread, danach done(Ergebnis) im Tk-Thread. Ist das Fenster
        inzwischen zu, verfällt das Ergebnis, außer bei always. job darf keine Tk-Variablen anfassen."""
        session = self._session

        def run():
            try:
                result = job()
            except Exception as exc:  # nur die Art: Im Text könnte ein Key stehen
                log.error("Einstellungen: %s im Hintergrund", type(exc).__name__)
                result = None
            self._ui(lambda: done(result) if always or session == self._session else None)

        threading.Thread(target=run, name="einstellungen", daemon=True).start()

    # ---- Werte ----

    def _make_variables(self):
        self._asr = tk.StringVar(self.win)
        self._polish = tk.BooleanVar(self.win)
        self._provider_label = tk.StringVar(self.win)
        self._mic = tk.StringVar(self.win)
        self._ptt, self._toggle = tk.StringVar(self.win), tk.StringVar(self.win)
        self._minutes = tk.StringVar(self.win)
        self._keep_history = tk.BooleanVar(self.win)
        self._labels = {name: p.label for name, p in providers.PROVIDERS.items()}
        self._connections = {name: _Connection(self.win) for name in providers.PROVIDERS}
        for connection in self._connections.values():
            connection.key.trace_add("write", lambda *_: (self._forget_request(), self._show_keys()))
            connection.url.trace_add("write", lambda *_, c=connection: (
                c.models.clear(), self._forget_request(), self._show_provider_note()))
            connection.model.trace_add("write", lambda *_: (self._forget_test(), self._show_model_note()))
        self._asr.trace_add("write", lambda *_: self._show_keys())

    @property
    def _provider(self):
        return next(name for name, label in self._labels.items() if label == self._provider_label.get())

    def _fill(self):
        """Füllt alle Felder mit dem gespeicherten Stand."""
        self._session += 1
        self._loading = True
        cfg = self._base = load_config()
        self._accepted = cfg["openrouter_accepted"]
        self.notice.close()
        for connection in self._connections.values():
            connection.key.set("")
            connection.key_saved = None
            connection.models.clear()
        self._mics = {STANDARD_MIC: None}
        for variable, shown in self._fields(cfg):
            variable.set(shown)
        self.free_button.set(providers.sounds_free(
            _text(cfg["models"], "openrouter") or providers.PROVIDERS["openrouter"].model))
        self._loading = False
        self.dictionary.load(cfg["dictionary"])
        self.snippets.load(cfg["snippets"])
        if self._sent:  # wieder geöffnet, während noch gespeichert wird
            self._sent = self._entered()
        self._show_provider()
        self._list_history()
        problem = settings_problem()
        if problem == "settings.json ist nicht lesbar":
            problem += ". Speichern legt eine neue an, so wie es hier steht. Die alte bleibt umbenannt liegen."
        elif problem and repairable():
            problem += ". Speichern ersetzt das durch die Werte, die hier stehen."
        elif problem:
            problem += ". Bis das behoben ist, gelten dafür sichere Vorgaben."
        if problem and not cfg["history"] and not history_is_off():
            problem += " Der Verlauf ist vorsichtshalber aus."
        self._say(problem and f"Achtung: {problem}", WARN)

        self._background(lambda: {name: bool(secrets.get_key(name)) for name in providers.PROVIDERS}, self._got_keys)
        self._background(input_devices, self._got_mics)

    def _fields(self, cfg):
        """[(Variable, was sie bei diesen Einstellungen zeigt)] für alle einfachen Felder."""
        fields = [(self._asr, "mistral" if cfg["asr"] == "mistral" else "local"),
                  (self._polish, cfg["polish"]),
                  (self._provider_label, self._labels.get(cfg["provider"], self._labels["mistral"])),
                  (self._mic, self._mic_label(cfg["input_device"])),
                  (self._ptt, hotkey.label(cfg["hotkey_ptt"])),
                  (self._toggle, hotkey.label(cfg["hotkey_toggle"])),
                  (self._minutes, _minutes(cfg["max_seconds"])),
                  (self._keep_history, cfg["history"])]
        for name, connection in self._connections.items():
            fields += [(connection.url, _text(cfg["provider_urls"], name) or providers.PROVIDERS[name].url),
                       (connection.model, _text(cfg["models"], name))]
        return fields

    def _mic_label(self, device):
        """So steht dieses Mikrofon in der Auswahl. Ist es nicht angeschlossen, kommt es dazu."""
        label = next((label for label, value in self._mics.items() if _same_device(value, device)), None)
        if label is None:
            label = f"Eigene Einstellung: {device}"
            self._mics[label] = device
        self.mic_box.show(self._mics)
        return label

    def _entered(self):
        """Alles, was gerade im Fenster steht, zum Vergleichen."""
        return ([variable.get() for variable, _shown in self._fields(self._base)],
                self.dictionary.snapshot(), self.snippets.snapshot(), self._new_keys(), self._accepted)

    def _unsent(self):
        """Steht im Fenster etwas, das beim laufenden Speichern nicht dabei ist?"""
        return self._entered() != self._sent if self._sent else self.is_dirty()

    def _settle(self):
        """Nach dem Speichern: Felder, die seitdem niemand angefasst hat, zeigen den Stand der Datei. Sonst
        drehte das nächste Speichern zurück, was von anderer Seite dazukam."""
        sent, dictionary, snippets, *_rest = self._sent
        self._base = load_config()
        for (variable, shown), before in zip(self._fields(self._base), sent, strict=True):
            if variable.get() == before:
                variable.set(shown)
        self.dictionary.merge(self._base["dictionary"], dictionary)
        self.snippets.merge(self._base["snippets"], snippets)

    def _got_keys(self, saved):
        for name, connection in self._connections.items():
            if connection.key_saved is None:  # sonst wurde seitdem gespeichert oder gelöscht
                connection.key_saved = bool(saved and saved[name])
        self._show_keys()

    def _got_mics(self, found):
        if found is None:
            self.mic_note.configure(text="Die Mikrofone ließen sich nicht abfragen, Details in app.log.", text_color=ERROR)
            return
        chosen = self._mics[self._mic.get()]
        mics = {STANDARD_MIC: None}
        for number, (value, name) in enumerate(found):
            mics[name if name not in mics else f"{name} ({number + 1})"] = value
        self._mics = mics
        self._mic.set(self._mic_label(chosen))

    def is_dirty(self):
        try:
            return bool(self._changes() or self._new_keys())
        except _Problem:
            return True

    def _new_keys(self):
        """{Anbieter: neu eingetippter Key}"""
        return {name: c.new_key() for name, c in self._connections.items() if c.new_key()}

    def _urls(self, cfg):
        """provider_urls aus cfg mit den Adressen aus dem Fenster. Die übliche Adresse wird nicht gespeichert."""
        urls = dict(cfg["provider_urls"])
        for name, connection in self._connections.items():
            shown = _text(self._base["provider_urls"], name) or providers.PROVIDERS[name].url
            url = connection.url.get().strip()
            if url != shown:
                urls.pop(name, None)
                if url and url != providers.PROVIDERS[name].url:
                    urls[name] = url
        return urls

    def _changes(self, repair=False):
        """Die geänderten Optionen für save_settings(). _Problem, wenn eine Eingabe nicht taugt. repair: dazu
        die gezeigten Werte für alles, was in der Datei unbrauchbar ist."""
        base, cfg = self._base, load_config()  # cfg: die Datei kann sich seit dem Öffnen geändert haben
        new = {"polish": self._polish.get(), "history": self._keep_history.get()}
        if self._asr.get() != ("mistral" if base["asr"] == "mistral" else "local"):
            new["asr"] = self._asr.get()
        if self._provider_label.get() != self._labels.get(base["provider"]):
            new["provider"] = self._provider
        if self._accepted and self._uses_openrouter:
            new["openrouter_accepted"] = True
        models = dict(cfg["models"])
        for name, connection in self._connections.items():
            model = connection.model.get().strip()
            if model != _text(base["models"], name):
                models.pop(name, None)
                if model:
                    models[name] = model
        if models != cfg["models"]:
            new["models"] = models
        new.update(self._changed_urls(cfg))
        if self._mic.get() != self._mic_label(base["input_device"]):
            new["input_device"] = self._mics[self._mic.get()]
        new.update(self._changed_hotkeys())
        if self._minutes.get().strip() != _minutes(base["max_seconds"]):
            new["max_seconds"] = _seconds(self._minutes.get())
        new["dictionary"], new["snippets"] = self.dictionary.result(), self.snippets.result()
        changes = {key: value for key, value in new.items() if value != base[key]}
        needs_model = {**cfg, **changes}
        if changes.keys() & {"polish", "provider", "models"} and needs_model["polish"] \
                and needs_model["provider"] == "custom" and not _text(models, "custom"):
            raise _Problem("glaettung", "Für den eigenen Server fehlt noch der Name des Modells")
        if repair:
            changes = {**{name: new.get(name, base[name]) for name in repairable() & VISIBLE}, **changes}
        return changes

    def _changed_urls(self, cfg):
        urls = self._urls(cfg)
        for name in urls:
            if urls[name] != cfg["provider_urls"].get(name):
                try:
                    providers.base_url(name, {"provider_urls": urls})
                except providers.ProviderError as exc:
                    raise _Problem("glaettung", str(exc)) from None
        return {} if urls == cfg["provider_urls"] else {"provider_urls": urls}

    def _changed_hotkeys(self):
        fields = {"hotkey_ptt": self._ptt, "hotkey_toggle": self._toggle}
        # Unverändertes bleibt, wie es ist, auch wenn es von Hand eingetragen und hier nicht wählbar wäre
        new = {name: self._base[name] for name in fields}
        try:
            for name, variable in fields.items():
                if variable.get().strip() != hotkey.label(self._base[name]):
                    new[name] = hotkey.parse_key(variable.get())
            if any(new[name] != self._base[name] for name in fields):
                hotkey.check_pair(new["hotkey_ptt"] or "", new["hotkey_toggle"] or "")
        except ValueError as exc:
            raise _Problem("aufnahme", str(exc)) from None
        return new

    # ---- Speichern ----

    def save(self, then=lambda: None, confirmed=False, drop_keys=(), drop_recordings=False):
        """Speichert Einstellungen und neue Keys, danach then(). Schlägt etwas fehl, bleibt das
        Fenster offen und sagt es.

        Zieht ein Anbieter auf einen anderen Rechner um, verschwindet sein alter Key aus der Ablage,
        bevor die neue Adresse gilt: Ein Diktat dazwischen schickt ihn sonst dorthin.
        """
        if self.saving:
            return
        self._end_capture()
        self._answered()
        now = load_config()
        for name, editor in (("dictionary", self.dictionary), ("snippets", self.snippets)):
            editor.merge(now[name], self._base[name])  # was von anderer Seite dazukam, bleibt
            self._base[name] = now[name]
        try:
            changes, keys = self._changes(repair=True), self._new_keys()
            for name, key in keys.items():
                if not (key.isascii() and key.isprintable()):
                    raise _Problem("erkennung" if name == "mistral" else "glaettung",
                                   f"Der Key für {self._labels[name]} enthält Zeichen, die in keinem Key vorkommen")
        except _Problem as problem:
            self.show_page(problem.page)
            self._say(str(problem), ERROR)
            return
        if not changes and not keys:
            self._say("Es gibt nichts zu speichern.", MUTED)
            then()
            return
        lost = self._history.recordings()
        if lost and not drop_recordings and changes.get("history") is False and not now["history"] and not history_is_off():
            # Bisher war der Verlauf nur vorsichtshalber aus, gespeichert hieße es: vom Nutzer abgeschaltet
            self._ask(f"Speicherst du mit Verlauf aus, {'wird' if lost == 1 else 'werden'} beim Beenden {lost} gesicherte "
                      f"Aufnahme{'' if lost == 1 else 'n'} gelöscht.",
                      ("Verlauf einschalten", lambda: (self._keep_history.set(True), self.save(then, confirmed, drop_keys))),
                      ("Aufnahmen löschen", lambda: self.save(then, confirmed, drop_keys, True)))
            return
        moved = self._moved(changes)
        unsure = [name for name in moved if name not in keys and self._connections[name].key_saved is not False]
        if unsure and not confirmed:
            names = ", ".join(self._labels[name] for name in unsure)
            self._ask(f"Neue Adresse für „{names}“: Soll der gespeicherte API-Key künftig dorthin gehen?",
                      ("Key löschen", lambda: self.save(then, True, unsure, drop_recordings)),
                      ("Key dorthin senden", lambda: self.save(then, True, (), drop_recordings)))
            return
        self._set_saving(True)
        self._sent = self._entered()
        old = [name for name in moved if name in keys or name in drop_keys]
        if old:
            self._background(lambda: _take_keys(old), lambda taken: self._store(changes, keys, taken, then), always=True)
        else:
            self._store(changes, keys, {}, then)

    def _moved(self, changes):
        """Anbieter, deren Adresse künftig auf einen anderen Rechner zeigt als jetzt."""
        cfg = load_config()
        new = {**cfg, "provider_urls": changes.get("provider_urls", cfg["provider_urls"])}
        return [name for name in providers.PROVIDERS if _origin(name, cfg) != _origin(name, new)]

    def _store(self, changes, keys, taken, then):
        """taken: {Anbieter: alter Key}, die schon aus der Ablage genommen sind; None, wenn das nicht ging."""
        if taken is None:
            self._saved_not("Der bisherige Key ließ sich nicht löschen. Es wurde nichts gespeichert.")
            return
        try:
            stored = not changes or save_settings(changes)
        except Exception as exc:  # sonst bliebe es für immer bei "Speichere …"
            log.error("Speichern gescheitert (%s)", type(exc).__name__)
            stored = False
        if not stored:
            text = "Die Einstellungen ließen sich nicht speichern (settings.json), Details in app.log."
            self._background(lambda: _put_keys(taken), lambda _result: self._saved_not(text), always=True)
        elif keys:
            self._background(lambda: _put_keys(keys), lambda stored: self._saved(changes, keys, stored or {}, taken, then),
                             always=True)
        else:
            self._saved(changes, {}, {}, taken, then)

    def _saved(self, changes, keys, stored, taken, then):
        self._settle()
        self._set_saving(False)
        for name in {*keys, *taken}:
            connection = self._connections[name]
            connection.key_saved = stored.get(name, False)
            if connection.key_saved and connection.new_key() == keys[name]:
                connection.key.set("")
        self._show_provider()
        self._on_saved(changes)
        failed = [self._labels[name] for name in keys if not stored.get(name)]
        if failed:
            self._saved_not(f"Der Key für {', '.join(failed)} ließ sich nicht speichern (Windows-Anmeldeinformationen).")
            return
        text = "Gespeichert, gilt ab dem nächsten Diktat."
        if "input_device" in changes:
            text += " Das Mikrofon wechselt erst, wenn du die App neu startest."
        if settings_problem():
            text += f" Noch offen: {settings_problem()}."
        self._say(text, WARN if settings_problem() or "input_device" in changes else OK)
        then()
        self._go_on()

    def _saved_not(self, text):
        self._leave_next = None  # erst muss der Fehler zu sehen sein
        self._set_saving(False)
        self._say(text, ERROR)
        self._show_keys()
        if not self.visible:
            self._notify(f"Fehler: {text}", "error", 8000)

    def _set_saving(self, saving):
        self.saving, self._sent = saving, None
        self._show_save_button()
        if saving:
            self._say("Speichere …", MUTED)

    def _show_save_button(self):
        waits = self.notice.is_open
        self.save_button.configure(state="disabled" if self.saving or waits else "normal", fg_color=HOVER if waits else OK,
                                   text_color_disabled="#777a85" if waits else "#3c5a4a")

    def _go_on(self):
        """Holt das Schließen nach, das während des Speicherns warten musste."""
        then, self._leave_next = self._leave_next, None
        if then:
            self.leave(then)

    # ---- Hinweis zu OpenRouter ----

    def _provider_picked(self, _label=None):
        """Auswahl in der Liste. OpenRouter gilt erst nach "Verstanden": Bis dahin steht im Fenster weiter der
        vorige Anbieter, also geht nichts hinaus und wird nichts gespeichert."""
        if self._needs_consent():
            self._provider_label.set(self._labels[self._shown_provider])
        else:
            self._show_provider()

    @property
    def _uses_openrouter(self):
        """Mit dem Anbieter und der Adresse, die gerade im Fenster stehen."""
        return providers.uses_openrouter(self._provider, {"provider_urls": self._urls(self._base)})

    def _needs_consent(self):
        """Öffnet den Hinweis, wenn der Text an OpenRouter ginge und das noch nicht bestätigt ist."""
        if self._accepted or not self._uses_openrouter:
            return False
        self._asked_for = self._provider
        self.notice.open()
        return True

    def _accept(self):
        self._accepted = True
        self.notice.close()
        self._provider_label.set(self._labels[self._asked_for])
        self._show_provider()
        self._say("Zum Übernehmen speichern.", MUTED)

    def _decline(self):
        self.notice.close()
        if self._uses_openrouter:  # stand schon so in der Datei, oder die Adresse ist neu eingetippt
            cfg = {"provider_urls": self._urls(self._base)}
            names = (self._base["provider"], DEFAULTS["provider"], *providers.PROVIDERS)
            other = next(name for name in names if name in self._labels and not providers.uses_openrouter(name, cfg))
            self._provider_label.set(self._labels[other])
            self._show_provider()
            self._say(f"Hier steht jetzt {self._provider_label.get()}. Das gilt erst, wenn du speicherst.", WARN)

    # ---- API-Keys und Verbindung ----

    def _delete_key(self, name):
        def delete():
            self._answered()
            if not self.saving:
                self._set_saving(True)  # ein neuer Key darf dem Löschen nicht zuvorkommen
                self._background(lambda: secrets.delete_key(name), deleted, always=True)

        def deleted(gone):
            if not gone:
                self._saved_not(f"Der Key für {self._labels[name]} ließ sich nicht löschen, Details in app.log.")
                return
            self._set_saving(False)
            self._connections[name].key_saved = False
            self._say(f"Key für {self._labels[name]} gelöscht.", OK)
            self._show_keys()
            self._go_on()

        self._ask(f"API-Key für {self._labels[name]} wirklich löschen?", ("Key löschen", delete))

    def _forget_request(self):
        """Anbieter, Adresse oder Key haben sich geändert: Laufende Anfragen und ihre Meldungen gelten
        nicht mehr."""
        self._forget_test()
        self._listing += 1
        self._show_models()

    def _forget_test(self):
        """Der Verbindungstest gilt auch dann nicht mehr, wenn sich nur das Modell ändert."""
        self._request += 1
        self.test_button.configure(state="normal")
        self.connection_note.configure(text="")

    def _ask_provider(self, job, done):
        """job(Anbieter, cfg, key) im Hintergrund mit dem, was im Fenster steht, danach done(Ergebnis, Zusatz).
        Der Zusatz gehört hinter die Meldung. Das Ergebnis ist None, wenn etwas Unerwartetes schiefging."""
        name, cfg = self._provider, load_config()
        new = {**cfg, "provider_urls": self._urls(cfg), "openrouter_accepted": self._accepted}
        typed = self._connections[name].new_key()

        def ask():
            key, note = typed, ""
            if not typed:
                stored, key = secrets.server_and_key(name, cfg)
                if key and _origin(name, stored) != _origin(name, new):  # er gehört zur gespeicherten Adresse
                    key = ""
                    note = ". Gefragt wurde ohne Key: Der gespeicherte geht erst an die neue Adresse, wenn du das erlaubst."
            return job(name, new, key or ""), note

        self._background(ask, lambda answer: done(*(answer or (None, ""))))

    def _test_connection(self):
        if self._needs_consent():
            return
        model = self._connections[self._provider].model.get().strip()
        if self._provider == "custom" and not model:
            self.connection_note.configure(text="Trag zuerst den Namen des Modells ein.", text_color=ERROR)
            return
        self._forget_test()
        request = self._request
        self.test_button.configure(state="disabled")
        self.connection_note.configure(text="Frage an …", text_color=MUTED)

        def done(result, extra):
            if request == self._request:
                self._forget_test()
                worked, text = result or (False, "Fehler, Details in app.log")
                self.connection_note.configure(text=text + extra, text_color=OK if worked else ERROR)

        self._ask_provider(lambda name, cfg, key: providers.test_connection(name, model, cfg, key), done)

    def _models_wanted(self):
        """Die Modell-Liste klappt auf, durch einen Klick oder weil der Nutzer ins Feld tippt. Ist noch keine da,
        wird sie jetzt geladen, vorher nie."""
        if self._needs_consent():
            return
        connection = self._connections[self._provider]
        if connection.models or self._listing_runs:
            return
        if self._provider != "custom" and connection.key_saved is False and not connection.new_key():
            self._show_models("Mit einem API-Key steht hier die Liste der Modelle.")
        else:
            self._load_models()

    def _free_switched(self):
        """Knopf "Nur kostenlose". Er ändert nur, was die Liste zeigt, nie das gewählte Modell."""
        if self.free_button.on and self._needs_consent():
            self.free_button.set(False)
            return
        was_open = self.model_box.is_open
        self._show_model_note()
        self._show_models(runs=self._listing_runs, note="Lade Modelle …" if self._listing_runs else "")
        if self.free_button.on:
            self.model_box.open()
        if was_open:
            self._models_wanted()  # das meldet eine offene Liste nicht noch einmal

    def _is_free(self, model):
        connection = self._connections["openrouter"]
        return model in connection.free if model in connection.models else providers.sounds_free(model)

    def _load_models(self):
        connection = self._connections[self._provider]
        self._listing += 1
        listing = self._listing
        self._show_models("Lade Modelle …", runs=True)

        def job(name, cfg, key):
            try:
                return providers.find_models(name, cfg, key)
            except providers.ProviderError as exc:
                return str(exc)

        def done(result, extra):
            if listing != self._listing:
                return
            if isinstance(result, dict):
                connection.models, connection.free = list(result), {model for model in result if result[model]}
                self._show_model_note()
                self._show_models(extra.removeprefix(". ") if result else "Keine Modelle gefunden" + extra)
            else:
                self._show_models((result or "Fehler, Details in app.log") + extra, error=True)

        self._ask_provider(job, done)

    def _show_models(self, note="", error=False, runs=False):
        """Füllt die Modell-Liste. Die Vorgabe des Anbieters steht auch ohne geladene Liste schon darin."""
        self._listing_runs = runs
        if self._loading:
            return
        name = self._provider
        default = providers.PROVIDERS[name].model
        loaded = self._connections[name].models
        models = loaded or [default] * bool(default)
        free = {model: "kostenlos" for model in models if self._is_free(model)} if name == "openrouter" else {}
        if name == "openrouter" and self.free_button.on:
            models = list(free)
            if loaded and not free:
                note = note or "Keine kostenlosen Modelle gefunden."
        if loaded and not note and not providers.PROVIDERS[name].list_checks_key:
            note = "Ob der Key stimmt, zeigt erst „Verbindung testen“."
        action = "" if runs else "Liste neu laden" if loaded else "Noch einmal versuchen" if error else ""
        self.model_box.show(models, default if default in models else "", note, error, action, free)

    def _close_lists(self):
        for box in (self.provider_box, self.model_box, self.mic_box):
            box.close()

    # ---- Hotkey durch Tastendruck ----

    def _start_capture(self, variable, button):
        """Solange gewartet wird, sind die Hotkeys der App durchlässig, sonst käme F8 hier nie an."""
        if self._captured:
            self._end_capture()
            return
        if self._get_state() != "idle":
            self._say("Erst das laufende Diktat beenden.", WARN)
            return
        self._hotkeys.paused = True
        self._captured, self._key_seen = (variable, button), False
        button.configure(text="Jetzt drücken …", text_color=WARN)
        self._say("Drück die neue Taste. Esc bricht ab.", MUTED)
        self.win.focus_set()
        self._capture_job = self.win.after(CAPTURE_MS, self._end_capture)

    def _key_pressed(self, event):
        if self.notice.is_open:
            free = not self.notice.enter_held and not self._question and self._get_state() != "recording"
            if event.keysym in ENTER and free:
                self._accept()
            return "break"  # auch Tab: Die Felder dahinter sind nicht dran
        if not self._captured:
            return None
        if self._key_seen or event.keysym.startswith(MODIFIER_KEYS):
            return "break"
        names = [name for name, bit in (("ctrl", CONTROL), ("shift", SHIFT), ("alt", ALT)) if event.state & bit]
        try:
            self._captured[0].set(hotkey.label(hotkey.parse_key("+".join([*names, event.keysym.lower()]))))
        except ValueError as exc:
            self._say(f"{exc}.", ERROR)
            return "break"
        self._key_seen = True  # erst nach dem Loslassen ist Schluss: Eine gehaltene Taste wiederholt sich
        self._say("Übernommen. Zum Anwenden speichern.", MUTED)
        return "break"

    def _key_released(self, event):
        if event.keysym in ENTER:
            self.notice.enter_held = False
        if self._key_seen:
            self._end_capture()

    def _end_capture(self):
        if not self._captured:
            return
        self._hotkeys.paused = False
        self._captured[1].configure(text="Taste drücken", text_color=TEXT)
        self._captured, self._key_seen = None, False
        self.win.after_cancel(self._capture_job)

    # ---- Verlauf ----

    def show_history(self):
        """Bringt die Liste auf den Stand des Verlaufs. Die App ruft das nach jedem Diktat auf."""
        if self.visible:
            self._list_history()

    def _list_history(self):
        chosen = self._chosen_entry()
        self._entries = self._history.entries()
        self.history_list.delete(0, "end")
        for i, entry in enumerate(self._entries):
            failure = self._failure(entry)
            text = failure or " ".join(entry.text.split())
            self.history_list.insert("end", f" {_when(entry.time)}   {text[:120]}")
            if failure:
                self.history_list.itemconfigure(i, foreground=ERROR, selectforeground=ERROR)
        index = next((i for i, e in enumerate(self._entries) if chosen and e.id == chosen.id), 0)
        if self._entries:
            self.history_list.selection_set(index)
        self._show_entry()

    def _failure(self, entry):
        if entry.status == UNRECOGNIZED:
            return "Nicht erkannt" if self._history.has_audio(entry) else "Nicht erkannt, Aufnahme gelöscht"
        return "Nicht eingefügt" if entry.status == UNPASTED else ""

    def _chosen_entry(self):
        chosen = self.history_list.curselection()
        return self._entries[chosen[0]] if chosen and chosen[0] < len(self._entries) else None

    def _show_entry(self, _event=None):
        entry = self._chosen_entry()
        failure = self._failure(entry) if entry else ""
        if failure and (entry.status == UNPASTED or self._history.has_audio(entry)):
            failure += ". Zurückholen: im Tray „Letztes Diktat erneut versuchen“"
        self.history_note.configure(text=failure or ("" if entry else "Noch keine Diktate."),
                                    text_color=ERROR if failure else MUTED)
        self.history_text.configure(state="normal")
        self.history_text.delete("1.0", "end")
        self.history_text.insert("1.0", entry.text if entry else "")
        self.history_text.configure(state="disabled")
        self.copy_button.configure(state="normal" if entry and entry.text else "disabled")
        self.delete_button.configure(state="normal" if entry else "disabled")
        self.clear_button.configure(state="normal" if self._entries else "disabled")

    def _copy_entry(self):
        try:
            copy_text(self._chosen_entry().text)
            self._say("Text liegt in der Zwischenablage.", OK)
        except Exception as exc:
            log.error("Kopieren gescheitert (%s)", type(exc).__name__)
            self._say("Kopieren hat nicht geklappt, versuch es noch einmal.", ERROR)

    def _delete_entries(self, delete, text):
        """Nicht während einer Verarbeitung: Das Diktat, das gerade läuft, steht schon im Verlauf."""
        self._answered()
        if self._get_state() == "transcribing":
            self._say("Gerade wird ein Diktat verarbeitet. Lösch danach noch einmal.", WARN)
            return
        gone = delete()
        self._say(text if gone else "Nicht alles ließ sich löschen, Details in app.log.", OK if gone else ERROR)
        self._list_history()
        self._on_saved({})

    # ---- Fußzeile ----

    def _say(self, text, color=MUTED):
        self.status.configure(text=text or "", text_color=color)

    def _ask(self, text, *choices):
        """Rückfrage in der Fußzeile. choices: (Beschriftung, Aktion), die erste ist hervorgehoben."""
        self._answered()
        self._say(text, WARN)
        self.save_button.pack_forget()
        self._question = lambda: (self._answered(), self._say(""))
        self._answers = [self._button(self.buttons, "Abbrechen", self._question)]
        for i, (label, action) in reversed(list(enumerate(choices))):
            self._answers.append(self._button(self.buttons, label, action, primary=i == 0))
        for button in self._answers:
            button.pack(side="right", padx=(8, 0))
        self._fit_status(self._answers)

    def _answered(self):
        """Räumt eine offene Rückfrage weg."""
        if self._question:
            self._question = None
            for button in self._answers:
                button.pack_forget()
                self.win.after(500, button.destroy)  # nicht sofort: Seine Klick-Animation läuft noch
            self.save_button.pack(side="right")
            self._fit_status([self.save_button])

    def _fit_status(self, buttons):
        """Der Text bekommt, was die Knöpfe daneben übrig lassen."""
        self.status.configure(wraplength=FOOTER_WIDTH - 12 - sum(button.cget("width") + 8 for button in buttons))

    # ---- Aufbau ----

    def _build(self):
        self.win.grid_columnconfigure(1, weight=1)
        self.win.grid_rowconfigure(0, weight=1)
        nav = ctk.CTkFrame(self.win, width=NAV_WIDTH, fg_color=SURFACE, corner_radius=0)
        nav.grid(row=0, column=0, rowspan=2, sticky="ns")
        nav.grid_propagate(False)
        nav.pack_propagate(False)
        ctk.CTkLabel(nav, text="Einstellungen", font=self._bold, text_color=TEXT, anchor="w").pack(
            fill="x", padx=21, pady=(24, 14))

        self._build_footer()
        self.notice = _Notice(self)
        self._pages, self._nav = {}, {}
        for name, label, build in (
                ("erkennung", "Erkennung", self._build_recognition), ("glaettung", "Glättung", self._build_polish),
                ("aufnahme", "Aufnahme", self._build_recording), ("woerterbuch", "Wörterbuch", self._build_dictionary),
                ("snippets", "Snippets", self._build_snippets), ("verlauf", "Verlauf", self._build_history)):
            self._nav[name] = ctk.CTkButton(
                nav, text=label, anchor="w", height=36, corner_radius=8, font=self._font, text_color=TEXT,
                fg_color="transparent", hover_color=HOVER, command=lambda name=name: self.show_page(name))
            self._nav[name].pack(fill="x", padx=12, pady=2)
            # Auf sehr kleinen Bildschirmen muss man rollen können
            page = (ctk.CTkFrame if self._height >= 600 else ctk.CTkScrollableFrame)(self.win, fg_color=BG, corner_radius=0)
            page.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(page, text=label, font=self._title, text_color=TEXT, anchor="w").pack(fill="x", pady=(0, 14))
            build(page)
            self._pages[name] = page
        self.show_page("erkennung")

    def show_page(self, name):
        self._end_capture()
        self._close_lists()
        self.page = name
        for other, page in self._pages.items():
            self._nav[other].configure(fg_color=HOVER if other == name else "transparent")
            if other == name:
                page.grid(row=0, column=1, sticky="nsew", padx=MARGIN, pady=(22, 8))
            else:
                page.grid_forget()
        self.notice.close()  # die Fußzeile kann hierher schicken, dann muss die Seite zu sehen sein
        self._check_provider()

    def _check_provider(self):
        """Steht OpenRouter ohne Zustimmung in der Datei, kommt der Hinweis, sobald man bei "Glättung" ist."""
        if self.page == "glaettung":
            self._needs_consent()

    def _build_footer(self):
        footer = self.footer = ctk.CTkFrame(self.win, fg_color=BG, corner_radius=0)
        footer.grid(row=1, column=1, sticky="ew", padx=MARGIN, pady=(8, 20))
        footer.grid_columnconfigure(0, weight=1)
        tk.Frame(footer, height=1, bg=HOVER).grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 14))
        self.status = self._note(footer, "")
        self.status.grid(row=1, column=0, sticky="w")
        self.buttons = ctk.CTkFrame(footer, fg_color="transparent")
        self.buttons.grid(row=1, column=1, sticky="e", padx=(12, 0))
        self.save_button = self._button(self.buttons, "Speichern", self.save, primary=True)
        self.save_button.pack(side="right")
        self._fit_status([self.save_button])

    def _build_recognition(self, page):
        self._note(page, "Macht aus deiner Stimme Text, möglichst so, wie du es gesagt hast. „Äh“ und Versprecher bleiben "
                         "meist stehen, die räumt erst die Glättung auf.").pack(anchor="w", pady=(0, 8))
        self._example(page, "Du sagst:", "treffen wir uns um zwei äh nein um drei", SPOKEN)
        for value, label, text in (
                ("local", "Auf diesem Rechner", "Die Tonaufnahme bleibt hier. Kostenlos, geht auch ohne Internet."),
                ("mistral", "Mistral (Cloud)", "Deine Tonaufnahme geht über das Internet an Mistral. Das kostet laut "
                                               "Preisseite 0,0035 $ je Minute.")):
            ctk.CTkRadioButton(page, text=label, variable=self._asr, value=value, font=self._bold, text_color=TEXT,
                               fg_color=OK, hover_color=OK, border_color=MUTED).pack(anchor="w")
            self._note(page, text).pack(anchor="w", padx=(30, 0), pady=(2, 16))
        self.asr_note = self._note(page, "")
        self.asr_note.pack(anchor="w", pady=(0, 18))
        self._mistral_key = _KeyField(self, page, "API-Key für die Mistral-Erkennung", "mistral")
        self._note(page, "Dieser Key gilt für die Erkennung, egal welchen Anbieter du bei der Glättung wählst. "
                         "Glättest du auch mit Mistral, ist es derselbe.").pack(anchor="w", pady=(10, 0))

    def _build_polish(self, page):
        self._switch(page, "Text glätten", self._polish).pack(anchor="w")
        self._note(page, "Räumt den erkannten Text auf: setzt Satzzeichen und streicht „äh“ und Versprecher. Dafür geht der "
                         "Text an den Anbieter, die Tonaufnahme nicht. Ohne Key wird er ungeglättet eingefügt.").pack(
            anchor="w", pady=(4, 8))
        self._example(page, "Erkannt:", SPOKEN, "Treffen wir uns um drei?")
        self._label(page, "Anbieter")
        self.provider_box = SelectBox(page, self._provider_label, self._labels.values(), width=280,
                                      command=self._provider_picked)
        self.provider_box.pack(anchor="w", pady=(0, 12))
        self.provider_note = self._note(page, "Dein Text geht an OpenRouter und von dort an den Betreiber des Modells. "
                                              "Je nach Betreiber kann er dort gespeichert oder zum Training genutzt werden.")
        self._url_box = ctk.CTkFrame(page, fg_color="transparent")
        self._label(self._url_box, "Basis-Adresse")
        self.url_entry = self._entry(self._url_box)
        self.url_entry.pack(fill="x")
        self.url_note = self._note(self._url_box, "")
        self.url_note.pack(anchor="w", pady=(2, 10))
        self._polish_key = _KeyField(self, page, "API-Key", "mistral")
        self._after_url = self._polish_key.frame
        self._label(page, "Modell", pady=(12, 4))
        row = ctk.CTkFrame(page, fg_color="transparent")
        row.pack(fill="x")
        row.grid_columnconfigure(0, weight=1)
        self.free_button = ToggleButton(row, "Nur kostenlose", self._free_switched)
        self.model_box = SelectBox(row, self._connections["mistral"].model, editable=True,
                                   on_open=self._models_wanted, on_action=self._load_models)
        self.model_box.grid(row=0, column=0, sticky="ew")
        self.paid_note = self._note(page, "Gewählt ist noch ein kostenpflichtiges Modell.")
        self.paid_note.configure(text_color=WARN)
        self.model_note = self._note(page, "")
        self.model_note.pack(anchor="w", pady=(2, 12))
        row = ctk.CTkFrame(page, fg_color="transparent")
        row.pack(fill="x")
        self.test_button = self._button(row, "Verbindung testen", self._test_connection)
        self.test_button.pack(side="left")
        self.connection_note = self._note(row, "", width=460)
        self.connection_note.pack(side="left", padx=(12, 0))

    def _build_recording(self, page):
        self._label(page, "Mikrofon")
        self.mic_box = SelectBox(page, self._mic, [STANDARD_MIC], width=460)
        self.mic_box.pack(anchor="w")
        self.mic_note = self._note(page, "Ein anderes Mikrofon gilt erst, wenn du die App neu startest. Neu angeschlossene "
                                         "Geräte stehen auch erst dann in der Liste.")
        self.mic_note.pack(anchor="w", pady=(4, 18))
        self.capture_buttons = {}
        for name, label, variable, text in (
                ("hotkey_ptt", "Taste zum Halten", self._ptt,
                 "Aufnahme läuft, solange du sie hältst. Leer schaltet sie ab."),
                ("hotkey_toggle", "Taste zum Umschalten", self._toggle,
                 "Einmal drücken startet, noch einmal beendet. Leer schaltet sie ab.")):
            self._label(page, label)
            row = ctk.CTkFrame(page, fg_color="transparent")
            row.pack(anchor="w")
            self._entry(row, variable, width=250).pack(side="left")
            button = self._button(row, "Taste drücken", None, width=140)
            button.configure(command=lambda v=variable, b=button: self._start_capture(v, b))
            button.pack(side="left", padx=(8, 0))
            self.capture_buttons[name] = button
            self._note(page, text).pack(anchor="w", pady=(4, 14))
        self._note(page, "Möglich sind F1 bis F24. Sie gelten sofort nach dem Speichern und sind dann in allen Programmen "
                         "belegt. Eine Kombination geht nur über settings.json und kommt auch im aktiven Programm an.").pack(
            anchor="w", pady=(0, 18))
        self._label(page, "Längste Aufnahme in Minuten")
        self._entry(page, self._minutes, width=100).pack(anchor="w")
        self._note(page, "Danach endet die Aufnahme von selbst und wird eingefügt.").pack(anchor="w", pady=(4, 0))

    def _build_dictionary(self, page):
        self._note(page, "Namen und Fachwörter in deiner Schreibweise. Glättung und Mistral-Erkennung bekommen diese Liste "
                         "mitgeschickt.").pack(anchor="w", pady=(0, 12))
        self.dictionary = _ListEditor(self, page, "woerterbuch", main="write", other="heard",
                                      labels=("So soll es geschrieben sein", "So wird es gehört (mit Komma trennen)"))

    def _build_snippets(self, page):
        self._note(page, "Du sagst den Auslöser, eingefügt wird der Text dazu, genau so wie er hier steht. Er bleibt auf "
                         "diesem Rechner.").pack(anchor="w", pady=(0, 12))
        self.snippets = _ListEditor(self, page, "snippets", main="trigger", other="text",
                                    labels=("Auslöser", "Text"), unique=True)

    def _build_history(self, page):
        self._entries = []
        self._switch(page, "Verlauf führen", self._keep_history).pack(anchor="w")
        self._note(page, "Die letzten 100 Diktate, nur auf diesem Rechner. Ausgeschaltet kommt nichts Neues dazu, "
                         "und die App löscht beim Beenden gesicherte Aufnahmen. Vorhandene Texte bleiben, bis du sie "
                         "löschst.").pack(
            anchor="w", pady=(4, 12))
        frame, self.history_list = self._listbox(page)
        frame.pack(fill="both", expand=True)
        self.history_list.bind("<<ListboxSelect>>", self._show_entry)
        self.history_note = self._note(page, "")
        self.history_note.pack(anchor="w", pady=(8, 4))
        self.history_text = self._textbox(page, height=110)
        self.history_text.pack(fill="x")
        row = ctk.CTkFrame(page, fg_color="transparent")
        row.pack(fill="x", pady=(10, 0))
        self.copy_button = self._button(row, "Kopieren", self._copy_entry)
        self.copy_button.pack(side="left")
        self.delete_button = self._button(row, "Löschen", lambda: self._delete_entries(
            lambda: self._history.delete(self._chosen_entry().id), "Diktat gelöscht."))
        self.delete_button.pack(side="left", padx=(8, 0))
        self.clear_button = self._button(row, "Alle löschen", lambda: self._ask(
            "Alle Diktate und gesicherten Aufnahmen löschen? Das lässt sich nicht rückgängig machen.",
            ("Endgültig löschen", lambda: self._delete_entries(self._history.clear, "Verlauf gelöscht."))))
        self.clear_button.pack(side="right")

    def _show_provider(self):
        """Stellt den Bereich Glättung auf den gewählten Anbieter um."""
        name = self._shown_provider = self._provider
        connection, own = self._connections[name], _text(self._base["provider_urls"], name)
        self._polish_key.set_provider(name)
        self.model_box.set_variable(connection.model)
        default = providers.PROVIDERS[name].model
        self.model_box.set_hint(f"Vorgabe: {default}" if default else "Name des Modells")
        self._forget_request()
        if name == "openrouter":
            self.free_button.grid(row=0, column=1, padx=(8, 0))
        else:
            self.free_button.grid_forget()
        self._show_model_note()
        self.url_entry.configure(textvariable=connection.url)
        if name == "custom":
            text, color = f"OpenAI-kompatibler Server. Leer lassen für Ollama auf diesem Rechner: {LOCAL_URL}", MUTED
        else:
            text, color = f"Weicht von der üblichen Adresse ab. Leer lassen für {providers.PROVIDERS[name].url}", WARN
        self.url_note.configure(text=text, text_color=color)
        if name == "custom" or own:
            self._url_box.pack(fill="x", before=self._after_url)
        else:
            self._url_box.pack_forget()
        self._show_provider_note()
        self._show_keys()
        self._check_provider()

    def _show_model_note(self):
        """Was unter dem Modell steht: die Vorgabe oder was bei kostenlosen Modellen gilt."""
        if self._loading:
            return
        name = self._provider
        connection, default = self._connections[name], providers.PROVIDERS[name].model
        chosen, only_free = connection.model.get().strip() or default, name == "openrouter" and self.free_button.on
        free = name == "openrouter" and self._is_free(chosen)
        if only_free or free:
            text = ("Kostenlose Modelle: Der Betreiber darf deinen Text in der Regel zum Training nutzen. Das musst du im "
                    "OpenRouter-Konto unter Datenschutz erlauben. Ohne gekauftes Guthaben gehen 50 Anfragen am Tag.")
        elif default:
            text = f"Leer lassen für die Vorgabe {default}."
        else:
            text = "Name des Modells auf deinem Server, zum Beispiel aus „ollama list“."
        self.model_note.configure(text=text)
        # Halb Getipptes ist noch kein Modell, dazu lässt sich nichts sagen
        if only_free and not free and (chosen == default or chosen in connection.models or not connection.models):
            self.paid_note.pack(anchor="w", pady=(2, 0), before=self.model_note)
        else:
            self.paid_note.pack_forget()

    def _show_provider_note(self):
        if self._loading:
            return
        shown = self._uses_openrouter
        self.provider_box.pack_configure(pady=(0, 4 if shown else 12))
        if shown:
            self.provider_note.pack(anchor="w", pady=(0, 12), after=self.provider_box)
        else:
            self.provider_note.pack_forget()

    def _show_keys(self):
        if self._loading:
            return
        self._mistral_key.refresh()
        self._polish_key.refresh()
        mistral = self._connections["mistral"]
        if self._asr.get() != "mistral":
            text, color = "", MUTED
        elif mistral.key_saved is False and not mistral.new_key():
            text, color = "Ohne Mistral-Key wird weiter auf diesem Rechner erkannt. Trag unten einen ein.", WARN
        else:
            text, color = "Ohne Key oder wenn Mistral ausfällt, wird dieselbe Aufnahme auf diesem Rechner erkannt.", MUTED
        own = _text(self._base["provider_urls"], "mistral")
        if own and self._asr.get() == "mistral":
            text, color = f"{text} Als Adresse ist {own} eingetragen.", WARN
        self.asr_note.configure(text=text, text_color=color)

    # ---- Bausteine ----

    def _label(self, master, text, pady=(0, 4)):
        ctk.CTkLabel(master, text=text, font=self._bold, text_color=TEXT, anchor="w", height=22).pack(anchor="w", pady=pady)

    def _note(self, master, text, width=640):
        return ctk.CTkLabel(master, text=text, font=self._small, text_color=MUTED, anchor="w", justify="left",
                            wraplength=width, height=20)

    def _example(self, master, label, before, after):
        """Eine Zeile Beispiel: was hineingeht und was herauskommt."""
        box = ctk.CTkFrame(master, fg_color=SURFACE, corner_radius=8)
        box.pack(anchor="w", pady=(0, 14))
        for text, color, gap in ((label, MUTED, (12, 6)), (before, TEXT, 0), ("→", OK, 8), (after, TEXT, (0, 12))):
            ctk.CTkLabel(box, text=text, font=self._small, text_color=color, height=20).pack(side="left", padx=gap, pady=6)

    def _button(self, master, text, command, primary=False, width=0):
        colors = {"fg_color": HOVER, "hover_color": EDGE, "text_color": TEXT, "text_color_disabled": "#777a85"}
        if primary:
            colors = {"fg_color": OK, "hover_color": "#83e0b0", "text_color": "#10231a", "text_color_disabled": "#3c5a4a"}
        font = self._bold if primary else self._font
        return ctk.CTkButton(master, text=text, command=command, height=34, width=width or font.measure(text) + 32,
                             corner_radius=8, font=font, **colors)

    def _entry(self, master, variable=None, width=200, **options):
        return ctk.CTkEntry(master, textvariable=variable, width=width, height=34, corner_radius=8, border_width=1,
                            font=self._font, fg_color=FIELD, border_color=EDGE, text_color=TEXT, **options)

    def _textbox(self, master, height):
        return ctk.CTkTextbox(master, height=height, corner_radius=8, border_width=1, font=self._font, fg_color=FIELD,
                              border_color=EDGE, text_color=TEXT, wrap="word")

    def _switch(self, master, text, variable):
        return ctk.CTkSwitch(master, text=text, variable=variable, font=self._bold, text_color=TEXT, progress_color=OK,
                             fg_color=EDGE, button_color=TEXT, button_hover_color=TEXT)

    def _listbox(self, master):
        """(Rahmen, Liste). Die Liste von Tk bleibt auch mit Hunderten Einträgen schnell, dafür muss sie
        hier selbst mitskalieren."""
        frame = ctk.CTkFrame(master, fg_color=FIELD, border_color=EDGE, border_width=1, corner_radius=8)
        box = tk.Listbox(frame, activestyle="none", exportselection=False, borderwidth=0, highlightthickness=0, bg=FIELD,
                         fg=TEXT, selectbackground=HOVER, selectforeground=TEXT, height=4, width=10)
        bar = ctk.CTkScrollbar(frame, command=box.yview, button_color=EDGE, button_hover_color=MUTED)

        def scrolled(first, last):
            bar.set(first, last)
            if float(first) <= 0 and float(last) >= 1:  # alles zu sehen
                bar.pack_forget()
            else:
                bar.pack(side="right", fill="y", padx=(0, 4), pady=6, before=box)

        box.configure(yscrollcommand=scrolled)
        box.pack(side="left", fill="both", expand=True, padx=8, pady=8)

        def scaled(widget_scale, _window_scale):
            box.configure(font=("Segoe UI", -round(14 * widget_scale)))

        ctk.ScalingTracker.add_widget(scaled, box)
        scaled(ctk.ScalingTracker.get_widget_scaling(box), None)
        return frame, box


def _enter_is_down():
    return bool(ctypes.windll.user32.GetKeyState(VK_RETURN) & 0x8000)


class _Notice:
    """Karte über dem Inhalt des Fensters: wohin der Text bei OpenRouter geht. Nur gezeichnet, ohne grab: Hotkeys,
    Pille und Aufnahme laufen weiter. Die Fußzeile bleibt frei für Meldungen und die Rückfrage beim Schließen.
    Tasten bekommt sie über SettingsWindow, egal welches Teil des Fensters gerade den Fokus hat."""

    def __init__(self, window):
        self._window = window
        self.is_open = False
        self.enter_held = False  # Enter ist noch unten, weil man damit in der Liste gewählt hat
        self._focus = None
        self.cover = ctk.CTkFrame(window.win, fg_color=BG, corner_radius=0)
        card = ctk.CTkFrame(self.cover, fg_color=SURFACE, border_color=EDGE, border_width=1, corner_radius=12)
        card.place(relx=0.5, rely=0.44, anchor="center")
        ctk.CTkLabel(card, text="Bevor du OpenRouter nutzt", font=window._title, text_color=TEXT, anchor="w").pack(
            fill="x", padx=28, pady=(24, 12))
        for text in ("Dein diktierter Text und die Schreibweisen aus deinem Wörterbuch gehen an OpenRouter und von dort an "
                     "den Betreiber des Modells, das du wählst. Je nach Betreiber kann beides dort gespeichert oder zum "
                     "Training genutzt werden.",
                     "Die Tonaufnahme geht nicht dorthin.",
                     "In den Datenschutz-Einstellungen deines OpenRouter-Kontos kannst du das einschränken."):
            ctk.CTkLabel(card, text=text, font=window._font, text_color=TEXT, anchor="w", justify="left",
                         wraplength=480).pack(fill="x", padx=28, pady=(0, 10))
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=28, pady=(12, 24))
        self.buttons = [window._button(row, "Verstanden", window._accept, primary=True),
                        window._button(row, "Abbrechen", window._decline)]
        for button in self.buttons:
            button.pack(side="right", padx=(8, 0))

    def open(self):
        if self.is_open:
            return
        window = self._window
        window._end_capture()
        window._close_lists()
        self.is_open, self.enter_held = True, _enter_is_down()
        self._focus = window.win.focus_lastfor()
        self.cover.place(x=0, y=0, relwidth=1, relheight=1)
        self.cover.lift()
        window.footer.lift()
        self.cover.focus_set()
        window._show_save_button()

    def close(self):
        if self.is_open:
            self.is_open = False
            self.cover.place_forget()
            self._focus.focus_set()
            self._window._show_save_button()


class _KeyField:
    """Verdecktes Eingabefeld für den Key eines Anbieters, mit Löschen und Stand der Ablage."""

    def __init__(self, window, master, label, name):
        self._window = window
        self.frame = ctk.CTkFrame(master, fg_color="transparent")
        self.frame.pack(fill="x")
        self.frame.grid_columnconfigure(0, weight=1)
        self._label = ctk.CTkLabel(self.frame, text=label, font=window._bold, text_color=TEXT, anchor="w", height=22)
        self._label.grid(row=0, column=0, sticky="w", pady=(0, 4))
        self.entry = window._entry(self.frame, show="•")
        self.entry.grid(row=1, column=0, sticky="ew")
        self.delete_button = window._button(self.frame, "Key löschen", lambda: window._delete_key(self.name))
        self.delete_button.grid(row=1, column=1, padx=(8, 0))
        self.note = window._note(self.frame, "")
        self.note.grid(row=2, column=0, columnspan=2, sticky="w", pady=(2, 0))
        self.name = name
        self.entry.configure(textvariable=window._connections[name].key)

    def set_provider(self, name):
        self.name = name
        self.entry.configure(textvariable=self._window._connections[name].key)
        self._label.configure(text=f"API-Key für {'deinen Server' if name == 'custom' else self._window._labels[name]}")

    def refresh(self):
        connection = self._window._connections[self.name]
        if connection.new_key():
            text, color = "Neuer Key, noch nicht gespeichert.", WARN
        elif connection.key_saved:
            text, color = "Key gespeichert. Zum Ersetzen einen neuen eingeben.", OK
        elif connection.key_saved is None:
            text, color = "Sehe in der Windows-Anmeldeinformationsverwaltung nach …", MUTED
        else:
            text, color = "Kein Key gespeichert.", MUTED
            if self.name == "custom":
                text += " Lokale Server brauchen meist keinen."
        self.note.configure(text=text, text_color=color)
        self.delete_button.configure(state="normal" if connection.key_saved else "disabled")


class _ListEditor:
    """Liste links, Felder des gewählten Eintrags rechts. Eingaben landen direkt in der Liste und mit
    "Speichern" in der Datei.

    main: Schlüssel des Hauptfelds, nach ihm heißt der Eintrag in der Liste. other: das zweite Feld,
    bei "heard" eine Liste von Wörtern, sonst mehrzeiliger Text.
    """

    def __init__(self, window, page, name, main, other, labels, unique=False):
        self._page, self._main, self._other, self._labels, self._unique = name, main, other, labels, unique
        self.items, self._before, self._chosen = [], [], None
        body = ctk.CTkFrame(page, fg_color="transparent")
        body.pack(fill="both", expand=True)
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)
        left = ctk.CTkFrame(body, fg_color="transparent", width=230)
        left.grid(row=0, column=0, sticky="ns")
        left.pack_propagate(False)
        row = ctk.CTkFrame(left, fg_color="transparent")
        row.pack(side="bottom", fill="x", pady=(10, 0))
        window._button(row, "Neu", self.new, width=108).pack(side="left")
        self.delete_button = window._button(row, "Löschen", self.delete, width=108)
        self.delete_button.pack(side="right")
        frame, self.list = window._listbox(left)
        frame.pack(fill="both", expand=True)
        self.list.bind("<<ListboxSelect>>", self._picked)

        right = ctk.CTkFrame(body, fg_color="transparent")
        right.grid(row=0, column=1, sticky="nsew", padx=(20, 0))
        window._label(right, labels[0])
        self.main = window._entry(right)
        self.main.pack(fill="x", pady=(0, 14))
        window._label(right, labels[1])
        self.other = window._textbox(right, height=110 if other == "heard" else 230)
        self.other.pack(fill="x")
        self.hint = window._note(right, "", width=390)
        self.hint.pack(anchor="w", pady=(8, 0))
        for field in (self.main, self.other):
            field.bind("<KeyRelease>", lambda _event: self.commit())
            field.bind("<FocusOut>", lambda _event: self.commit())

    def load(self, items):
        self._before = items
        self.items = copy.deepcopy(items)
        self._chosen = None
        self.list.delete(0, "end")
        for item in self.items:
            self.list.insert("end", self._title(item))
        self._show(0 if self.items else None)

    def snapshot(self):
        """Die Einträge, wie sie jetzt dastehen, ohne leere."""
        self.commit()
        return copy.deepcopy([item for item in self.items
                              if item in self._before or any(part.strip() for part in self._shown(item))])

    def merge(self, now, before):
        """Bringt die Liste auf den Stand now. Was hier seit before geändert wurde, bleibt."""
        self._before = before
        mine = self.snapshot()
        merged = now
        if mine != before:
            merged = [item for item in mine if item in now or item not in before]
            merged += [item for item in now if item not in before and item not in merged]
        self._before = now
        if merged != mine:
            chosen = self.items[self._chosen] if self._chosen is not None else None
            self.items = copy.deepcopy(merged)
            self.list.delete(0, "end")
            for item in self.items:
                self.list.insert("end", self._title(item))
            self._show(self.items.index(chosen) if chosen in self.items else 0 if self.items else None)

    def new(self):
        self.commit()
        self.items.append({self._main: "", self._other: [] if self._other == "heard" else ""})
        self.list.insert("end", self._title(self.items[-1]))
        self._show(len(self.items) - 1)
        self.main.focus_set()

    def delete(self):
        index = self._chosen
        if index is None:
            return
        self._chosen = None
        del self.items[index]
        self.list.delete(index)
        self._show(min(index, len(self.items) - 1) if self.items else None)

    def commit(self):
        """Übernimmt die Felder in den gewählten Eintrag. Unberührtes bleibt genau, wie es in der Datei stand."""
        if self._chosen is None:
            return
        item = self.items[self._chosen]
        main, other = self.main.get(), self.other.get("1.0", "end-1c")
        if (main, other) == self._shown(item):
            return
        if not isinstance(item, dict):
            item = self.items[self._chosen] = {}
        if main != self._shown(item)[0] or self._main not in item:
            item[self._main] = main
        if other != self._shown(item)[1] or self._other not in item:
            heard = [word.strip() for word in other.replace("\n", ",").split(",") if word.strip()]
            item[self._other] = heard if self._other == "heard" else other
        self.list.delete(self._chosen)
        self.list.insert(self._chosen, self._title(item))
        self.list.selection_set(self._chosen)

    def result(self):
        """Die Einträge zum Speichern. _Problem, wenn an einem geänderten etwas fehlt."""
        items = self.snapshot()
        for item in items:
            main, other = (part.strip() for part in self._shown(item))
            if item not in self._before and (not main or (self._other == "text" and not other)):
                label = self._labels[1] if main else self._labels[0]
                raise _Problem(self._page, f"Bei „{main or other[:30]}“ fehlt noch: {label}")
        names = [self._shown(item)[0].strip().casefold() for item in items]
        if self._unique and items != self._before and len(set(names)) < len(names):
            double = next(name for name in names if names.count(name) > 1)
            raise _Problem(self._page, f"Den Auslöser „{double}“ gibt es zweimal")
        return items

    def _picked(self, _event):
        chosen = self.list.curselection()
        if chosen and chosen[0] != self._chosen:
            self.commit()
            self._show(chosen[0])

    def _show(self, index):
        self._chosen = index
        self.list.selection_clear(0, "end")
        for field, text in zip((self.main, self.other), self._shown(self.items[index]) if index is not None else ("", ""),
                               strict=True):
            field.configure(state="normal")
            field.delete(0 if field is self.main else "1.0", "end")
            field.insert(0 if field is self.main else "1.0", text)
            if index is None:
                field.configure(state="disabled")
        if index is not None:
            self.list.selection_set(index)
            self.list.see(index)
        self.delete_button.configure(state="disabled" if index is None else "normal")
        self.hint.configure(text="Noch leer. Leg mit „Neu“ den ersten Eintrag an." if index is None else "")

    def _shown(self, item):
        """Die beiden Felder eines Eintrags als Text; settings.json ist auch von Hand änderbar."""
        if not isinstance(item, dict):
            return "", ""
        main, other = item.get(self._main), item.get(self._other)
        if isinstance(other, list):
            other = ", ".join(word for word in other if isinstance(word, str))
        return main if isinstance(main, str) else "", other if isinstance(other, str) else ""

    def _title(self, item):
        return " " + (" ".join(self._shown(item)[0].split()) or "(neu)")


# ---- Hilfen ----

def _text(mapping, name):
    value = mapping.get(name)
    return value.strip() if isinstance(value, str) else ""


def _minutes(seconds):
    return f"{seconds / 60:.4g}".replace(".", ",")


def _seconds(minutes):
    try:
        seconds = round(float(minutes.strip().replace(",", ".")) * 60)
    except (ValueError, OverflowError):
        seconds = 0
    if not 10 <= seconds <= 4 * 3600:
        raise _Problem("aufnahme", "Die längste Aufnahme muss zwischen 0,2 und 240 Minuten liegen")
    return seconds


def _same_device(value, wanted):
    if value is None or wanted is None:
        return value is wanted
    return str(value).lower() == str(wanted).lower()


def _origin(name, cfg):
    """(Schema, Rechner, Port), an den der Key dieses Anbieters geht; None, wenn die Adresse unbrauchbar ist."""
    try:
        parts = urlsplit(providers.base_url(name, cfg))
        return parts.scheme, parts.hostname, parts.port or {"https": 443, "http": 80}[parts.scheme]
    except (providers.ProviderError, ValueError):
        return None


def _take_keys(names):
    """Nimmt Keys aus der Ablage. Ergebnis: {Anbieter: Key}; None, wenn einer nicht zu löschen war
    (dann liegen alle wieder dort)."""
    taken = {}
    for name in names:
        key = secrets.get_key(name)
        if not secrets.delete_key(name):
            _put_keys(taken)
            return None
        if key:
            taken[name] = key
    return taken


def _put_keys(keys):
    """Ergebnis: {Anbieter: hat geklappt}"""
    return {name: secrets.set_key(name, key) for name, key in keys.items()}


def _when(time):
    try:
        return f"{datetime.datetime.fromisoformat(time):%d.%m. %H:%M}"
    except ValueError:
        return "?"
