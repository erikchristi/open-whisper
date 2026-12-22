"""Das Einstellungsfenster, bedient wie von Hand: Felder füllen, Knöpfe drücken, Tasten drücken.

Fenster, App und Dateien sind echt, die Attrappen sind die aus conftest.py. Nur auf den Bildschirm
kommt es nicht, sonst nähme jeder Test dem Nutzer den Fokus weg. Wie es aussieht und dass
Tastendrücke und Strg+V ankommen, prüft "verify_app.py einstellungen".
"""

import json
import sys
import threading
import tkinter as tk
import types

import keyboard as real_keyboard  # in den Tests selbst steht hier die Attrappe
import pytest

from conftest import TrayIcon

KEY = "sk-geheim-1234567890"


class Window:
    """Bedient das Fenster."""

    def __init__(self, rig):
        self.rig = rig
        from flow import settings_window

        self.shown = []  # jedes Mal, wenn das Fenster nach vorn soll
        rig._monkeypatch.setattr(settings_window.SettingsWindow, "_to_front", lambda _self: self.shown.append(1))
        rig.mic.module.query_devices = lambda device=None, kind=None: (
            [device_info(0, "Testmikrofon"), device_info(1, "Headset"), device_info(2, "Lautsprecher", inputs=0)]
            if device is None else {**device_info(0, "Testmikrofon"), "default_samplerate": 16000.0})
        self.open()

    def open(self):
        before = len(self.shown)
        self.rig.click_tray("einstellungen")
        self.rig.wait(lambda: len(self.shown) > before, "Fenster öffnet nicht")
        self.real = self.rig.app.settings
        self.rig.wait(lambda: self.connection("mistral").key_saved is not None and len(self.real._mics) > 1,
                      "Keys oder Mikrofone fehlen")

    def connection(self, name):
        return self.real._connections[name]

    def choose_provider(self, name):
        self.real._provider_label.set(self.real._labels[name])
        self.real._show_provider()  # ruft customtkinter nur bei einem echten Klick auf

    def widgets(self, kind):
        found, todo = [], [self.real._pages[self.real.page], self.real.buttons]
        while todo:
            widget = todo.pop()
            todo += [child for child in widget.winfo_children() if child.winfo_manager()]
            found += [widget] if isinstance(widget, kind) else []
        return found

    def click(self, text):
        import customtkinter

        found = [b for b in self.widgets(customtkinter.CTkButton) if b.cget("text") == text]
        assert len(found) == 1, f"{len(found)} Knöpfe '{text}'"
        assert found[0].cget("state") == "normal", f"'{text}' ist ausgegraut"
        found[0].invoke()

    def save(self):
        self.click("Speichern")
        self.rig.wait(lambda: not self.real.saving, "Speichern endet nicht")

    @property
    def status(self):
        return self.real.status.cget("text")

    @property
    def note(self):
        """Meldung zu Verbindungstest und Modell-Liste."""
        return self.real.connection_note.cget("text")

    def wait_note(self, part):
        self.rig.wait(lambda: part in self.note, f"Meldung '{part}' fehlt, da steht '{self.note}'")

    def all_texts(self):
        """Alles, was im Fenster zu lesen ist, auch in anderen Bereichen."""
        texts, todo = [self.real.win.title()], [self.real.win]
        while todo:
            widget = todo.pop()
            todo += widget.winfo_children()
            if isinstance(widget, tk.Label):
                texts.append(str(widget.cget("text")))
        return "\n".join(texts)


def device_info(index, name, inputs=1):
    return {"index": index, "name": name, "hostapi": 0, "max_input_channels": inputs}


@pytest.fixture
def window(rig):
    rig.start()
    return Window(rig)


def stored(rig):
    return json.loads((rig.data / "settings.json").read_text(encoding="utf-8"))


def hold_replies(server):
    """Ab jetzt antwortet der Anbieter erst, wenn das gelieferte Event gesetzt ist."""
    gate = threading.Event()
    server.polish = lambda text: gate.wait(20) and "ok"
    return gate


# ---- Speichern ----

