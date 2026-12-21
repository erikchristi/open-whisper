"""Der Weg eines Diktats: Aufnahme, Zeitlimit, Abbrechen, Fehler, Verlauf."""

import random

import numpy as np
import pytest

from conftest import MODEL_RATE, WORDS


@pytest.mark.parametrize("key", ["f9", "f8"])
def test_basic_dictation(rig, key):
    """F9 (an/aus) und F8 (halten): Gesprochenes wird eingefügt, die Zwischenablage bleibt."""
    rig.clipboard.text = "vorher"
    rig.start()

    assert rig.dictate("hallo welt", key) == ["hallo welt"]
    assert rig.overlay.shows("Eingefügt")
    assert rig.clipboard.text == "vorher"


@pytest.mark.parametrize("hertz, survives", [
    pytest.param(1000, True, id="1 kHz bleibt"),
    pytest.param(10000, False, id="10 kHz verschwindet", marks=pytest.mark.xfail(
        strict=True, raises=AssertionError, reason="Thread B: Umrechnung ohne Tiefpass, 10 kHz landet bei 6 kHz")),
])
def test_resampling_48k_to_16k(rig, hertz, survives):
    """Ein 48-kHz-Mikrofon: Sprache bleibt gleich laut, zu hohe Töne werden kein Störton."""
    from flow.recorder import Recorder

    rig.mic.rate = 48000
    recorder = Recorder(sample_rate=MODEL_RATE, pre_roll_seconds=0)
    recorder.open()
    recorder.start()
    rig.mic.feed(0.5 * np.sin(2 * np.pi * hertz * np.arange(48000) / 48000))
    audio = recorder.stop()[2000:-2000]  # ohne Ein- und Ausschwingen
    recorder.close()

    loudness = np.sqrt(np.mean(audio**2)) / (0.5 / np.sqrt(2))
    if survives:
        assert 0.9 < loudness < 1.1
    else:
        assert loudness < 0.1, f"Ton kommt mit {loudness:.0%} Lautstärke als Störton an"


@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="Thread B: Teilung an Sprechpausen")
def test_twenty_minutes_arrive_complete(rig):
    """19:50 Minuten mit Standard-Einstellungen: jedes Wort kommt an, in der richtigen Folge."""
    rng = random.Random(1)
    sentences = [" ".join(rng.sample(WORDS, 8)) for _ in range(253)]  # je 4 s + 0,7 s Pause
    rig.start()

    rig.begin()
    for sentence in sentences:
        rig.say(sentence)
        rig.silence(0.7)
    rig.finish(timeout=60)

    expected = " ".join(sentences).split()
    got = " ".join(rig.pasted).split()
    same = next((i for i, (a, b) in enumerate(zip(expected, got, strict=False)) if a != b), min(len(expected), len(got)))
    assert got == expected, f"{len(got)} von {len(expected)} Wörtern, richtig bis Wort {same}. {rig.overlay.texts[-1]}"


def test_limit_transcribes_instead_of_discarding(rig):
    """Am Zeitlimit endet die Aufnahme von selbst und das Gesagte wird eingefügt."""
    rig.config(max_seconds=5)
    rig.start()

    rig.begin()
    rig.say("ich prüfen das angebot")
    rig.silence(4)
    rig.wait(lambda: rig.app.state == "idle", "Am Limit passiert nichts", timeout=5)

    assert rig.pasted == ["ich prüfen das angebot"]


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="Thread B: Zeitwarnung")
def test_warning_one_minute_before_limit(rig):
    """Bei 70 s Limit kommt die Warnung nach 10 s aufgenommenem Ton, nicht früher."""
    rig.config(max_seconds=70)
    rig.start()

    rig.begin()
    rig.silence(8)
    rig.pass_time(0.3)
    assert not rig.overlay.shows("Minute"), "Warnung kommt zu früh"

    rig.silence(4)
    rig.wait(lambda: rig.overlay.shows("Minute"), "Keine Warnung 60 s vor dem Limit", timeout=2)
    assert rig.app.state == "recording", "Die Warnung darf die Aufnahme nicht beenden"


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="Thread A: Abbrechen mit Esc")
@pytest.mark.parametrize("key", ["f9", "f8"])
def test_escape_cancels_recording(rig, key):
    """Esc verwirft nur die laufende Aufnahme. Im Leerlauf gehört Esc den anderen Programmen."""
    rig.start()
    assert rig.keys.tap("esc"), "Esc wird im Leerlauf abgefangen"

    rig.begin(key)
    rig.say("nicht senden")
    reached_other_app = rig.keys.tap("esc")
    rig.wait(lambda: rig.app.state == "idle", "Esc beendet die Aufnahme nicht", timeout=2)
    rig.keys.up(key)
    assert not reached_other_app, "Esc kommt während der Aufnahme auch in der anderen Anwendung an"

    assert rig.dictate("hallo welt") == ["hallo welt"]
    assert rig.pasted == ["hallo welt"], "Das abgebrochene Diktat wurde eingefügt"
    assert rig.keys.tap("esc"), "Esc bleibt nach dem Abbrechen abgefangen"


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="Thread A: Fehler melden und erneut versuchen")
@pytest.mark.parametrize("restart", [False, True], ids=["gleich", "nach Neustart"])
def test_failed_recognition_can_be_retried(rig, restart):
    """Die lokale Erkennung scheitert: Fehler statt Erfolgsmeldung, danach rettet das Tray den
    Text, auch nach einem Neustart. Die Aufnahme geht dabei nicht heimlich an Mistral."""
    mistral = rig.provider("mistral", "sk-test")
    rig.start()
    rig.dictate("hallo")  # Modell ist geladen und funktioniert
    rig.pasted.clear()
    rig.overlay.texts.clear()
    rig.clipboard.text = "vorher"

    rig.asr.fail = RuntimeError("Failed to allocate memory")
    assert rig.dictate("die rechnung kommt morgen", timeout=5) == []
    assert rig.clipboard.text == "vorher"
    assert rig.overlay.shows("Fehler")
    assert not any(text.startswith("Eingefügt") for text in rig.overlay.texts), "Falsche Erfolgsmeldung"

    rig.asr.fail = None
    if restart:
        rig.quit()
        rig.start()
    rig.click_tray("erneut")
    rig.wait(lambda: "die rechnung kommt morgen" in (*rig.pasted, rig.clipboard.text),
             "Der Text kommt auch beim zweiten Versuch nicht an", timeout=5)
    assert mistral.requests == []


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="Thread A: Verlauf")
def test_history_can_be_switched_off(rig):
    """Diktate stehen im Verlauf. Ist er aus, steht der Text in keiner einzigen Datei."""
    rig.start()
    assert rig.dictate("termin morgen") == ["termin morgen"]
    rig.wait(lambda: rig.data / "history.json" in rig.files_containing("termin morgen"),
             "Diktat fehlt in history.json", timeout=2)

    rig.settings(history=False)
    assert rig.dictate("projekt gestern") == ["projekt gestern"]
    rig.close()  # erst wenn die App zu ist, kann nichts mehr nachträglich geschrieben werden
    assert rig.files_containing("projekt gestern") == []
