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
        self.real._provider_picked()  # ruft das Feld nur bei einem echten Klick auf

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

    def open_models(self):
        """Klappt die Modell-Liste auf wie ein Klick auf den Pfeil."""
        self.real.model_box.close()
        self.real.model_box.open()

    @property
    def list_texts(self):
        """Was in der offenen Modell-Liste zu lesen ist."""
        assert self.real.model_box.is_open, "Die Liste ist zu"
        # Einträge ungekürzt: Das Fenster ist hier nie auf dem Bildschirm und deshalb schmal
        return self.real.model_box._shown + canvas_texts(self.real.model_box._list)

    def wait_list(self, part):
        self.rig.wait(lambda: part in "\n".join(self.list_texts), f"'{part}' fehlt in der Liste")

    def all_texts(self):
        """Alles, was im Fenster zu lesen ist, auch in anderen Bereichen."""
        texts, todo = [self.real.win.title()], [self.real.win]
        while todo:
            widget = todo.pop()
            todo += widget.winfo_children()
            if isinstance(widget, tk.Label):
                texts.append(str(widget.cget("text")))
            elif isinstance(widget, tk.Canvas):
                texts += canvas_texts(widget)
        return "\n".join(texts)


def canvas_texts(canvas):
    return [canvas.itemcget(item, "text") for item in canvas.find_all() if canvas.type(item) == "text"]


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

    assert "nicht lesbar" in window.status and "Verlauf ist vorsichtshalber aus" in window.status
    assert not window.real._keep_history.get() and not window.real._polish.get()
    window.real._minutes.set("2,5")
    window.save()
    assert "Gespeichert" in window.status
    assert stored(rig) == {"asr": "local", "polish": False, "history": False, "max_seconds": 150}
    assert [p.read_text(encoding="utf-8") for p in rig.data.glob("settings.kaputt-*.json")] == ['{"history": tru']


def test_unreadable_file_is_repaired_by_saving(rig):
    """Auch ohne eine Änderung im Fenster: Speichern macht aus der kaputten Datei wieder eine lesbare."""
    rig.data.mkdir(parents=True, exist_ok=True)
    (rig.data / "settings.json").write_text("{kaputt", encoding="utf-8")
    rig.start()
    window = Window(rig)
    assert not window.real.is_dirty()
    window.save()
    assert "Gespeichert" in window.status and stored(rig) == {"asr": "local", "polish": False, "history": False}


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


def test_second_save_keeps_changes_from_outside(rig):
    """Nach dem Speichern zeigt das Fenster den Stand der Datei. Ein zweites Speichern dreht nichts zurück."""
    rig.settings(dictionary=[{"write": "A", "heard": []}], snippets=[{"trigger": "alt", "text": "weg"}], provider="groq")
    rig.start()
    window = Window(rig)
    outside = {"history": False, "polish": False, "asr": "mistral", "provider": "openai", "max_seconds": 600,
               "models": {"google": "von außen"}, "input_device": "Headset, Windows WASAPI", "hotkey_toggle": "f10",
               "dictionary": [{"write": "A", "heard": []}, {"write": "Außen", "heard": ["aussen"]}],
               "snippets": [{"trigger": "neu", "text": "von außen"}]}
    rig.settings(**outside)

    window.connection("mistral").model.set("eigenes")
    window.save()
    assert not window.real.is_dirty()
    assert window.real._mic.get() == "Headset" and window.real._minutes.get() == "10"
    window.connection("mistral").model.set("eigenes-2")
    window.save()
    assert stored(rig) == {**outside, "models": {"google": "von außen", "mistral": "eigenes-2"}}
    window.real.close()
    assert not window.real.visible


