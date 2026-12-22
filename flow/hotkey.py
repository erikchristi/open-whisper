"""Globale Hotkeys: Push-to-talk (Taste halten), Toggle (Ein/Aus) und Esc zum Abbrechen."""

import logging
import re

import keyboard

log = logging.getLogger(__name__)

# Was im Einstellungsfenster wählbar ist. Eine belegte Taste kommt in keinem anderen Programm mehr
# an, deshalb keine Buchstaben allein; Strg+Alt fehlt, weil es auf deutschen Tastaturen AltGr ist.
F_KEYS = {f"f{n}" for n in range(1, 25)}
LETTERS = {*"abcdefghijklmnopqrstuvwxyz", "space"}
MODIFIERS = ("ctrl", "shift", "alt")
SPELLINGS = {"strg": "ctrl", "control": "ctrl", "umschalt": "shift", "leertaste": "space"}


def parse_ptt(text):
    """Taste zum Halten in der Schreibweise für settings.json, "" = aus. ValueError mit einer
    Meldung für den Nutzer, wenn sie nicht taugt."""
    key = text.strip().lower()
    if key and key not in F_KEYS:
        raise ValueError("Zum Halten geht nur eine einzelne Taste von F1 bis F24")
    return key


def parse_toggle(text):
    """Wie parse_ptt() für die Umschalt-Taste, die auch eine Kombination sein darf."""
    if not text.strip():
        return ""
    *found, key = (SPELLINGS.get(part, part) for part in re.split(r"\s*\+\s*", text.strip().lower()))
    modifiers = {m for m in found if m in MODIFIERS}
    letter_allowed = modifiers == {"ctrl", "shift"} and key in LETTERS
    if len(modifiers) != len(found) or not (key in F_KEYS or letter_allowed) or (modifiers == {"alt"} and key == "f4"):
        raise ValueError("Zum Umschalten geht F1 bis F24, auch mit Strg, Umschalt oder Alt, "
                         "oder Strg+Umschalt mit einem Buchstaben")
    return "+".join([m for m in MODIFIERS if m in modifiers] + [key])


def check_pair(ptt, toggle):
    """ValueError, wenn sich die beiden (schon geprüften) Tasten in die Quere kämen."""
    if not ptt and not toggle:
        raise ValueError("Eine der beiden Tasten brauchst du zum Diktieren")
    if ptt and ptt == toggle.split("+")[-1]:
        raise ValueError(f"{label(ptt)} ist doppelt belegt")


def label(hotkey):
    """So steht eine Taste in der Oberfläche: "ctrl+shift+d" als "Strg+Umschalt+D"."""
    names = {"ctrl": "Strg", "shift": "Umschalt", "alt": "Alt", "space": "Leertaste"}
    return "+".join(names.get(part, part.upper()) for part in (hotkey or "").split("+"))


class HotkeyManager:
    """Meldet Hotkey-Ereignisse an den Controller; den Zustand hält der Controller.

    Die Callbacks laufen im Thread der keyboard-Bibliothek – der Controller
    reicht sie per Queue in den Tk-Hauptthread weiter.
    """

    def __init__(self, cfg, on_ptt_down, on_ptt_up, on_toggle, on_cancel, is_recording):
        self.cfg = cfg
        self.on_ptt_down = on_ptt_down
        self.on_ptt_up = on_ptt_up
        self.on_toggle = on_toggle
        self.on_cancel = on_cancel
        self.is_recording = is_recording
        self.paused = False  # True: alle Tasten gehen durch (im Einstellungsfenster wird eine neue gewählt)
        self._ptt_held = False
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
        """Tauscht die Tasten im laufenden Betrieb. Ergebnis wie register()."""
        self.cfg = {**self.cfg, "hotkey_ptt": ptt, "hotkey_toggle": toggle}
        self.unregister_all()
        self._ptt_held = self._esc_caught = False
        return self.register()

    def _add_ptt(self, ptt):
        keyboard.on_press_key(ptt, self._ptt_press, suppress=True)
        keyboard.on_release_key(ptt, self._ptt_release, suppress=True)
        log.info("Push-to-talk: '%s' halten", ptt)

    def _add_toggle(self, toggle):
        keyboard.add_hotkey(toggle, self._toggle_press, suppress=True)
        log.info("Toggle: '%s'", toggle)

    def _toggle_press(self):
        """Wie bei den anderen: True lässt die Taste zur aktiven Anwendung durch."""
        if self.paused:
            return True
        self.on_toggle()
        return False

    def _ptt_press(self, _event):
        if self.paused:
            return True
        if self._ptt_held:  # Auto-Repeat beim Halten ignorieren
            return False
        self._ptt_held = True
        self.on_ptt_down()
        return False

    def _ptt_release(self, _event):
        if self.paused and not self._ptt_held:
            return True
        self._ptt_held = False
        self.on_ptt_up()
        return False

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
