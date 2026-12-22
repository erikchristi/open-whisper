"""Globale Hotkeys: Push-to-talk (Taste halten), Toggle (Ein/Aus) und Esc zum Abbrechen."""

import logging
import re
import threading
import time

import keyboard

log = logging.getLogger(__name__)

# Was im Einstellungsfenster wählbar ist. Eine belegte Taste kommt in keinem anderen Programm mehr an,
# deshalb nur solche, die man zum Schreiben nicht braucht.
F_KEYS = {f"f{n}" for n in range(1, 25)}
MODIFIERS = ("ctrl", "shift", "alt", "windows")
MODIFIER = re.compile(r"((left|right) )?(ctrl|control|shift|alt|alt gr|altgr|win|windows|cmd|command)")


def parse_key(text):
    """Eine Taste in der Schreibweise für settings.json, "" = aus. ValueError mit einer Meldung für den
    Nutzer, wenn sie nicht taugt."""
    key = text.strip().lower()
    if key and key not in F_KEYS:
        raise ValueError("Es geht nur eine einzelne Taste von F1 bis F24")
    return key


def check_pair(ptt, toggle):
    """ValueError, wenn sich die beiden Tasten in die Quere kämen."""
    if not ptt and not toggle:
        raise ValueError("Eine der beiden Tasten brauchst du zum Diktieren")
    if ptt and ptt == _main_key(toggle):
        raise ValueError(f"{label(ptt)} ist doppelt belegt")


def label(hotkey):
    """So steht eine Taste in der Oberfläche: "ctrl+shift+d" als "Strg+Umschalt+D"."""
    names = {"ctrl": "Strg", "shift": "Umschalt", "alt": "Alt", "space": "Leertaste"}
    return "+".join(names.get(part, part.upper()) for part in (hotkey or "").split("+"))


def _is_combination(hotkey):
    return bool(re.search(r"[+,]", hotkey))


def _main_key(hotkey):
    """Die Taste, die eine Kombination auslöst: "d" bei "ctrl+shift+d"."""
    return re.split(r"[+,]", hotkey)[-1].strip()


# Längste Pause zwischen zwei Wiederholungen einer gehaltenen Taste; die Anschlagverzögerung in Windows
# reicht bis 2 s.
REPEAT_GAP = 2.5


class _Key:
    """Eine belegte Taste vom Druck bis zum Loslassen. Windows wiederholt den Druck, solange sie unten
    ist; es zählt nur der erste. Er entscheidet auch, wer sie bekommt, die App oder das aktive Programm.

    Das Loslassen kann ausbleiben, etwa am Sperrbildschirm. Ein Druck nach längerer Pause ist deshalb
    ein neuer und keine Wiederholung."""

    def __init__(self, manager, press, release=lambda: None, wanted=lambda: True):
        self._manager, self._press, self._release, self._wanted = manager, press, release, wanted
        self.held = ""  # "" | "caught": gehört der App | "through": gehört dem aktiven Programm
        self.last_down = 0.0

    def down(self, _event=None):
        """Wie bei allen Callbacks hier: True lässt das Ereignis zum aktiven Programm durch."""
        with self._manager.lock:
            if self not in self._manager.keys.values():  # eben abgemeldet
                return True
            before, self.last_down = self.last_down, time.monotonic()
            if not self.held or self.last_down - before > REPEAT_GAP:
                self.held = ""  # zählt in _pressed_alone() mit
                self.held = "caught" if not self._manager.paused and self._wanted() else "through"
                if self.held == "caught":
                    self._press()
            return self.held == "through"

    def up(self, _event=None):
        with self._manager.lock:
            caught, self.held = self.held == "caught", ""
            if caught:
                self._release()
            return not caught