def test_entries_from_outside_are_merged(rig):
    """Eigene und fremde Änderungen an derselben Liste: Beide bleiben, Gelöschtes kommt nicht wieder."""
    word = lambda name: {"write": name, "heard": []}  # noqa: E731
    rig.settings(dictionary=[word("A"), word("B"), word("C")])
    rig.start()
    window = Window(rig)
    window.real.show_page("woerterbuch")
    editor = window.real.dictionary
    window.click("Löschen")  # A
    window.click("Neu")
    editor.main.insert(0, "Eigenes")
    rig.settings(dictionary=[word("A"), word("B"), word("Außen")])  # C ist weg, Außen ist neu
    window.save()
    assert [item["write"] for item in stored(rig)["dictionary"]] == ["B", "Eigenes", "Außen"]
    assert [title.strip() for title in editor.list.get(0, "end")] == ["B", "Eigenes", "Außen"]
    assert editor.main.get() == "Eigenes" and not window.real.is_dirty()


def test_snippet_from_outside_with_same_trigger(rig):
    """Derselbe Auslöser von außen und im Fenster: Das Fenster zeigt beide und fragt, statt einen zu verlieren."""
    rig.start()
    window = Window(rig)
    window.real.show_page("snippets")
    window.click("Neu")
    window.real.snippets.main.insert(0, "gruß")
    window.real.snippets.other.insert("1.0", "meiner")
    rig.settings(snippets=[{"trigger": "gruß", "text": "von außen"}])
    window.save()
    assert "gibt es zweimal" in window.status
    assert stored(rig)["snippets"] == [{"trigger": "gruß", "text": "von außen"}]
    assert window.real.snippets.list.size() == 2


def hold_key_storage(rig):
    """Speichern dauert ab jetzt, bis das gelieferte Event gesetzt ist."""
    gate, write = threading.Event(), rig.keyring.module.set_password
    rig.keyring.module.set_password = lambda *args: (gate.wait(20), write(*args))
    return gate


@pytest.mark.parametrize("close", [False, True])
def test_changes_during_saving_stay_unsaved(window, close):
    """Während „Speichere …“ geändert: gilt nicht als gespeichert, und X verwirft es nicht still."""
    gate = hold_key_storage(window.rig)
    window.connection("mistral").key.set(KEY)
    window.real._minutes.set("5")
    window.click("Speichern")
    assert window.real.saving
    window.real._mic.set("Headset")
    window.real._minutes.set("7")
    window.real.show_page("woerterbuch")
    window.click("Neu")
    window.real.dictionary.main.insert(0, "Neues Wort")
    if close:
        window.real.close()
        assert window.real.visible, "X hat die Änderungen verworfen"
    gate.set()
    window.rig.wait(lambda: not window.real.saving, "Speichern endet nicht")
    assert window.real.visible and window.real.is_dirty()
    assert ("noch nicht gespeichert" in window.status) == close
    assert stored(window.rig)["max_seconds"] == 300 and "input_device" not in stored(window.rig)
    if close:
        window.click("Abbrechen")
    window.save()
    saved = stored(window.rig)
    assert (saved["max_seconds"], saved["input_device"]) == (420, "Headset, Windows WASAPI")
    assert saved["dictionary"] == [{"write": "Neues Wort", "heard": []}]
    assert not window.real.is_dirty()


def test_closed_and_reopened_during_saving(rig):
    """Zu und wieder auf, noch bevor die Datei geschrieben ist: Danach zeigt das Fenster das Gespeicherte."""
    rig.provider("custom", "alter-key")
    rig.settings(provider="custom", models={"custom": "m"})
    rig.start()
    window = Window(rig)
    gate, delete = threading.Event(), rig.keyring.module.delete_password
    rig.keyring.module.delete_password = lambda *args: (gate.wait(20), delete(*args))
    window.connection("custom").url.set("https://neu.example/v1")
    window.connection("custom").key.set("neuer-key")
    window.real._minutes.set("5")
    window.click("Speichern")
    window.real.close()
    assert not window.real.visible
    window.open()
    assert window.real._minutes.get() == "20" and window.real.saving
    gate.set()
    rig.wait(lambda: not window.real.saving, "Speichern endet nicht")
    assert window.real._minutes.get() == "5" and window.connection("custom").url.get() == "https://neu.example/v1"
    assert not window.real.is_dirty()


