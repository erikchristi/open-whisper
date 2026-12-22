"""API-Keys in der Windows-Anmeldeinformationsverwaltung (keyring), je Anbieter einer.

Ein Key steht nie in einer Datei, im Log oder in einer Fehlermeldung. Deshalb wird von
Fehlern der Ablage nur die Art gemeldet, nie ihr Text.

Immer als "from flow import secrets" einbinden: "import secrets" ist das Modul von Python.
"""

import logging

from flow.config import load_config

log = logging.getLogger(__name__)

SERVICE = "open-whisper"


def get_key(provider):
    """Der Key eines Anbieters oder None. Eine fehlende oder gestörte Ablage heißt: kein Key."""
    try:
        import keyring

        return keyring.get_password(SERVICE, provider) or None
    except Exception as exc:
        log.warning("Key-Ablage nicht lesbar (%s)", type(exc).__name__)
        return None


def server_and_key(provider, cfg):
    """Adresse und Key eines Anbieters aus demselben Stand, dem von jetzt. Unmittelbar vor jeder Anfrage
    aufrufen: cfg stammt vom Beginn des Diktats, und inzwischen können beide neu gespeichert sein. Ein Key
    darf nie an eine Adresse gehen, zu der er nicht gehört.

    Ergebnis: (cfg, Key oder None). Gilt inzwischen eine andere Adresse, steht sie in der gelieferten Kopie,
    zusammen mit den Modellen dazu. Auch die Zustimmung zu OpenRouter ist die von jetzt. Der Key steht nie darin.

    Das Einstellungsfenster löscht bei einer neuen Adresse erst den alten Key, speichert dann die Adresse und
    zuletzt den neuen Key. Ist die Adresse vor und nach dem Lesen des Keys dieselbe, gehört er also zu ihr.
    """
    for _attempt in range(5):
        now = load_config()
        key = get_key(provider)
        cfg = {**cfg, "openrouter_accepted": now["openrouter_accepted"]}
        if _address(provider, load_config()) == _address(provider, now):
            if _address(provider, now) != _address(provider, cfg):
                cfg = {**cfg, **{name: now[name] for name in ("provider_urls", "models", "asr_model")}}
            return cfg, key
    log.warning("Die Adresse ändert sich laufend, es geht kein Key hinaus")
    return cfg, None


def _address(provider, cfg):
    return cfg["provider_urls"].get(provider)


def set_key(provider, key):
    """Speichert oder ersetzt einen Key. Ergebnis: True, wenn er danach wirklich dort liegt."""
    key = "".join(key.split())  # beim Einfügen aus dem Browser kommen gern Leerzeichen und Umbrüche mit
    if not key:
        return False
    try:
        import keyring

        keyring.set_password(SERVICE, provider, key)
    except Exception as exc:
        log.error("Key konnte nicht gespeichert werden (%s)", type(exc).__name__)
        return False
    return get_key(provider) == key  # die Null-Ablage nimmt alles an und behält nichts


def delete_key(provider):
    """Löscht einen Key. Ergebnis: True, wenn danach keiner mehr da ist."""
    try:
        import keyring

        if keyring.get_password(SERVICE, provider) is not None:
            keyring.delete_password(SERVICE, provider)
        return True
    except Exception as exc:
        log.error("Key konnte nicht gelöscht werden (%s)", type(exc).__name__)
        return False