def test_saved_settings_apply_to_next_dictation(rig):
    """Glättung einschalten, Key und Wörterbuch eintragen, speichern: Das nächste Diktat nutzt es."""
    server = rig.provider("groq", None)
    rig.settings(max_seconds=600)
    rig.start()
    assert rig.dictate("logik fusion kommt") == ["logik fusion kommt"]
    window = Window(rig)

    window.real._polish.set(True)
    window.choose_provider("groq")
    window.connection("groq").key.set(f"  {KEY}\n")
    window.connection("groq").model.set("mein-modell")
    window.real.show_page("woerterbuch")
    window.click("Neu")
    window.real.dictionary.main.insert(0, "Logikfusion")
    window.real.dictionary.other.insert("1.0", "logik fusion, logig fusion")
    window.save()

    assert "Gespeichert" in window.status
    assert rig.dictate("logik fusion kommt") == ["Logikfusion kommt."]
    assert server.chats[-1].key == KEY
    assert server.chats[-1].json()["model"] == "mein-modell"
    assert stored(rig) == {
        "polish": True, "provider": "groq", "provider_urls": {"groq": server.url}, "max_seconds": 600,
        "models": {"groq": "mein-modell"},
        "dictionary": [{"write": "Logikfusion", "heard": ["logik fusion", "logig fusion"]}],
    }


def test_only_changed_keys_are_saved(window, monkeypatch):
    """Was seit dem Öffnen von anderer Seite in die Datei kam, bleibt. Ohne Änderung wird nicht geschrieben."""
    from flow import settings_window

    calls, save = [], settings_window.save_settings
    monkeypatch.setattr(settings_window, "save_settings", lambda changes: calls.append(changes) or save(changes))
    window.rig.settings(models={"openai": "von außen"}, history=False)

    window.save()
    assert calls == [] and "nichts zu speichern" in window.status

    window.connection("mistral").model.set("neu")
    window.save()
    assert calls == [{"models": {"openai": "von außen", "mistral": "neu"}}]
    assert stored(window.rig)["history"] is False


def test_failed_saving_is_reported(window, monkeypatch):
    """Lässt sich settings.json nicht schreiben, steht das da, und nichts gilt als gespeichert."""
    from flow import config

    def full_disk(*_args):
        raise OSError("Datenträger voll")

    monkeypatch.setattr(config, "write_json", full_disk)
    window.real._minutes.set("5")
    window.connection("mistral").key.set(KEY)
    window.save()

    assert "ließen sich nicht speichern" in window.status
    assert window.real.is_dirty()
    assert not window.rig.keyring.keys.get(("open-whisper", "mistral"))


def test_failed_key_storage_is_reported(window):
    """Die Null-Ablage nimmt jeden Key an und behält keinen: Das darf nicht nach Erfolg aussehen."""
    window.rig.keyring.module.set_password = lambda *_args: None
    window.connection("mistral").key.set(KEY)
    window.save()

    assert "Key für Mistral ließ sich nicht speichern" in window.status
    assert window.connection("mistral").new_key() == KEY, "Der eingetippte Key ist weg"


def test_unreadable_settings_file(rig):
    """Kaputte settings.json: Das Fenster sagt es, zeigt sichere Vorgaben und hebt die alte Datei auf."""
    rig.data.mkdir(parents=True, exist_ok=True)
    (rig.data / "settings.json").write_text('{"history": tru', encoding="utf-8")
    rig.start()
    window = Window(rig)

    assert "nicht lesbar" in window.status
    assert not window.real._keep_history.get() and not window.real._polish.get()
    window.real._minutes.set("2,5")
    window.save()
    assert "Gespeichert" in window.status
    assert stored(rig) == {"asr": "local", "polish": False, "history": False, "max_seconds": 150}
    assert [p.read_text(encoding="utf-8") for p in rig.data.glob("settings.kaputt-*.json")] == ['{"history": tru']


def test_unusual_values_survive_other_changes(rig):
    """Von Hand Eingetragenes, das im Fenster gar nicht wählbar ist, bleibt beim Speichern unberührt."""
    own = {"hotkey_ptt": "right ctrl", "input_device": 7, "max_seconds": 77,
           "dictionary": ["Unsinn", {"write": "DATEV", "heard": "date v", "notiz": 1}]}
    rig.settings(**own)
    rig.start()
    window = Window(rig)
    assert not window.real.is_dirty()

    window.real._keep_history.set(False)
    window.save()
    assert {name: stored(rig)[name] for name in own} == own