def test_text_that_cannot_be_encoded(window):
    """Ein halbes Emoji lässt sich nicht als UTF-8 schreiben: Das wird gemeldet, und Speichern geht danach wieder."""
    window.real.show_page("snippets")
    window.click("Neu")
    window.real.snippets.items[-1].update(trigger="halb", text="\ud83d")
    window.real.snippets._show(0)
    window.save()
    assert "ließen sich nicht speichern" in window.status and window.real.is_dirty()
    assert list(window.rig.data.glob("*.tmp")) == []
    window.click("Löschen")
    window.real._minutes.set("5")
    window.save()
    assert stored(window.rig)["max_seconds"] == 300


def test_saving_never_hangs(window, monkeypatch):
    from flow import settings_window

    monkeypatch.setattr(settings_window, "save_settings", lambda _changes: 1 / 0)
    window.real._minutes.set("5")
    window.save()
    assert "ließen sich nicht speichern" in window.status


def test_failed_saving_leaves_no_temporary_file(window, monkeypatch):
    import os

    def locked(*_args):
        raise PermissionError("Datei ist gesperrt")

    monkeypatch.setattr(os, "replace", locked)
    window.real._minutes.set("5")
    window.save()
    assert "ließen sich nicht speichern" in window.status
    assert list(window.rig.data.glob("*.tmp")) == []


def test_old_key_returns_after_failed_saving(rig, monkeypatch):
    """Neue Adresse mit neuem Key, aber settings.json lässt sich nicht schreiben: Alles bleibt beim Alten."""
    old = rig.provider("custom", "alter-key")
    rig.settings(provider="custom", models={"custom": "m"})
    rig.start()
    window = Window(rig)
    config = sys.modules["flow.config"]

    def full_disk(*_args):
        raise OSError("Datenträger voll")

    monkeypatch.setattr(config, "write_json", full_disk)
    window.connection("custom").url.set("https://neu.example/v1")
    window.connection("custom").key.set("neuer-key")
    window.save()
    assert "ließen sich nicht speichern" in window.status
    assert rig.keyring.keys == {("open-whisper", "custom"): "alter-key"}, "Der alte Key ist weg"
    assert stored(rig)["provider_urls"] == {"custom": old.url}


def test_unusable_values_are_repaired_by_saving(rig):
    """„"history": "ja"“: Das Fenster nennt den Wert, fragt beim Schließen nicht und schreibt beim Speichern das Gezeigte."""
    rig.settings(history="ja", max_seconds="viel", polish=False)
    rig.start()
    window = Window(rig)
    assert "history" in window.status and "max_seconds" in window.status
    assert not window.real.is_dirty()
    window.save()
    assert "Gespeichert" in window.status and "unbrauchbar" not in window.status
    assert stored(rig) == {"history": False, "max_seconds": 1200, "polish": False}


def lose_dictation(rig):
    """Ein gescheitertes Diktat: Seine Aufnahme liegt danach gesichert auf der Platte."""
    rig.settings(polish=False)
    rig.start()
    rig.asr.fail = RuntimeError("kaputt")
    rig.dictate("die rechnung kommt morgen")
    rig.asr.fail = None


def recordings(rig):
    return len(list((rig.data / "recordings").glob("*.wav")))


@pytest.mark.parametrize("content", ["{kaputt", '{"history": "ja", "polish": false}'])
@pytest.mark.parametrize("answer, history, kept", [
    ("Verlauf einschalten", True, 1), ("Aufnahmen löschen", False, 0), ("Abbrechen", None, 1)])
def test_repair_asks_before_recordings_are_lost(rig, content, answer, history, kept):
    """Der Verlauf ist nur vorsichtshalber aus. Speichern machte daraus "abgeschaltet" und kostete die Aufnahmen."""
    lose_dictation(rig)
    rig.quit()
    (rig.data / "settings.json").write_text(content, encoding="utf-8")
    rig.start()
    window = Window(rig)
    window.real._minutes.set("5")
    window.click("Speichern")
    assert "1 gesicherte Aufnahme gelöscht" in window.status, "Keine Rückfrage"
    assert (rig.data / "settings.json").read_text(encoding="utf-8") == content, "Schon vor der Antwort gespeichert"
    window.click(answer)
    if history is None:
        assert (rig.data / "settings.json").read_text(encoding="utf-8") == content
        assert window.real.visible and window.real._minutes.get() == "5"
    else:
        assert "Gespeichert" in window.status
        assert (stored(rig)["history"], stored(rig)["max_seconds"]) == (history, 300)
    rig.quit()
    rig.start()
    assert recordings(rig) == kept


