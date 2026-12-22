"""Kleinigkeiten in app.py: Anzeige beim Laden, Pegelschleife, gescheiterte Umrechnung, DPI."""

import threading

import onnx_asr
import pytest


def test_dictation_before_model_is_ready(rig, monkeypatch):
    """Das Modell wird während eines wartenden Diktats fertig: Die Pille zeigt die Arbeit, nicht "Bereit"."""
    loaded, load = threading.Event(), onnx_asr.load_model
    monkeypatch.setattr(onnx_asr, "load_model", lambda *a, **k: loaded.wait(20) and load(*a, **k))
    rig.start()
    rig.begin()
    rig.say("hallo welt")
    rig.keys.tap("f9")
    rig.wait(lambda: rig.overlay.shows("Modell lädt noch"), "Kein Hinweis auf das Laden")
    rig.overlay.texts.clear()
    loaded.set()
    rig.finish()
    assert rig.pasted == ["hallo welt"]
    assert rig.overlay.texts[0] == "Transkribiere" and not rig.overlay.shows("Bereit")


def test_only_one_level_loop_after_quick_restart(rig):
    """Esc und sofort neu aufnehmen: Der Pegel kommt weiter alle 50 ms und nicht doppelt so oft."""
    rig.start()
    rig.begin()
    rig.keys.tap("esc")
    rig.keys.tap("f9")
    rig.wait(lambda: rig.app.state == "recording" and rig.app.ui_queue.empty(), "Kein Neustart")
    levels = []
    rig.app.overlay.set_level = levels.append
    rig.pass_time(1)
    assert 5 < len(levels) <= 21


@pytest.mark.parametrize("failures", [1, 2])
def test_failed_resampling_loses_nothing(rig, monkeypatch, failures):
    """Scheitert die Umrechnung einmal, klappt der zweite Versuch. Danach liegt die Aufnahme roh im
    Verlauf, übersteht das nächste Diktat und kommt über das Tray zurück."""
    rig.mic.rate = 48000
    rig.start()
    from flow import recorder  # erst jetzt: rig.start() lädt die Module neu

    left, real = [None] * failures, recorder._resample_chunks

    def flaky(*args):
        if left:
            left.pop()
            raise MemoryError("zu wenig Speicher")
        return real(*args)

    monkeypatch.setattr(recorder, "_resample_chunks", flaky)
    pasted = rig.dictate("die rechnung kommt morgen")
    if failures == 1:
        assert pasted == ["die rechnung kommt morgen"]
        return
    assert pasted == [] and rig.overlay.shows("Fehler bei der Aufnahme") and rig.overlay.shows("gesichert")
    assert rig.dictate("hallo welt") == ["hallo welt"]
    rig.quit()
    rig.start()
    rig.click_tray("erneut")
    rig.wait(lambda: rig.clipboard.text == "die rechnung kommt morgen", "Aufnahme verloren")


def test_missing_key_points_to_settings(rig):
    """Glättung an, kein Key: Der Rohtext kommt an, und die Pille sagt, wo der Key hingehört."""
    server = rig.provider("mistral", None)
    rig.settings(polish=True)
    rig.start()
    assert rig.dictate("hallo welt") == ["hallo welt"]
    assert any("ohne Glättung" in text and "Einstellungen" in text for text in rig.overlay.texts)
    assert server.requests == []


@pytest.mark.parametrize("works", [True, False])
def test_dpi_is_set_before_first_window(rig, monkeypatch, works):
    """DPI-Einstellung kommt vor dem ersten Fenster; scheitert sie, startet die App trotzdem."""
    import ctypes

    import app

    order, real = [], ctypes.WinDLL

    class Shcore:
        @staticmethod
        def SetProcessDpiAwareness(level):
            order.append(level)
            if not works:
                raise OSError

    class FakeApp:
        def run(self):
            order.append("Fenster")

    monkeypatch.setattr(ctypes, "WinDLL", lambda name, *a, **k: Shcore if name == "shcore" else real(name, *a, **k))
    monkeypatch.setattr(app, "App", FakeApp)
    monkeypatch.setattr(app, "setup_logging", lambda: None)
    monkeypatch.setattr(app, "acquire_single_instance_lock", lambda: open(rig.home / "sperre", "w"))
    monkeypatch.setattr(app.logging, "shutdown", lambda: None)
    monkeypatch.setattr(app, "hard_exit", order.append)
    app.main([])
    assert order == [2, "Fenster", 0]


# ---- Gesicherte Aufnahmen bei kaputten Einstellungen ----

def break_settings(rig, how):
    path = rig.data / "settings.json"
    if how == "unlesbar":
        path.write_text('{"history": tru', encoding="utf-8")
    elif how == "unbrauchbar":
        rig.settings(history="ja")
    else:
        rig.config_path.write_text("{kaputt", encoding="utf-8")


@pytest.mark.parametrize("how", ["unlesbar", "unbrauchbar", "config.json"])
def test_broken_settings_do_not_delete_recordings(rig, how):
    """Der Verlauf ist dann vorsichtshalber aus. Abgeschaltet hat ihn aber niemand, also bleiben Aufnahmen liegen."""
    rig.settings(polish=False)
    rig.start()
    rig.asr.fail = RuntimeError("kaputt")
    rig.dictate("die rechnung kommt morgen")
    rig.asr.fail = None
    rig.quit()
    recordings = rig.data / "recordings"
    assert len(list(recordings.glob("*.wav"))) == 1
    rig.config(shortcuts_prompted=False)  # wie beim allerersten Start
    break_settings(rig, how)

    for _start in range(2):  # der zweite Start darf nicht glauben, was der erste geschrieben hat
        rig.start()
        rig.pass_time(1)  # so lange, bis die App ihre Verknüpfungen anlegt und sich das merkt
        rig.begin()
        rig.say("hallo welt")
        rig.quit()  # mitten in der Aufnahme
    assert len(list(recordings.glob("*.wav"))) == 3, "Aufnahmen gelöscht"


@pytest.mark.parametrize("where", ["settings.json", "config.json"])
def test_recordings_go_when_history_is_switched_off(rig, where):
    rig.settings(polish=False)
    rig.start()
    rig.asr.fail = RuntimeError("kaputt")
    rig.dictate("die rechnung kommt morgen")
    rig.quit()
    (rig.settings if where == "settings.json" else rig.config)(history=False)
    rig.start()
    assert list((rig.data / "recordings").iterdir()) == []


def test_history_with_unwritable_text(rig):
    """Text, den UTF-8 nicht kennt, hält das Diktat nicht auf und hinterlässt keine halbe Datei."""
    rig.start()
    rig.asr.spelling = {"hallo": "hallo\ud83d"}
    assert rig.dictate("hallo") == ["hallo\ud83d"]
    assert list(rig.data.glob("*.tmp")) == []
