"""Die Tasten an der echten keyboard-Bibliothek, aber ohne echten Hook: Die Ereignisse gehen direkt in
direct_callback(), wie Windows sie dort abliefert. Was der Prüfstand nur nachbildet, gilt hier wirklich."""

import importlib
import queue
import sys
import types

import keyboard as kb  # beim Laden dieser Datei noch die echte, in den Tests steht sonst die Attrappe da
import pytest

from conftest import drop_app_modules


class Keyboard:
    """Tippt durch den Hook und legt einen HotkeyManager darüber."""

    def __init__(self, module):
        self._module = module
        self.calls = []       # was der App gemeldet wurde
        self.recording = False
        self.manager = None

    def register(self, ptt="f8", toggle="f9"):
        self.manager = self._module.HotkeyManager(
            {"hotkey_ptt": ptt, "hotkey_toggle": toggle},
            on_ptt_down=lambda: self.calls.append("ptt"), on_ptt_up=lambda: self.calls.append("ptt los"),
            on_toggle=lambda: self.calls.append("umschalten"), on_cancel=lambda: self.calls.append("esc"),
            is_recording=lambda: self.recording)
        assert self.manager.register() == []

    def _event(self, kind, name):
        passes = kb._listener.direct_callback(kb.KeyboardEvent(kind, kb.key_to_scan_codes(name)[0], name=name))
        while not kb._listener.queue.empty():  # das erledigt sonst der zweite Thread der Bibliothek
            kb._listener.pre_process_event(kb._listener.queue.get())
        return bool(passes)

    def down(self, name):
        """True = der Druck kommt auch in der aktiven Anwendung an."""
        return self._event("down", name)

    def up(self, name):
        return self._event("up", name)

    def tap(self, *names):
        return [self.down(name) for name in names] + [self.up(name) for name in reversed(names)]


@pytest.fixture
def keys(monkeypatch):
    def forbidden(*_args):
        raise AssertionError("Die Bibliothek tippt selbst: Sie hatte eine Taste zurückgehalten")

    listener = kb._listener
    monkeypatch.setattr(listener, "start_if_necessary", lambda: None)  # kein Hook in Windows
    monkeypatch.setattr(listener, "queue", queue.Queue())
    monkeypatch.setattr(kb._os_keyboard, "press", forbidden)
    monkeypatch.setattr(kb._os_keyboard, "release", forbidden)
    monkeypatch.setitem(sys.modules, "keyboard", kb)
    drop_app_modules()

    def clean():
        listener.init()  # leere Tabellen
        for table in (kb._pressed_events, kb._logically_pressed_keys, kb._hooks, kb._hotkeys):
            table.clear()

    clean()
    yield Keyboard(importlib.import_module("flow.hotkey"))
    clean()


@pytest.fixture
def clock(keys, monkeypatch):
    clock = types.SimpleNamespace(now=1000.0)
    monkeypatch.setattr(keys._module, "time", types.SimpleNamespace(monotonic=lambda: clock.now), raising=False)
    return clock


@pytest.mark.parametrize("toggle", ["f9", "ctrl+shift+d", "ctrl+f9", "shift+f9", "alt+f9"])
def test_modifiers_are_never_held_back(keys, toggle):
    """Strg, Umschalt und Alt kommen immer sofort an, auch nach dem Rückwechsel auf F9."""
    keys.register(toggle=toggle)
    for step in ("angemeldet", "nach dem Rückwechsel"):
        for modifier in ("ctrl", "shift", "alt"):
            assert keys.tap(modifier) == [True, True], f"{modifier} {step}"
            assert keys.tap(modifier, "c") == [True] * 4, f"{modifier}+C {step}"
        assert keys.calls == []
        keys.manager.change("f8", "f9")