def test_repair_question_and_address_question(rig):
    """Beide Rückfragen nacheinander beim Schließen: Jede kommt einmal, danach ist gespeichert und zu."""
    lose_dictation(rig)
    rig.quit()
    rig.settings(history="ja", provider="custom", models={"custom": "m"})
    rig.set_key("custom", KEY)
    rig.start()
    window = Window(rig)
    window.connection("custom").url.set("https://neu.example/v1")
    window.real.close()
    [button] = [b for b in window.real._answers if b.cget("text") == "Speichern"]
    button.invoke()
    window.click("Aufnahmen löschen")
    assert "Neue Adresse" in window.status
    window.click("Key dorthin senden")
    assert not window.real.visible and stored(rig)["history"] is False


def test_switching_history_off_on_purpose_does_not_ask(rig):
    """Wer den Verlauf selbst abschaltet, wird nicht gefragt. Was dann gelöscht wird, steht neben dem Schalter."""
    lose_dictation(rig)
    window = Window(rig)
    assert "die App löscht beim Beenden gesicherte Aufnahmen" in window.all_texts()
    window.real._keep_history.set(False)
    window.save()
    assert "Gespeichert" in window.status and stored(rig)["history"] is False
    rig.quit()
    assert recordings(rig) == 0


def test_repair_writes_what_the_window_shows(window):
    """Der Wert geht erst kaputt, als das Fenster schon offen ist: Es zeigt "an", also wird "an" gespeichert."""
    window.rig.settings(history="ja")
    assert window.real._keep_history.get()
    window.save()
    assert stored(window.rig)["history"] is True


def test_late_key_lookup_does_not_undo_saving(window):
    """Die Suche nach gespeicherten Keys dauert, inzwischen wird einer gespeichert: Es bleibt bei „gespeichert“."""
    rig = window.rig
    window.real.close()
    started, gate, read = threading.Event(), threading.Event(), rig.keyring.module.get_password

    def slow(service, user):
        key = read(service, user)
        if not started.is_set():
            started.set()
            gate.wait(20)
        return key

    rig.keyring.module.get_password = slow
    rig.click_tray("einstellungen")
    rig.wait(started.is_set, "Keine Suche nach Keys")
    window.connection("mistral").key.set(KEY)
    window.save()
    gate.set()
    rig.wait(lambda: window.connection("groq").key_saved is not None, "Die Suche endet nicht")
    assert window.connection("mistral").key_saved is True
    assert "Key gespeichert" in window.all_texts()


# ---- Schließen ----

def test_answers_from_before_closing_expire(window):
    """Die Suche nach Keys beginnt, das Fenster geht zu und wieder auf: Es gilt nur die neue Suche."""
    rig = window.rig
    window.real.close()
    gates, read = [], rig.keyring.module.get_password

    def slow(service, user):
        key = read(service, user)
        if user == "mistral":
            gates.append(threading.Event())
            gates[-1].wait(20)
        return key

    rig.keyring.module.get_password = slow
    rig.click_tray("einstellungen")
    rig.wait(lambda: len(gates) == 1, "Keine Suche nach Keys")
    window.real.close()
    rig.set_key("mistral", KEY)
    rig.click_tray("einstellungen")
    rig.wait(lambda: len(gates) == 2, "Keine zweite Suche nach Keys")
    gates[0].set()
    rig.pass_time(0.3)
    assert window.connection("mistral").key_saved is None, "Die Antwort von vor dem Schließen zählt noch"
    gates[1].set()
    rig.wait(lambda: window.connection("mistral").key_saved, "Der gespeicherte Key fehlt")


def test_failed_saving_after_closing_is_shown_in_the_pill(window):
    rig = window.rig
    gate = threading.Event()
    rig.keyring.module.set_password = lambda *_args: gate.wait(20) and None  # behält nichts
    window.connection("mistral").key.set(KEY)
    window.click("Speichern")
    window.real.close()
    assert not window.real.visible
    gate.set()
    rig.wait(lambda: rig.overlay.shows("Fehler: Der Key für Mistral ließ sich nicht speichern"), "Die Pille schweigt")
    assert not any(KEY in text for text in rig.overlay.texts)


