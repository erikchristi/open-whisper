"""Vergleicht Umrechnung und Spracherkennungs-Modelle auf deutschen Aufnahmen.

    python scripts/bench_asr.py                       alles, auf CPU und (wenn vorhanden) GPU
    python scripts/bench_asr.py --teil modelle --geraet cuda --anzahl 50
    python scripts/bench_asr.py --eigene C:\\Aufnahmen --quellen    nur eigene Aufnahmen: satz1.wav + satz1.txt
    python scripts/bench_asr.py --eigene C:\\Aufnahmen --voxtral
                                                      dazu Mistral: KOSTET GELD, LÄDT DIE AUFNAHMEN HOCH

Braucht zusätzlich zu requirements.txt nur soundfile (liest MP3 und FLAC). Die Grafikkarte wird nur
gemessen, wenn die GPU-Variante von onnxruntime installiert ist. setup.bat richtet sie ein.

Öffentliche Aufnahmen, je --anzahl Stück, zufällig mit festem Startwert:

  fleurs    vorgelesene Wikipedia-Sätze, viele Stimmen. Nur 16 kHz, hier auf 48 kHz hochgerechnet:
            über 8 kHz ist nichts, die alte Umrechnung kann hier also kaum schaden. (CC-BY 4.0, Google)
  cv        Common Voice 17, je Sprecher höchstens ein Satz, eigene Mikrofone, MP3 mit 32 oder
            48 kHz (CC0, Mozilla)
  thorsten  eine Stimme, gutes Mikrofon, unkomprimiert 44,1 kHz (CC0, Thorsten-Voice)

Alle werden in 48 kHz vorgelegt, wie von einem üblichen Mikrofon, und dann wie in der App umgerechnet.
Eigene Aufnahmen sollten höchstens 30 s lang sein: Längere teilt nur die App, nicht dieser Vergleich.

Ausgabe: Wortfehlerrate mit 95-%-Bereich (Bootstrap über die Aufnahmen), Abstand zur ersten Zeile
desselben Vergleichs (paarweise, ebenfalls mit Bereich), Rechenzeit und Speicher. Enthält der
Bereich des Abstands die 0, ist der Unterschied nicht belegt.

Daten liegen in %LOCALAPPDATA%\\open-whisper-bench, Modelle im üblichen Cache von Hugging Face.
"""

import argparse
import csv
import ctypes
import ctypes.wintypes
import json
import os
import random
import re
import subprocess
import sys
import tarfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

MIC_RATE, MODEL_RATE = 48000, 16000
VOXTRAL_PRICE = 0.0035  # $ je Minute, voxtral-mini-transcribe-3, Stand 21.12.2026
PARAKEET = "nemo-parakeet-tdt-0.6b-v3"
EXACT = PARAKEET + " (volle Genauigkeit)"
MODELS = {  # Name: (Quantisierung CPU, Quantisierung GPU, Optionen)
    PARAKEET: ("int8", None, {}),
    EXACT: (None, None, {}),  # wie quantization_cpu = null; auf der GPU rechnet Parakeet immer so
    # nur in voller Genauigkeit: int8 liefert Unsinn, und fp16 kann onnx-asr 0.13 nicht laden
    "nemo-canary-1b-v2": (None, None, {"language": "de", "target_language": "de", "pnc": True}),
    "onnx-community/whisper-large-v3-turbo": ("int8", "fp16", {"language": "de"}),
}
HUGGINGFACE = "https://huggingface.co/datasets"


# ---- Aufnahmen: Liste von (Datei, gesprochener Text) ----

def download(url, path):
    if not path.exists():
        print(f"Lade {path.name}", flush=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".teil")
        for wait in (10, 30, 60, None):
            try:
                urllib.request.urlretrieve(url, part)
                break
            except urllib.error.HTTPError as exc:
                if exc.code != 429 or wait is None:  # 429: zu viele Anfragen, später noch einmal
                    raise
                time.sleep(wait)
        os.replace(part, path)
    return path


def extract(archive, names, folder):
    """Holt nur die gewünschten Dateien aus dem Archiv, ohne die Pfade darin zu benutzen."""
    folder.mkdir(parents=True, exist_ok=True)
    missing = {name for name in names if not (folder / name).exists()}
    if missing:
        with tarfile.open(archive) as tar:
            for member in tar:
                name = Path(member.name).name
                if name in missing and member.isfile():
                    (folder / name).write_bytes(tar.extractfile(member).read())
    return [folder / name for name in names]


