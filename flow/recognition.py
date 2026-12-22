"""Schritt 1 der Verarbeitung: aus Ton wird Rohtext, lokal oder durch Mistral.

Bei asr="local" verlässt keine Aufnahme den Rechner. Bei asr="mistral" bleibt das lokale Modell
geladen und springt für dieselbe Aufnahme ein, wenn Mistral ausfällt.
"""

import logging

from flow import cloud_asr, providers, secrets

log = logging.getLogger(__name__)


def recognize(audio, cfg, transcriber):
    """Erkennt eine Aufnahme (float32, mono, cfg["sample_rate"]) mit den Einstellungen dieses Diktats.

    Ergebnis: (Rohtext, Hinweis). Der Rohtext ist leer, wenn nichts gesprochen wurde. Der Hinweis
    ist meist leer; er erscheint in der Pille hinter "Eingefügt", z. B. "lokal erkannt".
    Eine Exception heißt: nicht erkannt. Die Aufnahme ist dann schon gesichert, der Text der
    Exception steht in Pille und Log und darf deshalb nie einen Key enthalten.

    Läuft in einem Hintergrund-Thread und darf dauern.
    """
    if cfg["asr"] != "mistral":
        return transcriber.transcribe(audio), ""
    try:
        text = _ask_mistral(audio, cfg)
        if text:
            return text, ""
        reason = "nichts erkannt"  # bei Stille richtig, sonst weiß es das lokale Modell vielleicht besser
    except cloud_asr.CloudError as exc:
        reason = str(exc)
    log.warning("Mistral: %s. Erkenne lokal.", reason)
    return transcriber.transcribe(audio), f"lokal erkannt (Mistral: {reason})"


def _ask_mistral(audio, cfg):
    cfg, key = secrets.server_and_key("mistral", cfg)
    if not key:
        raise cloud_asr.CloudError("kein Key")
    if providers.uses_openrouter("mistral", cfg):  # dorthin geht nie Ton, das verspricht der Hinweis im Fenster
        raise cloud_asr.CloudError("Adresse gehört zu OpenRouter")
    url = cfg["provider_urls"].get("mistral")
    if url is None or url == "":
        url = cloud_asr.URL
    words = [entry.get("write") for entry in cfg["dictionary"] if isinstance(entry, dict)]
    return cloud_asr.transcribe(
        audio, cfg["sample_rate"], key,
        model=cfg["asr_model"],
        terms=[" ".join(word.split()) for word in words if isinstance(word, str) and word.strip()],
        url=url,
        timeout=cfg["asr_timeout_seconds"],
    )
