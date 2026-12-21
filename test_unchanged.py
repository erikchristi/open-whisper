"""Was sich NICHT ändern soll: Aufnahme und config.json verhalten sich wie am 21.12.2026.

testdata/recorder.json und testdata/config.json enthalten zufällig erzeugte Eingaben und die
Ergebnisse des damaligen Codes. Neu erzeugen (nur bei gewollter Änderung, Diff ansehen):

    UPDATE_GOLDEN=1 .venv-check/Scripts/python.exe -m pytest test_unchanged.py
"""

import hashlib
import json
import os
import random
from pathlib import Path

import numpy as np

TESTDATA = Path(__file__).resolve().parent / "testdata"


def check_golden(name, make_inputs, run):
    """Vergleicht run(Eingabe) für jeden gespeicherten Fall mit dem gespeicherten Ergebnis."""
    path = TESTDATA / name
    if os.environ.get("UPDATE_GOLDEN"):
        cases = [{"input": i, "output": run(i)} for i in make_inputs(random.Random(2026))]
        lines = ",\n".join(json.dumps(case, ensure_ascii=False) for case in cases)
        path.write_text(f"[\n{lines}\n]\n", encoding="utf-8", newline="\n")
    cases = json.loads(path.read_text(encoding="utf-8"))
    assert len(cases) >= 10
    for case in cases:
        assert run(case["input"]) == case["output"], f"Verhalten geändert bei {case['input']}"


def test_recorder_unchanged(rig):
    """Vorlauf, Zuschnitt und Zeitlimit, wenn das Mikrofon schon 16 kHz liefert."""
    from flow.recorder import Recorder

    def make_inputs(rng):
        return [{
            "pre_roll_seconds": rng.choice([0, 0.1, 0.25, 0.4, 0.6]),
            "max_seconds": rng.choice([0.5, 1, 2, 5]),
            "samples_before": rng.randint(0, 24000),
            "samples_recorded": rng.randint(0, 48000),
        } for _ in range(12)]

    def run(case):
        limits = []
        recorder = Recorder(pre_roll_seconds=case["pre_roll_seconds"], max_seconds=case["max_seconds"],
                            on_limit=lambda: limits.append(1))
        ramp = np.arange(1, 80000) % 9973 / 10000  # jede Stelle ist am Wert erkennbar
        recorder.open()
        rig.mic.feed(ramp[: case["samples_before"]])
        recorder.start()
        rig.mic.feed(ramp[case["samples_before"] :][: case["samples_recorded"]])
        audio = recorder.stop()
        recorder.close()
        return {
            "samples": len(audio),
            "first": round(float(audio[0]), 4) if len(audio) else None,
            "last": round(float(audio[-1]), 4) if len(audio) else None,
            "limit_calls": len(limits),
            "sha256": hashlib.sha256(audio.astype("<f4").tobytes()).hexdigest()[:16],
        }

    check_golden("recorder.json", make_inputs, run)


def test_config_loading_unchanged(tmp_path):
    """config.json laden: Vorgaben, eigene Werte, unbekannte Schlüssel, kaputte Datei.

    Verglichen werden nur die heutigen Schlüssel, neue dürfen dazukommen. max_seconds zählt
    nur, wenn es in der Datei steht, denn sein Standardwert ändert sich.
    """
    from flow.config import load_config

    def make_inputs(rng):
        values = {
            "hotkey_ptt": ["f7", "", None], "hotkey_toggle": ["ctrl+f9"], "device": ["cpu", "cuda"],
            "model": ["whisper-base", "größe-ä"], "quantization_gpu": ["fp16"], "quantization_cpu": [None],
            "sample_rate": [16000], "input_device": [0, 3, "Mikrofon"], "paste_method": ["type"],
            "pre_roll_seconds": [0, 1.5], "shortcuts_prompted": [True], "gibt_es_nicht": [1, "x"],
        }
        files = []
        for _ in range(9):
            keys = rng.sample(list(values), rng.randint(1, 7))
            files.append(json.dumps({"max_seconds": rng.randint(5, 900), **{k: rng.choice(values[k]) for k in keys}},
                                    ensure_ascii=False))
        return [*files, "", "{kaputt", None]  # None: Datei fehlt

    def run(content):
        path = tmp_path / "test-config.json"
        path.unlink(missing_ok=True)
        if content is not None:
            path.write_text(content, encoding="utf-8")
        cfg = load_config(path)
        assert "gibt_es_nicht" not in cfg
        known = ["hotkey_ptt", "hotkey_toggle", "device", "model", "quantization_gpu", "quantization_cpu", "sample_rate",
                 "input_device", "paste_method", "pre_roll_seconds", "shortcuts_prompted"]
        if content and "max_seconds" in content:
            known.append("max_seconds")
        return {k: cfg[k] for k in known}

    check_golden("config.json", make_inputs, run)