def read_table(path, **options):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE, **options))


def load_fleurs(cache, count, rng):
    base = f"{HUGGINGFACE}/google/fleurs/resolve/main/data/de_de"
    rows = read_table(download(f"{base}/test.tsv", cache / "fleurs" / "test.tsv"))
    sentences = {}  # derselbe Satz kommt von mehreren Sprechern vor; jeder zählt einmal
    for row in rng.sample(rows, len(rows)):
        sentences.setdefault(row[0], (row[1], row[2]))
    chosen = list(sentences.values())[:count]
    archive = download(f"{base}/audio/test.tar.gz", cache / "fleurs" / "test.tar.gz")
    files = extract(archive, [name for name, _ in chosen], cache / "fleurs" / "audio")
    return [(file, text) for file, (_, text) in zip(files, chosen, strict=True)]


def load_cv(cache, count, rng):
    base = f"{HUGGINGFACE}/fsicoli/common_voice_17_0/resolve/main"
    head, *rows = read_table(download(f"{base}/transcript/de/test.tsv", cache / "cv" / "test.tsv"))
    speaker, name, text = (head.index(column) for column in ("client_id", "path", "sentence"))
    by_speaker = {}
    for row in rng.sample(rows, len(rows)):
        by_speaker.setdefault(row[speaker], (row[name], row[text]))
    chosen = list(by_speaker.values())[:count]
    archive = download(f"{base}/audio/de/test/de_test_0.tar", cache / "cv" / "test.tar")
    files = extract(archive, [name for name, _ in chosen], cache / "cv" / "audio")
    return [(file, text) for file, (_, text) in zip(files, chosen, strict=True)]


