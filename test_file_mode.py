"""app.py --file: eine WAV-Datei durch dieselbe Verarbeitung, ohne alles, was zur laufenden App gehört."""

import importlib
import tkinter
import wave

import numpy as np
import pytest

from conftest import TrayIcon, drop_app_modules, speak


def write_wav(path, audio, rate, channels=1, width=2):
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(width)
        wav.setframerate(rate)
        samples = np.repeat(audio, channels)
        if width == 1:
            wav.writeframes((samples * 127 + 128).astype(np.uint8).tobytes())
        else:
            whole = (samples.astype(np.float64) * (2**31 - 1)).astype("<i4").view(np.uint8).reshape(-1, 4)
            wav.writeframes(whole[:, 4 - width:].tobytes())
    return path


@pytest.fixture
def run_file(rig, monkeypatch, capfd):
    """Ruft app.py --file auf. Ergebnis: (Exit-Code, stdout, stderr)."""
    def forbidden(*_args, **_kwargs):
        raise AssertionError("--file darf weder Fenster öffnen noch den Platz der laufenden App belegen")

    drop_app_modules()
    monkeypatch.setattr(importlib.import_module("flow.config"), "CONFIG_PATH", rig.config_path)
    app = importlib.import_module("app")

    class Exit(Exception):
        pass

    def leave(code):
        raise Exit(code)

    monkeypatch.setattr(app, "hard_exit", leave)
    monkeypatch.setattr(app, "acquire_single_instance_lock", forbidden)
    monkeypatch.setattr(app, "setup_logging", forbidden)
    monkeypatch.setattr(tkinter, "Tk", forbidden)
    TrayIcon.current = None

    def run(path):
        capfd.readouterr()
        with pytest.raises(Exit) as stopped:
            app.main(["--file", str(path)])
        assert rig.mic.stream is None and not rig.keys.hooks and TrayIcon.current is None
        assert rig.pasted == [] and rig.clipboard.text == ""
        assert not (rig.data / "history.json").exists() and not (rig.data / "recordings").exists()
        return stopped.value.args[0], *capfd.readouterr()

    return run


@pytest.mark.parametrize("rate, channels, width", [
    (16000, 1, 2), (48000, 2, 2), (44100, 1, 3), (22050, 1, 4), (16000, 2, 1),
])
def test_file_is_transcribed(rig, run_file, rate, channels, width):
    path = write_wav(rig.home / "größe.wav", speak("die rechnung kommt morgen", rate), rate, channels, width)
    code, out, err = run_file(path)
    assert (code, out) == (0, "die rechnung kommt morgen\n"), err


def test_file_uses_the_same_settings(rig, run_file):
    """Wörterbuch, Mistral-Erkennung und Glättung gelten wie beim Diktieren."""
    server = rig.provider("mistral", "sk-datei")
    rig.settings(asr="mistral", polish=True, dictionary=[{"write": "Logikfusion", "heard": ["logik fusion"]}])
    code, out, _err = run_file(write_wav(rig.home / "x.wav", speak("logik fusion kommt"), 16000))
    assert (code, out) == (0, "Server Logikfusion kommt.\n")
    assert len(server.transcriptions) == len(server.chats) == 1


def test_missing_key_is_mentioned_on_stderr(rig, run_file):
    rig.settings(polish=True)
    code, out, err = run_file(write_wav(rig.home / "x.wav", speak("hallo"), 16000))
    assert (code, out) == (0, "hallo\n")
    assert "ohne Glättung" in err


def test_silence_is_no_error(rig, run_file):
    code, out, err = run_file(write_wav(rig.home / "x.wav", np.zeros(32000), 16000))
    assert (code, out) == (0, "") and "Nichts erkannt" in err


@pytest.mark.parametrize("content, message", [
    (None, "nicht gefunden"), (b"", "keine lesbare WAV"), (b"ID3 kein wav, sondern mp3", "keine lesbare WAV"),
    ("Ordner", "lässt sich nicht öffnen"), ("ohne Ton", "enthält keinen Ton"),
])
def test_bad_file(rig, run_file, content, message):
    path = rig.home / "x.wav"
    if content == "Ordner":
        path.mkdir()
    elif content == "ohne Ton":
        write_wav(path, np.zeros(0), 16000)
    elif content is not None:
        path.write_bytes(content)
    code, out, err = run_file(path)
    assert (code, out) == (1, "") and err.startswith("Fehler: ") and message in err


@pytest.mark.parametrize("when", ["laden", "erkennen"])
def test_model_failure(rig, run_file, monkeypatch, when):
    if when == "laden":
        import onnx_asr

        monkeypatch.setattr(onnx_asr, "load_model", lambda *a, **k: 1 / 0)
    else:
        rig.asr.fail = RuntimeError("Failed to allocate memory")
    code, out, err = run_file(write_wav(rig.home / "x.wav", speak("hallo"), 16000))
    assert (code, out) == (1, "") and "Fehler: " in err