def test_quit_waits_for_saving(window, monkeypatch):
    rig = window.rig
    gate, stopped = hold_key_storage(rig), []
    with monkeypatch.context() as patch:
        patch.setattr(rig.app, "quit", lambda: stopped.append(dict(rig.keyring.keys)))
        window.connection("mistral").key.set(KEY)
        window.click("Speichern")
        rig.click_tray("beenden")
        rig.pass_time(0.4)
        assert stopped == [], "Beendet, während der Key noch gespeichert wird"
        gate.set()
        rig.wait(lambda: stopped, "Die App beendet sich nicht")
        assert stopped == [{("open-whisper", "mistral"): KEY}]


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
    asked = len(server.requests)
    window.open_models()
    window.wait_list("abgelehnt")
    assert len(server.requests) == asked + 1 and server.requests[-1].key == KEY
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
    window.open_models()
    window.wait_list("testmodell")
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


# ---- Modell-Liste ----

def test_models_are_loaded_by_opening_the_list_only(rig):
    """Fenster und Bereich öffnen fragt niemanden. Erst die aufgeklappte Liste lädt, und zwar genau einmal."""
    server = rig.provider("groq", KEY)
    gate = threading.Event()
    rig.settings(provider="groq")
    rig.start()
    window = Window(rig)
    window.real.show_page("glaettung")
    rig.pass_time(0.3)
    assert server.requests == [], "Anfrage ohne Zutun des Nutzers"

    real, asked = list_slowly(rig, gate), len(server.requests)
    window.open_models()
    assert "Lade Modelle …" in window.list_texts and "empfohlen" in window.list_texts
    window.open_models()
    window.real.model_box._entry.insert("end", "test")  # tippen, während geladen wird: Die Antwort gilt trotzdem
    gate.set()
    window.wait_list("testmodell")
    assert "Lade Modelle …" not in window.list_texts
    window.open_models()
    rig.pass_time(0.3)
    assert len(real) == 1 and len(server.requests) == asked + 1
    window.real.model_box._choose(len(window.real.model_box._shown))  # "Liste neu laden"
    rig.wait(lambda: len(real) == 2, "Neu laden fragt nicht")
    window.wait_list("Liste neu laden")


def list_slowly(rig, gate):
    """providers.list_models wartet ab jetzt auf gate. Liefert die Liste der Aufrufe."""
    from flow import providers

    calls, real = [], providers.list_models
    rig._monkeypatch.setattr(providers, "list_models",
                             lambda name, *rest: (calls.append(name), gate.wait(20), real(name, *rest))[2])
    return calls


def test_no_key_no_request(rig):
    """Ohne Key gibt es nichts zu fragen. Die Vorgabe steht trotzdem in der Liste."""
    server = rig.provider("groq", None)
    rig.settings(provider="groq")
    rig.start()
    window = Window(rig)
    window.real.show_page("glaettung")
    window.open_models()
    rig.pass_time(0.3)
    assert "Mit einem API-Key" in "\n".join(window.list_texts) and "openai/gpt-oss-20b" in window.list_texts
    assert server.requests == []


def test_failed_list_can_be_retried(rig):
    server = rig.provider("groq", KEY)
    rig.settings(provider="groq")
    rig.start()
    window = Window(rig)
    window.real.show_page("glaettung")
    server.fail("401")
    window.open_models()
    window.wait_list("API-Key abgelehnt")
    assert "Noch einmal versuchen" in window.list_texts
    server.fail(None)
    window.real.model_box.press("End")
    window.real.model_box.press("Down")
    window.real.model_box.press("Return")
    window.wait_list("testmodell")
    assert "API-Key abgelehnt" not in window.list_texts