def load_thorsten(cache, count, rng):
    folder = cache / "thorsten"
    index = folder / f"saetze_{count}.json"
    if not index.exists():
        found = []
        for start in rng.sample(range(0, 12000, 100), -(-count // 100)):  # höchstens 100 Sätze je Anfrage
            query = urllib.parse.urlencode({"dataset": "Thorsten-Voice/TV-44kHz-Full", "config": "TV-2022.10-Neutral",
                                            "split": "train", "offset": start, "length": min(100, count)})
            page = download(f"https://datasets-server.huggingface.co/rows?{query}", folder / f"liste_{start}_{count}.json")
            for item in json.loads(page.read_text(encoding="utf-8"))["rows"]:
                file = download(item["row"]["audio"][0]["src"], folder / f"{item['row_idx']}.wav")
                found.append((file.name, item["row"]["text"]))
        index.write_text(json.dumps(found[:count], ensure_ascii=False), encoding="utf-8")
    return [(folder / name, text) for name, text in json.loads(index.read_text(encoding="utf-8"))]


def load_own(folder):
    return [(wav, wav.with_suffix(".txt").read_text(encoding="utf-8-sig"))
            for wav in sorted(folder.glob("*.wav")) if wav.with_suffix(".txt").exists()]


SOURCES = {"fleurs": load_fleurs, "cv": load_cv, "thorsten": load_thorsten}


def read_mic(path):
    """Eine Aufnahme, wie ein 48-kHz-Mikrofon sie liefern würde."""
    import soundfile
    import soxr

    audio, rate = soundfile.read(path, dtype="float32", always_2d=True)
    return soxr.resample(audio.mean(axis=1), rate, MIC_RATE, "VHQ").astype(np.float32)


# ---- Umrechnung ----

def resample_old(audio, src_rate, dst_rate):
    """So rechnete die App bis Dezember 2026 um: ohne Tiefpass."""
    count = int(len(audio) * dst_rate / src_rate)
    source = np.linspace(0.0, 1.0, len(audio), endpoint=False)
    return np.interp(np.linspace(0.0, 1.0, count, endpoint=False), source, audio).astype(np.float32)


def resample_new(audio, src_rate, dst_rate):
    from flow.recorder import resample

    return resample(audio, src_rate, dst_rate)


RESAMPLERS = {"neu": resample_new, "alt": resample_old}


# ---- Wortfehlerrate ----

ONES = ("null ein zwei drei vier fünf sechs sieben acht neun zehn elf zwölf dreizehn vierzehn fünfzehn "
        "sechzehn siebzehn achtzehn neunzehn").split()
TENS = "_ _ zwanzig dreißig vierzig fünfzig sechzig siebzig achtzig neunzig".split()


def spell(n):
    """Zahl als deutsches Wort; 1100 bis 1999 wie eine Jahreszahl."""
    if n < 20:
        return ONES[n]
    if n < 100:
        return (ONES[n % 10] + "und" if n % 10 else "") + TENS[n // 10]
    size, name = (100, "hundert") if n < 1000 or 1100 <= n < 2000 else (1000, "tausend")
    return spell(n // size) + name + (spell(n % size) if n % size else "")


def normalize(text):
    """Für alle gleich: klein, Ziffern als Wörter, ß wie ss, ohne Satzzeichen."""
    text = unicodedata.normalize("NFKC", text).lower()
    text = re.sub(r"(?<=\d)[.\s](?=\d{3}\b)", "", text)  # 10.000 -> 10000
    text = re.sub(r"\d+", lambda m: f" {spell(int(m[0]))} " if len(m[0]) <= 6 else m[0], text)
    text = text.replace("%", " prozent ").replace("€", " euro ").replace("&", " und ").replace("ß", "ss")
    text = re.sub(r"\beins\b", "ein", text)
    return re.sub(r"[^\w]+|_", " ", text).split()


def word_errors(reference, hypothesis):
    row = list(range(len(hypothesis) + 1))
    for i, word in enumerate(reference, 1):
        diagonal, row[0] = row[0], i
        for j, other in enumerate(hypothesis, 1):
            diagonal, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, diagonal + (word != other))
    return row[-1]


def interval(errors, words, rounds=5000):
    """Wortfehlerrate in % und der Bereich, in dem sie mit 95 % liegt."""
    errors, words = np.asarray(errors), np.asarray(words)
    pick = np.random.default_rng(1).integers(0, len(words), (rounds, len(words)))
    low, high = np.percentile(100 * errors[pick].sum(1) / words[pick].sum(1), [2.5, 97.5])
    return 100 * errors.sum() / words.sum(), low, high


# ---- ein Lauf = ein Modell auf einem Gerät, in eigenem Prozess (sonst mischt sich der Speicher) ----

def peak_ram():
    class Counters(ctypes.Structure):
        _fields_ = [("cb", ctypes.wintypes.DWORD), ("faults", ctypes.wintypes.DWORD),
                    *((name, ctypes.c_size_t) for name in ("peak_working_set", "working_set", "a", "b", "c", "d",
                                                           "pagefile", "peak_pagefile"))]
    counters = Counters(cb=ctypes.sizeof(Counters))
    process = ctypes.windll.kernel32.GetCurrentProcess
    process.restype = ctypes.wintypes.HANDLE
    get_info = ctypes.windll.psapi.GetProcessMemoryInfo
    get_info.argtypes = [ctypes.wintypes.HANDLE, ctypes.c_void_p, ctypes.wintypes.DWORD]
    get_info(process(), ctypes.byref(counters), counters.cb)
    return counters.peak_working_set / 1e9


class VramMeter:
    """Grafikspeicher nur dieses Prozesses, jede Sekunde aus den Windows-Leistungszählern."""

    def __init__(self):
        script = rf"Get-Counter '\GPU Process Memory(pid_{os.getpid()}_*)\Dedicated Usage' -Continuous -ErrorAction " \
                 r"SilentlyContinue | % { ($_.CounterSamples | Measure-Object CookedValue -Sum).Sum }"
        self._process = subprocess.Popen(["powershell", "-NoProfile", "-Command", script],
                                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)

    def stop(self):
        time.sleep(2)
        self._process.kill()
        values = [float(line.replace(",", ".")) for line in self._process.stdout if line.strip()]
        return max(values, default=0) / 1e9


def run_local(job):
    """Erkennt alle Aufnahmen mit einem Modell. Ergebnis: Texte je Umrechnung, Zeit, Speicher."""
    import onnx_asr
    import onnxruntime

    from flow.transcriber import _add_cuda_dll_dirs, _sessions

    onnxruntime.set_default_logger_severity(3)
    cpu_type, gpu_type, options = MODELS[job["model"]]
    cuda = job["device"] == "cuda"
    if cuda:
        _add_cuda_dll_dirs()
        onnxruntime.preload_dlls()
    # Lade- und Messprozesse sollen sich nicht mischen: erst laden (samt Download), dann messen
    started = time.perf_counter()
    model = onnx_asr.load_model(job["model"].split(" ")[0], quantization=gpu_type if cuda else cpu_type,
                                providers=["CUDAExecutionProvider" if cuda else "CPUExecutionProvider"])
    load_seconds = time.perf_counter() - started
    if cuda and not any("CUDAExecutionProvider" in s.get_providers() for s in _sessions(model)):
        raise RuntimeError("Das Modell läuft nicht auf der Grafikkarte")
    model.recognize(np.zeros(MODEL_RATE, dtype=np.float32), **options)
    meter = VramMeter() if cuda else None
    texts, seconds, audio_seconds = {}, 0.0, 0.0
    try:
        for file, _ in job["clips"]:
            mic = read_mic(file)
            for name in job["resamplers"]:
                audio = RESAMPLERS[name](mic, MIC_RATE, MODEL_RATE)
                started = time.perf_counter()
                texts.setdefault(name, []).append(model.recognize(audio, sample_rate=MODEL_RATE, **options))
                seconds += time.perf_counter() - started
                audio_seconds += len(audio) / MODEL_RATE
    finally:
        vram = meter.stop() if meter else None  # sonst liefe der Zähler nach einem Absturz weiter
    return {"texts": texts, "seconds_per_minute": 60 * seconds / audio_seconds, "load_seconds": load_seconds,
            "ram": peak_ram(), "vram": vram}


def run_voxtral(job):
    from flow import cloud_asr, secrets

    key = secrets.get_key("mistral")
    if not key:
        raise RuntimeError("Kein Mistral-Key hinterlegt (Einstellungen der App)")
    texts, seconds, audio_seconds = [], 0.0, 0.0
    for file, _ in job["clips"]:
        audio = resample_new(read_mic(file), MIC_RATE, MODEL_RATE)
        for wait in (5, 20, None):
            started = time.perf_counter()
            try:
                texts.append(cloud_asr.transcribe(audio, MODEL_RATE, key))
                break
            except cloud_asr.CloudError:  # etwa "Limit erreicht"
                if wait is None:
                    raise
                time.sleep(wait)
        seconds += time.perf_counter() - started
        audio_seconds += len(audio) / MODEL_RATE
    return {"texts": {"neu": texts}, "seconds_per_minute": 60 * seconds / audio_seconds, "load_seconds": 0,
            "ram": peak_ram(), "vram": None}


def start_run(cache, job):
    """Führt einen Lauf in einem eigenen Prozess aus. Ergebnis None: gescheitert."""
    job_path, result_path = cache / "auftrag.json", cache / "ergebnis.json"
    job_path.write_text(json.dumps({**job, "clips": [(str(file), text) for file, text in job["clips"]]}), "utf-8")
    result_path.unlink(missing_ok=True)
    print(f"  {job['model']} auf {job['device']} ...", flush=True)
    subprocess.run([sys.executable, __file__, "--lauf", str(job_path), str(result_path)])
    return json.loads(result_path.read_text("utf-8")) if result_path.exists() else None


# ---- Ausgabe ----

def print_table(title, clips, rows):
    """rows: [(Name, Texte, Lauf)]; die erste Zeile ist der Maßstab für den Abstand."""
    references = [normalize(text) for _, text in clips]
    words = [len(reference) for reference in references]
    print(f"\n{title}: {len(clips)} Aufnahmen, {sum(words)} Wörter")
    print(f"  {'':44} {'Fehler %':>8}  {'95 %':>14}  {'Abstand':>7}  {'95 %':>15}  "
          f"{'s/min':>6} {'RAM GB':>6} {'VRAM GB':>7}")
    base = None
    for name, texts, run in rows:
        errors = np.array([word_errors(r, normalize(t)) for r, t in zip(references, texts, strict=True)])
        rate, low, high = interval(errors, words)
        gap = ""
        if base is None:
            base = errors
        else:
            gap = "{:+7.2f}  {:+6.2f} .. {:+5.2f}".format(*interval(errors - base, words))
        vram = f"{run['vram']:7.1f}" if run["vram"] else ""
        print(f"  {name:44} {rate:8.2f}  {low:5.2f} .. {high:5.2f}  {gap:24}  "
              f"{run['seconds_per_minute']:6.2f} {run['ram']:6.1f} {vram}", flush=True)


def share_above_8_khz(clips):
    """Mittlerer Anteil der Energie über 8 kHz in dB: Nur was hier ist, kann die alte Umrechnung stören."""
    shares = []
    for file, _ in clips:
        power = np.abs(np.fft.rfft(read_mic(file))) ** 2
        shares.append(power[len(power) // 3 :].sum() / power.sum())
    return 10 * np.log10(np.median(shares) + 1e-12)


def main():
    parser = argparse.ArgumentParser(description="Vergleicht Umrechnung und Modelle auf deutschen Aufnahmen.")
    parser.add_argument("--anzahl", type=int, default=150, help="Aufnahmen je Quelle (Standard: 150)")
    parser.add_argument("--teil", choices=("umrechnung", "modelle", "alles"), default="alles")
    parser.add_argument("--geraet", choices=("cpu", "cuda", "alle"), default="alle")
    parser.add_argument("--quellen", nargs="*", choices=SOURCES, default=list(SOURCES), help="leer: keine öffentlichen")
    parser.add_argument("--modelle", nargs="*", choices=MODELS, default=list(MODELS), help="lokale Modelle; leer: keine")
    parser.add_argument("--eigene", type=Path, metavar="ORDNER", help="eigene Aufnahmen: je WAV eine gleichnamige .txt")
    parser.add_argument("--voxtral", action="store_true", help="auch Mistral messen: kostet Geld, lädt Aufnahmen hoch")
    parser.add_argument("--cache", type=Path, default=Path(os.environ["LOCALAPPDATA"]) / "open-whisper-bench")
    parser.add_argument("--lauf", nargs=2, type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    if args.lauf:
        from flow import hard_exit

        job = json.loads(args.lauf[0].read_text("utf-8"))
        result = (run_voxtral if job["model"] == "voxtral" else run_local)(job)
        args.lauf[1].write_text(json.dumps(result), "utf-8")
        hard_exit(0)

    import onnxruntime

    devices = ["cpu", "cuda"] if "CUDAExecutionProvider" in onnxruntime.get_available_providers() else ["cpu"]
    devices = [d for d in devices if args.geraet in (d, "alle")]
    args.cache.mkdir(parents=True, exist_ok=True)
    sets = {name: SOURCES[name](args.cache, args.anzahl, random.Random(2026)) for name in args.quellen}
    if args.eigene:
        sets["eigene"] = load_own(args.eigene)
    for name, clips in sets.items():
        print(f"{name}: {len(clips)} Aufnahmen, Energie über 8 kHz {share_above_8_khz(clips):.0f} dB")
    every = [clip for clips in sets.values() for clip in clips]

    jobs = [{"model": model, "device": device, "clips": every,
             "resamplers": list(RESAMPLERS) if args.teil != "modelle" and model == PARAKEET else ["neu"]}
            for model in (args.modelle if args.teil != "umrechnung" else [PARAKEET]) for device in devices
            if (model, device) != (EXACT, "cuda")]
    if args.voxtral:
        minutes = sum(len(read_mic(file)) for file, _ in every) / MIC_RATE / 60
        print(f"Mistral bekommt {len(every)} Aufnahmen, {minutes:.1f} min, etwa {minutes * VOXTRAL_PRICE:.3f} $")
        jobs.append({"model": "voxtral", "device": "cloud", "clips": every, "resamplers": ["neu"]})
    runs = [(job, result) for job in jobs if (result := start_run(args.cache, job))]

    def texts_of(result, resampler, name):
        start = list(sets).index(name)
        offset = sum(len(c) for c in list(sets.values())[:start])
        return result["texts"][resampler][offset : offset + len(sets[name])]

    for name, clips in sets.items():
        if args.teil != "modelle":
            print_table(f"Umrechnung mit Parakeet v3, {name}", clips, [
                (f"{label} ({job['device']})", texts_of(result, kind, name), result)
                for job, result in runs if job["model"] == PARAKEET
                for kind, label in (("alt", "alt: ohne Tiefpass"), ("neu", "neu: mit Tiefpass"))])
        if args.teil != "umrechnung":
            print_table(f"Modelle, {name}", clips, [
                (f"{job['model'].split('/')[-1]} ({job['device']})", texts_of(result, "neu", name), result)
                for job, result in runs])
    for job, result in runs:
        print(f"Laden: {job['model']} ({job['device']}) {result['load_seconds']:.0f} s")


if __name__ == "__main__":
    main()