# ---- Schließen ----

def test_unsaved_changes_are_not_lost_silently(window):
    """Schließen und Beenden fragen nach. Abbrechen lässt alles, wie es war."""
    window.real.close()
    assert not window.real.visible, "Ohne Änderungen schließt das Fenster sofort"
    window.open()

    window.real._minutes.set("5")
    window.real.close()
    assert window.real.visible and "noch nicht gespeichert" in window.status
    window.click("Abbrechen")
    assert window.real._minutes.get() == "5"

    window.rig.click_tray("beenden")
    window.rig.pass_time(0.2)
    assert window.real.visible, "Die App beendet sich trotz ungespeicherter Änderungen"
    window.click("Abbrechen")

    window.connection("groq").key.set("halb")
    window.real._minutes.set("20")
    window.real.close()
    assert window.real.visible, "Ein halb eingetippter Key zählt auch"
    window.click("Verwerfen")
    assert not window.real.visible
    window.open()
    assert window.connection("groq").key.get() == ""


def test_save_while_closing(window):
    window.real._minutes.set("5")
    window.real.close()
    window.click("Speichern")
    assert not window.real.visible
    assert stored(window.rig)["max_seconds"] == 300


def test_second_opening_shows_same_window(window):
    first = window.real
    window.real._minutes.set("5")
    window.open()
    assert window.real is first and len(window.shown) == 2
    assert window.real._minutes.get() == "5", "Das zweite Öffnen hat Eingaben verworfen"


def test_missing_customtkinter_is_explained(rig, monkeypatch):
    """Nach einem Update ohne setup.bat fehlt das Paket. Diktieren geht weiter."""
    monkeypatch.setitem(sys.modules, "customtkinter", None)
    rig.start()
    rig.click_tray("einstellungen")
    rig.wait(lambda: rig.overlay.shows("setup.bat"), "Kein Hinweis")
    assert rig.dictate("hallo") == ["hallo"]


# ---- API-Key ----

def test_key_is_only_in_keyring(rig, caplog, capfd):
    """Auch wenn der Anbieter den Key in seiner Fehlermeldung zurückschickt, taucht er nirgends auf."""
    caplog.set_level("DEBUG")
    server = rig.provider("custom", None)
    rig.settings(provider="custom", models={"custom": "m"})
    rig.start()
    window = Window(rig)
    window.real.show_page("glaettung")

    server.fail("401")
    window.connection("custom").key.set(KEY)
    assert window.real._polish_key.entry.cget("show") == "•"
    window.click("Verbindung testen")
    window.wait_note("abgelehnt")
    window.click("Modelle laden")
    window.wait_note("abgelehnt")
    assert server.requests[-1].key == KEY
    texts = window.all_texts()
    window.save()
    assert rig.keyring.keys["open-whisper", "custom"] == KEY
    assert window.connection("custom").key.get() == "", "Der gespeicherte Key bleibt im Feld stehen"
    assert "Key gespeichert" in window.all_texts()

    rig.dictate("hallo")
    window.real.close()
    window.open()
    texts += window.all_texts() + caplog.text + "".join(capfd.readouterr()) + "\n".join(rig.overlay.texts)
    assert KEY not in texts
    assert rig.files_containing(KEY) == []


def test_delete_key(rig):
    rig.set_key("mistral", KEY)
    rig.start()
    window = Window(rig)
    window.click("Key löschen")
    assert rig.keyring.keys["open-whisper", "mistral"] == KEY, "Gelöscht ohne Rückfrage"
    window.real._answers[-1].invoke()
    rig.wait(lambda: not window.real.saving, "Löschen endet nicht")
    assert ("open-whisper", "mistral") not in rig.keyring.keys
    assert "gelöscht" in window.status
    assert window.connection("mistral").key_saved is False


