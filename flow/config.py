"""Einstellungen laden und speichern.

Drei Schichten, die spätere überstimmt die frühere:

  DEFAULTS                              eingebaute Vorgaben
  config.json (Projektordner)           Voreinstellungen, mit eingecheckt; die App schreibt hier nie
  %APPDATA%\\open-whisper\\settings.json  persönliche Einstellungen

Die App lädt zu Beginn jedes Diktats neu, Änderungen gelten also ab dem nächsten Diktat.
Ausnahme sind die RESTART_KEYS: Tasten, Mikrofon und lokales Modell richtet die App beim Start
ein. Nur die Tasten übernimmt sie auch sofort, wenn das Einstellungsfenster sie ändert.
"""

import copy
import json
import logging
import os
import time
from pathlib import Path

log = logging.getLogger(__name__)

PROJECT_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = PROJECT_DIR / "config.json"

DEFAULTS = {
    "hotkey_ptt": "f8",
    "hotkey_toggle": "f9",
    "device": "auto",
    "model": "nemo-parakeet-tdt-0.6b-v3",
    "quantization_gpu": None,
    "quantization_cpu": "int8",
    "sample_rate": 16000,
    "input_device": None,
    "paste_method": "clipboard",
    "max_seconds": 1200,
    "pre_roll_seconds": 0.4,
    "shortcuts_prompted": False,
    # Erkennung
    "asr": "local",                # "local" | "mistral"
    "asr_model": "",               # Modell für asr="mistral"; leer = Vorgabe von flow.recognition
    "asr_timeout_seconds": 60,     # danach wird lokal erkannt
    # Text
    "polish": True,
    "polish_timeout_seconds": 20,  # danach gilt der Rohtext
    "provider": "mistral",         # "mistral" | "openai" | "groq" | "google" | "deepseek" | "custom"
    "models": {},                  # {Anbieter: Modell}; fehlt einer, gilt die Vorgabe von flow.providers
    "provider_urls": {},           # {Anbieter: Basis-Adresse}; fehlt einer, gilt die übliche Adresse
    "dictionary": [],              # [{"write": "Logikfusion", "heard": ["logik fusion"]}]
    "snippets": [],                # [{"trigger": "meine signatur", "text": "Viele Grüße ..."}]
    # Verlauf
    "history": True,
}

RESTART_KEYS = ("hotkey_ptt", "hotkey_toggle", "input_device", "sample_rate", "pre_roll_seconds",
                "device", "model", "quantization_gpu", "quantization_cpu")
NULLABLE = ("hotkey_ptt", "hotkey_toggle", "input_device", "quantization_gpu", "quantization_cpu")
KINDS = {"input_device": (int, str), "quantization_gpu": str}  # wo die Vorgabe None ist
MINIMUM = {"sample_rate": 8000, "max_seconds": 1, "pre_roll_seconds": 0,
           "asr_timeout_seconds": 0.1, "polish_timeout_seconds": 0.1}

# Gilt, wenn eine Datei unlesbar oder einer dieser Werte unbrauchbar ist: Wer etwas abgeschaltet
# hat, bei dem darf ein Tippfehler es nicht wieder einschalten.
PRIVATE = {"history": False, "polish": False, "asr": "local"}

_last_good = None  # settings.json, wie sie zuletzt lesbar war
_problem = ""


def data_dir():
    """Ordner für alles Persönliche: Einstellungen, Verlauf, gesicherte Aufnahmen."""
    return Path(os.environ["APPDATA"]) / "open-whisper"


def load_config(path=None):
    """Alle Optionen aus DEFAULTS, überstimmt von config.json und settings.json.

    Ist settings.json unlesbar, gilt ihr letzter lesbarer Stand, sonst PRIVATE.
    """
    global _last_good, _problem
    _problem = ""
    cfg = _load_base(path)
    try:
        own = _last_good = _load_options(data_dir() / "settings.json")
    except (ValueError, OSError):
        own = _last_good or PRIVATE
    return {**cfg, **own}