def test_combination_from_file_works_and_passes(keys):
    """Von Hand Eingetragenes startet je Druck einmal und kommt auch im aktiven Programm an."""
    keys.register(toggle="ctrl+shift+d")
    for count in (1, 2):
        assert keys.down("ctrl") and keys.down("shift")
        assert all(keys.down("d") for _repeat in range(3))
        assert keys.calls == ["umschalten"] * count
        assert keys.up("d") and keys.up("shift") and keys.up("ctrl")
    keys.manager.change("f8", "f9")
    keys.tap("ctrl", "shift", "d")
    assert keys.tap("f9") == [False, False] and keys.calls == ["umschalten"] * 3


def test_single_keys_are_caught(keys):
    """F8 und F9 allein bekommt nur die App. Strg+F9 gehört dem aktiven Programm."""
    keys.register()
    assert keys.tap("f8") == [False, False] and keys.tap("f9") == [False, False]
    assert keys.calls == ["ptt", "ptt los", "umschalten"]
    assert keys.tap("ctrl", "f9") == [True] * 4
    assert keys.calls == ["ptt", "ptt los", "umschalten"]


def test_held_toggle_switches_once(keys):
    keys.register()
    assert [keys.down("f9") for _repeat in range(5)] == [False] * 5
    keys.up("f9")
    assert keys.calls == ["umschalten"]
    keys.tap("f9")
    assert keys.calls == ["umschalten"] * 2


@pytest.mark.parametrize("key, reported", [("f8", "ptt"), ("f9", "umschalten")])
@pytest.mark.parametrize("new_registration", [False, True])
def test_press_counts_after_missed_release(keys, clock, key, reported, new_registration):
    """Am Sperrbildschirm geht das Loslassen verloren: Der nächste Druck zählt trotzdem sofort."""
    keys.register()
    keys.down(key)
    clock.now += 2  # so lange kann Windows bis zur ersten Wiederholung brauchen
    keys.down(key)
    assert keys.calls.count(reported) == 1
    clock.now += 60
    if new_registration:
        keys.manager.change("f8", "f9")
    assert not keys.down(key)
    assert keys.calls.count(reported) == 2


@pytest.mark.parametrize("key, reported", [("f8", ["ptt"]), ("f9", ["umschalten"])])
def test_key_held_across_new_registration(keys, key, reported):
    """Die Tasten werden neu angemeldet, während eine unten ist: Ihre Wiederholungen lösen nichts Neues aus."""
    keys.register()
    keys.down(key)
    keys.manager.change("f8", "f9")
    assert not keys.down(key) and not keys.down(key)
    assert keys.calls == reported
    keys.up(key)
    keys.tap(key)
    assert keys.calls.count(reported[0]) == 2


def test_new_key_already_held(keys):
    """Die neue Taste ist beim Speichern noch unten: Erst der nächste Druck zählt."""
    keys.register()
    assert keys.down("f7")
    keys.manager.change("f7", "f9")
    assert keys.down("f7") and keys.up("f7")
    assert keys.calls == []
    assert keys.tap("f7") == [False, False] and keys.calls == ["ptt", "ptt los"]


def test_old_key_held_when_it_is_replaced(keys):
    """F8 ist unten und wird abgemeldet: Das Loslassen käme nie an, also meldet es der Wechsel."""
    keys.register()
    keys.down("f8")
    keys.manager.change("f7", "f9")
    assert keys.calls == ["ptt", "ptt los"]


@pytest.mark.parametrize("key", ["f8", "f9"])
def test_key_held_when_pause_ends(keys, key):
    """„Taste drücken“ läuft ab, während die Taste noch unten ist."""
    keys.register()
    keys.manager.paused = True
    assert keys.down(key)
    keys.manager.paused = False
    assert keys.down(key) and keys.up(key), "Die Anwendung hat den Druck gesehen und braucht auch den Rest"
    assert keys.calls == []


def test_escape_held_across_new_registration(keys):
    keys.register()
    keys.recording = True
    assert not keys.down("esc")
    keys.recording = False
    keys.manager.change("f8", "f9")
    assert not keys.down("esc") and not keys.up("esc"), "Der Rest eines abgefangenen Esc kommt in der Anwendung an"
    assert keys.tap("esc") == [True, True]