def test_half_typed_key_stays_with_its_provider(window):
    """Anbieterwechsel: Das Feld ist leer, der halbe Key wartet beim alten Anbieter und landet nie beim neuen."""
    window.choose_provider("openai")
    window.connection("openai").key.set("sk-nur-openai")
    window.choose_provider("groq")
    assert window.real._polish_key.entry.get() == ""
    window.real._polish_key.entry.insert(0, "gsk-nur-groq")
    window.choose_provider("openai")
    assert window.real._polish_key.entry.get() == "sk-nur-openai"
    window.save()
    assert window.rig.keyring.keys == {("open-whisper", "openai"): "sk-nur-openai", ("open-whisper", "groq"): "gsk-nur-groq"}


def test_mistral_key_is_visible_with_other_polish_provider(rig):
    """Glättung mit Groq, Erkennung mit Mistral: Es ist erkennbar, dass dafür der Mistral-Key fehlt."""
    rig.set_key("groq", "gsk")
    rig.settings(provider="groq", asr="mistral")
    rig.start()
    window = Window(rig)
    assert "Ohne Mistral-Key wird weiter auf diesem Rechner erkannt" in window.all_texts()

    window.connection("mistral").key.set(KEY)
    window.save()
    assert rig.keyring.keys == {("open-whisper", "groq"): "gsk", ("open-whisper", "mistral"): KEY}
    assert "Ohne Mistral-Key wird weiter" not in window.all_texts()


# ---- Laufende Anfragen ----

def test_provider_change_during_request(rig):
    """Die Antwort des alten Anbieters erscheint nicht beim neuen, und dessen Knöpfe sind sofort frei."""
    slow = rig.provider("openai", "sk-openai")
    fast = rig.provider("groq", "gsk-groq")
    gate = hold_replies(slow)
    rig.settings(provider="openai")
    rig.start()
    window = Window(rig)
    window.real.show_page("glaettung")

    window.click("Verbindung testen")
    rig.wait(lambda: slow.chats, "Keine Anfrage")
    window.choose_provider("groq")
    assert window.note == ""
    gate.set()
    rig.pass_time(0.5)
    assert window.note == "", "Die alte Antwort steht beim neuen Anbieter"
    window.click("Modelle laden")
    window.wait_note("geladen")
    assert [r.key for r in fast.requests] == ["gsk-groq"]
    assert window.connection("groq").models == ["testmodell"] and window.connection("openai").models == []


def test_window_closed_during_request(rig, caplog):
    """Fenster zu, bevor die Antwort kommt: kein Fehler, und beim nächsten Öffnen ist alles frisch."""
    server = rig.provider("mistral", KEY)
    gate = hold_replies(server)
    rig.start()
    window = Window(rig)
    window.real.show_page("glaettung")

    window.click("Verbindung testen")
    rig.wait(lambda: server.chats, "Keine Anfrage")
    window.real.close()
    assert not window.real.visible
    assert rig.dictate("hallo welt") == ["hallo welt"], "Die offene Anfrage hält das Diktieren auf"
    window.open()
    gate.set()
    rig.pass_time(0.5)
    assert window.note == ""
    assert "UI-Callback" not in caplog.text
    window.click("Verbindung testen")
    window.wait_note("Verbindung steht")


# ---- Fremde Adresse ----

@pytest.mark.parametrize("answer, key_then", [("Key löschen", None), ("Key dorthin senden", KEY), ("Abbrechen", KEY)])
def test_stored_key_never_goes_to_new_address_unasked(rig, answer, key_then):
    """Neue Adresse: Tests gehen ohne den gespeicherten Key hinaus, und Speichern fragt, was mit ihm wird."""
    old = rig.provider("custom", KEY)
    rig.settings(provider="custom", models={"custom": "m"}, polish=True)
    rig.start()
    new = rig.provider("groq", None)  # nur ein zweiter Server, seine Adresse wird gleich eingetippt
    window = Window(rig)
    window.real.show_page("glaettung")

    window.connection("custom").url.set(new.url)
    window.click("Verbindung testen")
    window.wait_note("ohne Key")
    window.click("Modelle laden")
    window.wait_note("geladen")
    window.click("Speichern")
    assert not window.real.saving and stored(rig)["provider_urls"]["custom"] == old.url
    [button] = [b for b in window.real._answers if b.cget("text") == answer]
    button.invoke()
    rig.wait(lambda: not window.real.saving, "Speichern endet nicht")

    assert rig.keyring.keys.get(("open-whisper", "custom")) == key_then
    assert stored(rig)["provider_urls"]["custom"] == (old.url if answer == "Abbrechen" else new.url)
    assert not any(r.key for r in new.requests)
    rig.dictate("hallo welt")
    used = old if answer == "Abbrechen" else new
    assert used.chats[-1].key == (key_then or "")


