"""app.py --file: eine WAV-Datei durch dieselbe Verarbeitung, ohne alles, was zur laufenden App gehört."""

import importlib
import io
import os
import struct
import sys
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


def test_openrouter_needs_consent(rig, run_file):
    server = rig.provider("openrouter", "sk-or")
    rig.settings(polish=True, provider="openrouter")
    path = write_wav(rig.home / "x.wav", speak("die rechnung kommt"), 16000)
    code, out, err = run_file(path)
    assert (code, out) == (0, "die rechnung kommt\n") and server.requests == []
    assert "ohne Glättung: OpenRouter erst in den Einstellungen bestätigen" in err
    rig.settings(openrouter_accepted=True)
    assert run_file(path)[1] == "Die rechnung kommt.\n" and len(server.chats) == 1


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


def test_redirected_output_is_utf8(rig, run_file, monkeypatch):
    """Umgeleitet öffnet Windows die Ausgabe in cp1252, das machte aus Umlauten falsche Zeichen."""
    out, err = (io.TextIOWrapper(io.BytesIO(), encoding="cp1252") for _stream in range(2))
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    rig.settings(polish=True)
    run_file(write_wav(rig.home / "x.wav", speak("größe öl"), 16000))
    for stream in (out, err):
        stream.flush()
    assert out.buffer.getvalue() == f"größe öl{os.linesep}".encode()
    assert "ohne Glättung".encode() in err.buffer.getvalue()


def change_header(path, riff=None, data=None):
    """Überschreibt die beiden Längen im Kopf einer WAV-Datei."""
    raw = bytearray(path.read_bytes())
    for value, position in ((riff, 4), (data, raw.index(b"data") + 4)):
        if value is not None:
            struct.pack_into("<I", raw, position, value)
    path.write_bytes(raw)


def test_truncated_file(rig, run_file):
    """Der Rest fehlt: Was da ist, wird erkannt, und stderr sagt es."""
    path = write_wav(rig.home / "x.wav", speak("die rechnung kommt morgen", 48000), 48000, channels=2)
    path.write_bytes(path.read_bytes()[: 44 + 2 * 48000 * 4 - 1])  # nach zwei Wörtern und mitten in einem Wert
    code, out, err = run_file(path)
    assert (code, out) == (0, "die rechnung kommt morgen\n"[:len(out)]) and out.startswith("die rechnung")
    assert "x.wav ist abgeschnitten" in err


@pytest.mark.parametrize("riff, data", [(0, 0), (0xFFFFFFFF, 0xFFFFFFFF), (0x7FFFFFFF, 0x7FFFFFDB), (None, 0)])
def test_length_unknown_when_header_was_written(rig, run_file, riff, data):
    """Programme, die in eine Leitung schreiben, kennen die Länge vorher nicht. Der Ton ist trotzdem da."""
    path = write_wav(rig.home / "x.wav", speak("hallo welt"), 16000)
    change_header(path, riff, data)
    code, out, err = run_file(path)
    assert (code, out) == (0, "hallo welt\n"), err
    assert "abgeschnitten" not in err


def test_empty_sound_with_other_data_behind(rig, run_file):
    """Kein Ton, dahinter nur Angaben zur Datei: Die sind kein Ton."""
    path = write_wav(rig.home / "x.wav", np.zeros(0), 16000)
    path.write_bytes(path.read_bytes() + b"LIST" + struct.pack("<I", 4) + b"INFO")
    code, out, err = run_file(path)
    assert (code, out) == (1, "") and "enthält keinen Ton" in err