@pytest.mark.parametrize("change", ["key", "url", "provider", "closed"])
def test_old_model_list_is_dropped(rig, change):
    """Key, Adresse oder Anbieter geändert, während die Liste lädt: Die alte Antwort zählt nicht mehr."""
    rig.provider("custom", KEY)
    rig.settings(provider="custom", models={"custom": "m"})
    rig.start()
    window = Window(rig)
    window.real.show_page("glaettung")
    gate = threading.Event()
    calls = list_slowly(rig, gate)
    window.open_models()
    rig.wait(lambda: calls, "Keine Anfrage")
    if change == "provider":
        window.choose_provider("openai")
    elif change == "closed":
        window.real.close()
        assert not window.real.model_box.is_open
        window.open()
    else:
        getattr(window.connection("custom"), change).set("http://127.0.0.1:9/v1" if change == "url" else "neu")
    gate.set()
    rig.pass_time(0.5)
    assert window.connection("custom").models == [] and window.connection("openai").models == []
    assert not window.real._listing_runs


def test_new_address_needs_a_new_list(rig):
    """Die Modelle des alten Servers stehen nicht beim neuen."""
    rig.provider("custom", KEY)
    rig.settings(provider="custom", models={"custom": "m"})
    rig.start()
    window = Window(rig)
    window.real.show_page("glaettung")
    window.open_models()
    window.wait_list("testmodell")
    window.connection("custom").url.set("http://127.0.0.1:9/v1")
    assert window.connection("custom").models == [] and window.real.model_box._values == []


def test_leaving_the_page_closes_the_list(window):
    window.real.show_page("glaettung")
    window.real.provider_box.open()
    window.real.show_page("aufnahme")
    assert not window.real.provider_box.is_open
    window.real.mic_box.open()
    assert window.real.mic_box._shown == ["Standard (von Windows)", "Testmikrofon", "Headset"]
    window.real.mic_box.press("Down")
    window.real.mic_box.press("Return")
    assert window.real._mic.get() == "Testmikrofon" and window.real.is_dirty()


def test_provider_is_chosen_from_the_list(window):
    window.real.show_page("glaettung")
    window.real.provider_box.open()
    window.real.provider_box.press("End")
    window.real.provider_box.press("Return")
    assert window.real._provider == "custom" and window.real._url_box.winfo_manager(), "Die Adresse fehlt"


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
    window.open_models()
    window.wait_list("testmodell")
    assert "ohne Key" in "\n".join(window.list_texts)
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
    ("F8", "Strg+F9", "einzelne Taste"),
    ("F8", "Strg+Umschalt+D", "einzelne Taste"),
    ("F8", "Quatsch", "F1 bis F24"),
    ("F7", "f7", "doppelt"),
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
    from flow.hotkey import F_KEYS

    codes = [real_keyboard.key_to_scan_codes(key) for key in F_KEYS]
    assert len({code for some in codes for code in some}) == sum(map(len, codes))


def test_window_offers_no_combinations(window):
    """Kombinationen gibt es nur noch in der Datei. Das Fenster sagt, was dort anders ist."""
    window.real.show_page("aufnahme")
    texts = window.all_texts()
    assert "Strg+" not in texts
    assert "auch im aktiven Programm an" in texts


def test_combination_from_file_survives_and_works(rig):
    """Eine von Hand eingetragene Kombination steht im Fenster, bleibt beim Speichern und startet Aufnahmen."""
    rig.settings(hotkey_toggle="ctrl+shift+d")
    rig.start()
    window = Window(rig)
    assert window.real._toggle.get() == "Strg+Umschalt+D" and not window.real.is_dirty()
    window.real._ptt.set("F7")
    window.save()
    assert stored(rig)["hotkey_toggle"] == "ctrl+shift+d"
    rig.wait(lambda: rig.app.cfg["hotkey_ptt"] == "f7", "Taste nicht übernommen")

    passed = [rig.keys.down(key) for key in ("ctrl", "shift", "d")] + [rig.keys.up(key) for key in ("d", "shift", "ctrl")]
    assert all(passed), "Die Kombination fehlt im aktiven Programm"
    rig.wait(lambda: rig.app.state == "recording", "Die Kombination startet keine Aufnahme", timeout=3)