def test_new_key_for_new_address(rig):
    """Neue Adresse mit neuem Key: Der alte ist weg, bevor die neue Adresse gilt."""
    rig.provider("custom", "alter-key")
    rig.settings(provider="custom", models={"custom": "m"})
    rig.start()
    window = Window(rig)
    from flow import settings_window

    seen, save = [], settings_window.save_settings
    rig._monkeypatch.setattr(settings_window, "save_settings",
                             lambda changes: seen.append(dict(rig.keyring.keys)) or save(changes))
    window.connection("custom").url.set("https://neu.example/v1")
    window.connection("custom").key.set("neuer-key")
    window.save()
    assert seen == [{}]
    assert rig.keyring.keys == {("open-whisper", "custom"): "neuer-key"}


@pytest.mark.parametrize("url", ["neu.example", "https://name:passwort@neu.example"])
def test_bad_address_is_rejected(window, url):
    window.choose_provider("custom")
    window.connection("custom").model.set("m")
    window.connection("custom").url.set(url)
    window.save()
    assert "Adresse ungültig" in window.status and window.real.page == "glaettung"
    assert "provider_urls" not in stored(window.rig)


# ---- Aufnahme: Tasten, Mikrofon ----

@pytest.mark.parametrize("ptt, toggle, message", [
    ("a", "F9", "F1 bis F24"),
    ("Strg+F8", "F9", "einzelne Taste"),
    ("F8", "Quatsch", "F1 bis F24"),
    ("F8", "Strg+V", "F1 bis F24"),      # damit fügt die App selbst ein
    ("F8", "Alt+F4", "F1 bis F24"),
    ("F8", "Strg+Alt+Q", "F1 bis F24"),  # AltGr+Q ist das @
    ("F7", "f7", "doppelt"),
    ("F8", "Umschalt+F8", "doppelt"),
    ("", "", "brauchst du"),
])
def test_bad_hotkeys_are_rejected(window, ptt, toggle, message):
    window.real._ptt.set(ptt)
    window.real._toggle.set(toggle)
    window.save()
    assert message in window.status and window.real.page == "aufnahme"
    assert not {"hotkey_ptt", "hotkey_toggle"} & stored(window.rig).keys()


def test_every_offered_hotkey_exists():
    """Alles, was das Fenster annimmt, kennt auch die echte keyboard-Bibliothek, und keine zwei sind dieselbe Taste."""
    from flow.hotkey import F_KEYS, LETTERS, MODIFIERS, parse_toggle

    codes = [real_keyboard.key_to_scan_codes(key) for key in (*F_KEYS, *LETTERS, *MODIFIERS)]
    assert len({code for some in codes for code in some}) == sum(map(len, codes))
    assert parse_toggle(" Umschalt + strg + Leertaste ") == "ctrl+shift+space"


def test_new_hotkeys_work_without_restart(window):
    rig = window.rig
    window.real._toggle.set("Strg+Umschalt+D")
    window.save()
    assert stored(rig)["hotkey_toggle"] == "ctrl+shift+d"
    rig.wait(lambda: rig.app.cfg["hotkey_toggle"] == "ctrl+shift+d", "Taste nicht übernommen")

    assert rig.keys.tap("f9"), "Die alte Taste ist noch belegt"
    for key in ("ctrl", "shift"):
        rig.keys.down(key)
    rig.keys.tap("d")
    for key in ("ctrl", "shift"):
        rig.keys.up(key)
    rig.wait(lambda: rig.app.state == "recording", "Die neue Taste startet keine Aufnahme", timeout=3)
    rig.keys.tap("esc")
    rig.wait(lambda: rig.app.state == "idle", "Esc geht nach dem Wechsel nicht mehr", timeout=3)