class HotkeyManager:
    """Meldet Hotkey-Ereignisse an den Controller; den Zustand hält der Controller.

    Die Callbacks laufen im Thread der keyboard-Bibliothek – der Controller
    reicht sie per Queue in den Tk-Hauptthread weiter.

    Einzelne Tasten fängt die App ab. Kombinationen (nur von Hand in settings.json) hört sie bloß mit:
    keyboard müsste zum Abfangen Strg, Umschalt und Alt in allen Programmen zurückhalten. Deshalb hier
    nie add_hotkey(..., suppress=True).
    """

    def __init__(self, cfg, on_ptt_down, on_ptt_up, on_toggle, on_cancel, is_recording):
        self.cfg = cfg
        self.on_ptt_down = on_ptt_down
        self.on_ptt_up = on_ptt_up
        self.on_toggle = on_toggle
        self.on_cancel = on_cancel
        self.is_recording = is_recording
        self.paused = False  # True: alle Tasten gehen durch (im Einstellungsfenster wird eine neue gewählt)
        self.lock = threading.RLock()  # Tasten kommen auch, während sie neu angemeldet werden
        self.keys = {}  # Name -> _Key
        self._esc_caught = False

    def register(self):
        """Meldet die Tasten an. Ergebnis: die Namen derer, die sich nicht anmelden ließen."""
        failed = []
        for name, add in ((self.cfg["hotkey_ptt"], self._add_ptt), (self.cfg["hotkey_toggle"], self._add_toggle)):
            try:
                if name:
                    add(name)
            except Exception:  # Tippfehler in der Datei: Die andere Taste soll trotzdem gehen
                log.exception("Taste '%s' lässt sich nicht anmelden", name)
                failed.append(name)
        # Nicht add_hotkey("esc"): Das feuert nur, wenn sonst keine Taste gedrückt ist, also nie
        # bei gehaltenem Push-to-talk.
        keyboard.hook_key("esc", self._esc, suppress=True)
        return failed

    def change(self, ptt, toggle):
        """Tauscht die Tasten im laufenden Betrieb. Ergebnis wie register().

        Was gerade unten ist, behält seinen Zustand, sonst begänne mit der nächsten Wiederholung eine Aufnahme.
        """
        with self.lock:
            before, old_ptt = self.keys, self.keys.get(self.cfg["hotkey_ptt"])
            self.cfg = {**self.cfg, "hotkey_ptt": ptt, "hotkey_toggle": toggle}
            self.unregister_all()
            self.keys = {}
            failed = self.register()
            for name, key in self.keys.items():
                if keyboard.is_pressed(_main_key(name)):
                    old = before.get(name)
                    key.held = old.held if old and old.held else "through"
                    key.last_down = old.last_down if old and old.held else time.monotonic()
            new_ptt = self.keys.get(ptt)
            if old_ptt and old_ptt.held == "caught" and not (ptt in before and new_ptt and new_ptt.held == "caught"):
                self.on_ptt_up()  # ihr Loslassen kommt nicht mehr an, die Aufnahme hinge sonst fest
            self._esc_caught = self._esc_caught and keyboard.is_pressed("esc")
            return failed

    def _add_ptt(self, ptt):
        self._catch(ptt, _Key(self, self.on_ptt_down, self.on_ptt_up))
        log.info("Push-to-talk: '%s' halten", ptt)

    def _add_toggle(self, toggle):
        if _is_combination(toggle):
            key = _Key(self, self.on_toggle)
            keyboard.add_hotkey(toggle, key.down, suppress=False)
            keyboard.on_release_key(_main_key(toggle), key.up, suppress=False)
            self.keys[toggle] = key
        else:
            self._catch(toggle, _Key(self, self.on_toggle, wanted=lambda: self._pressed_alone(toggle)))
        log.info("Toggle: '%s'", toggle)

    def _catch(self, name, key):
        suppress = not MODIFIER.fullmatch(name)  # sonst fehlte etwa Strg in allen Programmen
        keyboard.on_press_key(name, key.down, suppress=suppress)
        keyboard.on_release_key(name, key.up, suppress=suppress)
        self.keys[name] = key

    def _pressed_alone(self, toggle):
        """Strg+F9 gehört dem aktiven Programm, F9 bei gehaltenem F8 auch."""
        if any(key.held == "caught" for key in self.keys.values()):
            return False
        return bool(MODIFIER.fullmatch(toggle)) or not any(map(keyboard.is_pressed, MODIFIERS))

    def _esc(self, event):
        """True lässt Esc zur aktiven Anwendung durch. Abgefangen wird nur ein Druck während der
        Aufnahme, samt Wiederholungen und Loslassen: Sonst bekäme die Anwendung den Rest davon."""
        if event.event_type == keyboard.KEY_UP:
            caught, self._esc_caught = self._esc_caught, False
            return not caught
        if self.is_recording():
            self._esc_caught = True
            self.on_cancel()
        return not self._esc_caught

    @staticmethod
    def unregister_all():
        keyboard.unhook_all()