def settings_problem():
    """Kurze Meldung für den Nutzer, wenn beim letzten load_config() etwas unbrauchbar war."""
    return _problem


def save_settings(changes):
    """Speichert geänderte Optionen in settings.json. Ergebnis: True, wenn das geklappt hat.

    Was der Voreinstellung entspricht und noch nicht in der Datei steht, bleibt draußen, damit
    spätere Voreinstellungen durchkommen. Andere Einträge der Datei bleiben unangetastet.
    """
    path = data_dir() / "settings.json"
    base = _load_base()
    try:
        stored = read_or_set_aside(path, dict, instead=_last_good or PRIVATE)
        stored.update({k: v for k, v in changes.items() if k in DEFAULTS and (k in stored or v != base[k])})
        write_json(path, stored)
        return True
    except OSError as exc:
        log.error("settings.json konnte nicht geschrieben werden (%s).", exc)
        return False


def _load_base(path=None):
    try:
        found = _load_options(Path(path) if path else CONFIG_PATH)
    except (ValueError, OSError):
        found = PRIVATE
    return {**copy.deepcopy(DEFAULTS), **found}


def _load_options(path):
    """Die brauchbaren Optionen einer Datei; keine, wenn sie fehlt."""
    global _problem
    try:
        found = _read_json(path, dict)
    except FileNotFoundError:
        return {}
    except (ValueError, OSError) as exc:
        log.error("%s konnte nicht gelesen werden (%s)", path.name, exc)
        _problem = f"{path.name} ist nicht lesbar"
        raise
    unknown = set(found) - set(DEFAULTS)
    if unknown:
        log.warning("Unbekannte Optionen in %s: %s", path.name, ", ".join(sorted(unknown)))
    unusable = {k for k in set(found) - unknown if not _fits(k, found[k])}
    if unusable:
        _problem = f"unbrauchbar in {path.name}: {', '.join(sorted(unusable))}"
        log.warning("Werte %s", _problem)
    usable = {k: v for k, v in found.items() if k not in unknown | unusable}
    return usable | {k: v for k, v in PRIVATE.items() if k in unusable}


def _fits(key, value):
    """Hat der Wert Typ und Größe, mit denen die App arbeiten kann? Sonst käme der Fehler erst
    mitten im Diktat."""
    if value is None:
        return key in NULLABLE
    if key in MINIMUM:
        return type(value) in (int, float) and MINIMUM[key] <= value < 1e9
    kind = KINDS.get(key, type(DEFAULTS[key]))
    return isinstance(value, kind) and (kind is bool or not isinstance(value, bool))


# ---- JSON-Dateien im Datenordner (auch vom Verlauf genutzt) ----

def _read_json(path, kind):
    data = json.loads(path.read_text(encoding="utf-8-sig"))  # -sig: Windows-Editoren setzen gern ein BOM
    if not isinstance(data, kind):
        raise ValueError(f"{kind.__name__} erwartet")
    return data


def read_or_set_aside(path, kind, instead=()):
    """Liest eine Datei, die gleich überschrieben wird. Eine kaputte wird vorher umbenannt, damit
    ihr Inhalt nicht verloren geht; geliefert wird dann `instead`."""
    try:
        return _read_json(path, kind)
    except FileNotFoundError:
        return kind()
    except ValueError as exc:
        backup = path.with_name(f"{path.stem}.kaputt-{time.strftime('%Y%m%d-%H%M%S')}{path.suffix}")
        os.replace(path, backup)
        log.error("%s ist kaputt (%s), aufgehoben als %s", path.name, exc, backup.name)
        return kind(instead)


def write_json(path, data):
    """Schreibt erst daneben und tauscht dann aus: Ein Absturz hinterlässt nie eine halbe Datei."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(temp, path)