def press(window, keysym, state=0):
    """Wie ein Tastendruck im Fenster. Ohne sichtbares Fenster stellt Tk keine echten zu."""
    window.real._key_pressed(types.SimpleNamespace(keysym=keysym, state=state))


def test_choosing_a_key_by_pressing_it(window):
    """Während der Wahl kommt F9 im Fenster an und startet nichts, auch nicht, wenn sie gehalten wird."""
    rig = window.rig
    window.real.show_page("aufnahme")
    window.real.capture_buttons["hotkey_toggle"].invoke()
    press(window, "Control_L")
    press(window, "x")
    assert window.real._toggle.get() == "F9" and "F1 bis F24" in window.status
    for _repeat in range(3):
        assert rig.keys.down("f9"), "Die App schnappt dem Fenster die Taste weg"
        press(window, "F9", state=0x4)
    assert rig.keys.up("f9")
    window.real._key_released(None)
    assert window.real._toggle.get() == "Strg+F9"

    rig.pass_time(0.1)
    assert rig.app.state == "idle"
    assert not rig.keys.tap("f9"), "Nach der Wahl gelten die Tasten nicht wieder"
    rig.wait(lambda: rig.app.state == "recording", "F9 startet nicht", timeout=3)
    window.real.capture_buttons["hotkey_toggle"].invoke()
    assert not rig.app.hotkeys.paused, "Während einer Aufnahme müssen die Tasten gelten"


@pytest.mark.parametrize("leave", ["Esc", "Fenster zu", "anderer Bereich", "Speichern"])
def test_hotkeys_return_after_aborted_choice(window, leave):
    window.real.show_page("aufnahme")
    window.real.capture_buttons["hotkey_ptt"].invoke()
    assert window.rig.app.hotkeys.paused
    {"Esc": lambda: window.real._escape(None), "Fenster zu": window.real.close, "Speichern": window.save,
     "anderer Bereich": lambda: window.real.show_page("verlauf")}[leave]()
    assert not window.rig.app.hotkeys.paused
    assert window.real.visible == (leave != "Fenster zu")
    assert window.rig.dictate("hallo", key="f8") == ["hallo"]


def test_broken_hotkey_in_file_does_not_stop_the_app(rig):
    """Eine unbekannte Taste in der Datei: Die App startet, die andere Taste geht, die Pille sagt es."""
    real = rig.keys.module.on_press_key
    rig.keys.module.on_press_key = lambda key, *args, **kw: real(key, *args, **kw) if key != "f99" else 1 / 0
    rig.settings(hotkey_ptt="f99")
    rig.start()
    assert rig.overlay.shows("Taste F99 geht nicht")
    assert rig.dictate("hallo") == ["hallo"]


def test_microphone_choice(window):
    """Gespeichert wird der Name, nicht die Nummer, und das Fenster sagt, dass es einen Neustart braucht."""
    assert set(window.real._mics) == {"Standard (von Windows)", "Testmikrofon", "Headset"}
    window.real._mic.set("Headset")
    window.save()
    assert stored(window.rig)["input_device"] == "Headset, Windows WASAPI"
    assert "neu startest" in window.status
    window.real.close()
    window.open()
    assert window.real._mic.get() == "Headset" and not window.real.is_dirty()


@pytest.mark.parametrize("minutes, seconds", [("0,5", 30), ("120", 7200), ("0", None), ("viel", None), ("nan", None)])
def test_recording_limit(window, minutes, seconds):
    window.real._minutes.set(minutes)
    window.save()
    assert stored(window.rig).get("max_seconds") == seconds
    assert ("Gespeichert" if seconds else "Minuten") in window.status


# ---- Esc ----

def test_escape_belongs_to_the_recording_first(window):
    """Aufnahme bei offenem Fenster: Esc bricht nur sie ab. Erst danach schließt Esc das Fenster."""
    rig = window.rig
    rig.begin()
    assert not rig.keys.tap("esc"), "Esc kommt auch beim Fenster an"
    window.real._escape(None)  # und selbst wenn: Solange aufgenommen wird, tut es nichts
    assert window.real.visible
    rig.wait(lambda: rig.app.state == "idle", "Aufnahme läuft weiter", timeout=3)
    assert rig.keys.tap("esc")
    window.real._escape(None)
    assert not window.real.visible