def test_new_hotkeys_work_without_restart(window):
    rig = window.rig
    window.real._toggle.set("F10")
    window.save()
    assert stored(rig)["hotkey_toggle"] == "f10"
    rig.wait(lambda: rig.app.cfg["hotkey_toggle"] == "f10", "Taste nicht übernommen")

    assert rig.keys.tap("f9"), "Die alte Taste ist noch belegt"
    assert not rig.keys.tap("f10")
    rig.wait(lambda: rig.app.state == "recording", "Die neue Taste startet keine Aufnahme", timeout=3)
    rig.keys.tap("esc")
    rig.wait(lambda: rig.app.state == "idle", "Esc geht nach dem Wechsel nicht mehr", timeout=3)


def test_new_hotkeys_wait_for_the_recording(window):
    """Neue Tasten speichern, während F8 gehalten wird: Die Aufnahme läuft weiter, bis F8 losgelassen wird."""
    rig = window.rig
    rig.begin("f8")
    rig.say("hallo")
    window.real._ptt.set("F7")
    window.save()
    rig.pass_time(0.5)
    assert rig.app.state == "recording", "Der Tastenwechsel beendet die Aufnahme"
    rig.say("welt")
    rig.finish()
    assert rig.pasted == ["hallo welt"]
    rig.wait(lambda: rig.app.cfg["hotkey_ptt"] == "f7", "Taste nicht übernommen")
    assert rig.keys.tap("f8"), "Die alte Taste ist noch belegt"


def test_press_in_queue_during_hotkey_change(window):
    """F8 wird genau beim Tastenwechsel gedrückt und losgelassen: Die Aufnahme darf nicht hängen bleiben."""
    rig = window.rig
    window.real._ptt.set("F7")
    rig.silence(1)
    rig.app.ui_queue.put(lambda: rig.keys.down("f8"))  # steht vor allem, was der Druck selbst auslöst
    window.click("Speichern")  # wechselt im Leerlauf sofort
    rig.app.ui_queue.put(lambda: rig.keys.up("f8"))
    rig.pass_time(0.5)
    assert rig.app.state != "recording", "Aufnahme ohne Taste"

    rig.keys.down("f7")  # und andersherum: Druck in der Warteschlange, dann erst der Wechsel
    rig.app.hotkeys.change("f8", "f9")
    rig.keys.up("f7")
    rig.pass_time(0.5)
    assert rig.app.state != "recording", "Aufnahme ohne Taste"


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
    press(window, "F10", state=0x4)  # mit Strg
    assert window.real._toggle.get() == "F9" and "F1 bis F24" in window.status
    window.real._toggle.set("")
    for _repeat in range(3):
        assert rig.keys.down("f9"), "Die App schnappt dem Fenster die Taste weg"
        press(window, "F9")
    assert rig.keys.up("f9")
    window.real._key_released(types.SimpleNamespace(keysym="F9"))
    assert window.real._toggle.get() == "F9"

    rig.pass_time(0.1)
    assert rig.app.state == "idle"
    assert not rig.keys.tap("f9"), "Nach der Wahl gelten die Tasten nicht wieder"
    rig.wait(lambda: rig.app.state == "recording", "F9 startet nicht", timeout=3)
    window.real.capture_buttons["hotkey_toggle"].invoke()
    assert not rig.app.hotkeys.paused, "Während einer Aufnahme müssen die Tasten gelten"


def test_key_still_held_when_choice_times_out(window, monkeypatch):
    """„Taste drücken“ läuft ab, während F8 noch unten ist: Die Wiederholungen starten keine Aufnahme."""
    from flow import settings_window

    monkeypatch.setattr(settings_window, "CAPTURE_MS", 100)
    rig = window.rig
    window.real.show_page("aufnahme")
    window.real.capture_buttons["hotkey_ptt"].invoke()
    rig.keys.down("f8")
    rig.wait(lambda: not rig.app.hotkeys.paused, "Die Wahl läuft nicht ab")
    rig.keys.down("f8")
    rig.pass_time(0.2)
    assert rig.app.state == "idle", "Tastenwiederholung startet eine Aufnahme"
    rig.keys.up("f8")
    assert rig.dictate("hallo", key="f8") == ["hallo"]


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
