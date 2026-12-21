"""API-Keys in der Windows-Anmeldeinformationsverwaltung (keyring), je Anbieter einer.

Ein Key steht nie in einer Datei, im Log oder in einer Fehlermeldung. Deshalb wird von
Fehlern der Ablage nur die Art gemeldet, nie ihr Text.

Immer als "from flow import secrets" einbinden: "import secrets" ist das Modul von Python.
"""

import logging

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