# ---- Snippets ----

def test_snippets_edit_and_delete(rig):
    rig.settings(snippets=[{"trigger": "meine signatur", "text": "alt"}, {"trigger": "adresse", "text": "weg"}])
    rig.start()
    window = Window(rig)
    window.real.show_page("snippets")
    editor = window.real.snippets
    editor.other.delete("1.0", "end")
    editor.other.insert("1.0", "Viele Grüße\n  Max")
    editor.list.selection_clear(0, "end")
    editor.list.selection_set(1)
    editor._picked(None)
    assert editor.main.get() == "adresse"
    window.click("Löschen")
    window.click("Neu")
    editor.main.insert(0, "Meine Signatur")
    editor.other.insert("1.0", "doppelt")
    window.save()
    assert "gibt es zweimal" in window.status

    window.click("Löschen")
    window.click("Neu")  # leer gelassen: zählt nicht
    window.save()
    assert stored(rig)["snippets"] == [{"trigger": "meine signatur", "text": "Viele Grüße\n  Max"}]
    assert rig.dictate("meine signatur") == ["Viele Grüße\n  Max"]


def test_incomplete_entry_is_named(window):
    window.real.show_page("snippets")
    window.click("Neu")
    window.real.snippets.main.insert(0, "gruß")
    window.real.show_page("verlauf")
    window.save()
    assert "„gruß“ fehlt noch: Text" in window.status and window.real.page == "snippets"


# ---- Verlauf ----

def rows(window):
    return [text.split("   ", 1)[1] for text in window.real.history_list.get(0, "end")]


def choose_row(window, index):
    window.real.history_list.selection_clear(0, "end")
    window.real.history_list.selection_set(index)
    window.real._show_entry()


def test_history_view_copy_delete(rig):
    """Ansehen, kopieren, einzeln und alles löschen. Gescheitertes ist rot und benannt."""
    rig.start()
    rig.dictate("termin morgen")
    rig.dictate("projekt gestern")
    window = Window(rig)
    window.real.show_page("verlauf")
    rig.asr.fail = RuntimeError("kaputt")
    rig.dictate("angebot heute")
    assert rows(window) == ["Nicht erkannt", "projekt gestern", "termin morgen"], "Neues Diktat fehlt in der offenen Liste"
    choose_row(window, 0)
    assert "erneut versuchen" in window.real.history_note.cget("text")

    choose_row(window, 1)
    window.click("Kopieren")
    assert rig.clipboard.text == "projekt gestern"
    window.click("Löschen")
    assert rows(window) == ["Nicht erkannt", "termin morgen"]
    assert rig.files_containing("projekt gestern") == []
    assert rig.files_containing("termin morgen") != []

    (rig.data / "history.kaputt-20260101-000000.json").write_text("termin morgen", encoding="utf-8")
    window.click("Alle löschen")
    assert len(rows(window)) == 2, "Gelöscht ohne Rückfrage"
    window.click("Endgültig löschen")
    assert rows(window) == [] and "gelöscht" in window.status
    assert rig.files_containing("termin morgen") == []
    assert list((rig.data / "recordings").iterdir()) == []
    assert not [i for i in TrayIcon.current.menu.items if "erneut" in str(i.text) and i.enabled]

    rig.asr.fail = None
    assert rig.dictate("hallo") == ["hallo"]
    assert rows(window) == ["hallo"]


def test_history_cannot_be_deleted_under_a_running_dictation(rig):
    """Das Diktat in Arbeit steht schon im Verlauf. Löschen nähme ihm die Sicherung."""
    server = rig.provider("mistral", KEY)
    gate = hold_replies(server)
    rig.settings(polish=True)
    rig.start()
    window = Window(rig)
    window.real.show_page("verlauf")
    rig.begin()
    rig.say("hallo welt")
    rig.keys.tap("f9")
    rig.wait(lambda: server.chats, "Keine Glättung")
    window.real.show_history()
    window.click("Löschen")
    assert "Lösch danach" in window.status
    gate.set()
    rig.finish()
    assert len(rig.pasted) == 1 and rows(window) == ["hallo welt"]
