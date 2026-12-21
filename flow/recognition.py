"""Schritt 1 der Verarbeitung: aus Ton wird Rohtext. Gehört Thread B.

Heute wird immer lokal erkannt; asr, asr_model, asr_timeout_seconds und dictionary haben noch
keine Wirkung.
"""


def recognize(audio, cfg, transcriber):
    """Erkennt eine Aufnahme (float32, mono, cfg["sample_rate"]) mit den Einstellungen dieses Diktats.

    Ergebnis: (Rohtext, Hinweis). Der Rohtext ist leer, wenn nichts gesprochen wurde. Der Hinweis
    ist meist leer; er erscheint in der Pille hinter "Eingefügt", z. B. "lokal erkannt".
    Eine Exception heißt: nicht erkannt. Die Aufnahme ist dann schon gesichert, der Text der
    Exception steht in Pille und Log und darf deshalb nie einen Key enthalten.

    Läuft in einem Hintergrund-Thread und darf dauern.
    """
    return transcriber.transcribe(audio), ""
