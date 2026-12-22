"""Cloud-Anbieter mit OpenAI-kompatibler Schnittstelle: Vorlagen und der HTTP-Verkehr mit ihnen.

Für das Einstellungsfenster (alle blockieren, also im Hintergrund-Thread aufrufen):

    PROVIDERS                                    {Anbieter: Provider}, in Anzeigereihenfolge
    list_models(provider, cfg, key=None)         -> [Modell, ...], sonst ProviderError
    find_models(provider, cfg, key=None)         -> {Modell: kostenlos?}, sonst ProviderError
    test_connection(provider, model, cfg, key=None) -> (geklappt, Meldung für den Nutzer)

Regeln für den Key: Er steht nur im Authorization-Kopf der einen Anfrage. Weiterleitungen werden
nicht verfolgt, und ohne https geht nichts hinaus außer an Rechner im eigenen Netz. An OpenRouter geht
gar nichts, solange cfg["openrouter_accepted"] nicht True ist, denn von dort geht der Text weiter. Fehler
melden wir nur mit festen eigenen Texten, denn die der Bibliotheken und Anbieter können den Key
enthalten.
"""

import http.client
import ipaddress
import json
import random
import re
import socket
import ssl
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import NamedTuple
from urllib.parse import urlsplit

from flow import secrets

MAX_REPLY = 4_000_000  # Byte; mehr liefert kein redlicher Anbieter
NO_CONSENT = "OpenRouter erst in den Einstellungen bestätigen"


class Provider(NamedTuple):
    label: str
    url: str
    model: str           # Vorgabe für die Glättung; leer = muss der Nutzer eintragen
    extras: dict         # Besonderheiten der Anfrage, vor allem: nicht lange nachdenken
    max_tokens: str = "max_tokens"  # so heißt dort die Obergrenze für die Antwort
    problems: dict = {}  # {HTTP-Code: Meldung}, wo ein Code beim Glätten dort etwas Eigenes bedeutet
    free_problems: dict = {}  # ebenso, bei kostenlosen Modellen zuerst; 429 gilt nur, wenn das Limit noch lange gilt
    list_checks_key: bool = True  # False: Die Modell-Liste kommt auch mit falschem Key


# Adressen, Modelle und Besonderheiten aus den Dokumentationen der Anbieter, Stand 21.12.2026
PROVIDERS = {
    # https://docs.mistral.ai/models/ministral-3-3b-25-12
    "mistral": Provider("Mistral", "https://api.mistral.ai/v1", "ministral-3b-2512", {"temperature": 0}),
    # https://developers.openai.com/api/docs/models/gpt-6-luna; denkt ohne Angabe auf Stufe "medium"
    "openai": Provider("OpenAI", "https://api.openai.com/v1", "gpt-6-luna",
                       {"reasoning_effort": "none"}, "max_completion_tokens"),
    # https://console.groq.com/docs/model/openai/gpt-oss-20b; ganz abschalten lässt sich das Denken nicht
    "groq": Provider("Groq", "https://api.groq.com/openai/v1", "openai/gpt-oss-20b",
                     {"temperature": 0, "reasoning_effort": "low", "include_reasoning": False}, "max_completion_tokens"),
    # https://aistudio.google.com/docs/openai; 2.5 Flash-Lite wäre billiger, ist für neue Kunden aber gesperrt
    "google": Provider("Google", "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-3.5-flash-lite",
                       {"temperature": 0, "reasoning_effort": "minimal"}),
    # https://api-docs.deepseek.com/guides/thinking_mode/; denkt ohne Angabe auf Stufe "high"
    "deepseek": Provider("DeepSeek", "https://api.deepseek.com", "deepseek-flash",
                         {"temperature": 0, "thinking": {"type": "disabled"}}),
    # https://openrouter.ai/docs/api/reference/overview; reicht den Text an den Betreiber des Modells weiter,
    # davor warnt das Einstellungsfenster. 404 und 503 kommen auch, wenn das Konto des Nutzers Betreiber ausschließt
    "openrouter": Provider("OpenRouter", "https://openrouter.ai/api/v1", "openai/gpt-6-luna",
                           {"temperature": 0, "reasoning": {"effort": "none"}},
                           problems={404: "Modell unbekannt oder im OpenRouter-Konto ausgeschlossen",
                                     502: "Das Modell ist gerade gestört, versuch es später",
                                     503: "Kein Betreiber frei oder im OpenRouter-Konto ausgeschlossen"},
                           # https://openrouter.ai/docs/faq; 50 Anfragen am Tag, ab 10 gekauften Credits 1000
                           free_problems={404: "Im OpenRouter-Konto nicht erlaubt oder nicht mehr verfügbar",
                                          429: "Tageslimit für kostenlose Modelle erreicht"},
                           list_checks_key=False),
    # Vorgabe ist Ollama auf diesem Rechner: https://docs.ollama.com/api/openai-compatibility
    "custom": Provider("Eigener Server", "http://127.0.0.1:11434/v1", "", {"temperature": 0}),
}


class ProviderError(Exception):
    """str(exc) ist eine kurze deutsche Meldung für den Nutzer und enthält nie einen Key."""


# ---- Für das Einstellungsfenster ----

NO_CHAT = re.compile(r"embed|whisper|tts|speech|audio|voxtral|transcribe|realtime|moderation|image|imagen|dall-e|sora"
                     r"|veo|lyria|ocr|rerank|guard", re.IGNORECASE)


def list_models(provider, cfg, key=None):
    """Namen der Modelle, die der Anbieter zum Glätten anbietet, sortiert.

    key: der gerade eingetippte Key; None = der gespeicherte. cfg: load_config(), auch mit noch
    nicht gespeicherten provider_urls. Scheitert es, kommt ProviderError mit einer Meldung für
    den Nutzer. Dauert höchstens etwa polish_timeout_seconds.
    """
    return list(find_models(provider, cfg, key))


def find_models(provider, cfg, key=None):
    """Wie list_models(), dazu zu jedem Namen, ob das Modell laut Anbieter nichts kostet. Das sagt nur OpenRouter."""
    reply = _bounded(cfg, lambda deadline: _request(provider, cfg, _key(provider, key), "/models", None, deadline))
    found = reply.get("data")
    if not isinstance(found, list):
        raise ProviderError("Der Anbieter liefert keine Modell-Liste")
    routed = provider == "openrouter"
    models = {m["id"].removeprefix("models/"): routed and _costs_nothing(m) for m in found  # Google stellt "models/" voran
              if isinstance(m, dict) and isinstance(m.get("id"), str) and _can_chat(m)
              and (not routed or _is_plain_text_model(m))}
    return dict(sorted(models.items()))


def sounds_free(model):
    """Kostenlos bei OpenRouter, nur am Namen erkannt, also ohne die Modell-Liste."""
    return model.endswith(":free") or model == "openrouter/free"


def _costs_nothing(model):
    """OpenRouter nennt Preise als Text, manche Modelle kosten je Anfrage. Im Zweifel: nicht kostenlos."""
    prices = model.get("pricing")
    if not isinstance(prices, dict):
        return False
    prices = prices.get("prompt"), prices.get("completion"), prices.get("request", "0")
    return all(isinstance(price, str) and re.fullmatch(r"0+(\.0*)?", price) for price in prices)


def _can_chat(model):
    if NO_CHAT.search(model["id"]):  # auch Audio-Modelle, die nebenbei chatten können
        return False
    abilities = model.get("capabilities")  # sagt nur Mistral
    return not isinstance(abilities, dict) or bool(abilities.get("completion_chat", True))


def _is_plain_text_model(model):
    """OpenRouter: ohne Stapel-Varianten, Aliase ("~firma/neuestes") und alles, was auch Bild oder Ton ausgibt."""
    details = model.get("architecture")
    output = details.get("output_modalities") if isinstance(details, dict) else None
    return not model["id"].startswith("~") and not model["id"].endswith(":batch") and output in (None, ["text"])


def test_connection(provider, model, cfg, key=None):
    """Probiert Key und Modell mit einer winzigen Anfrage aus. Ergebnis: (geklappt, Meldung).

    model: leer = Vorgabe des Anbieters. key und cfg wie bei list_models(). Löst nie eine
    Exception aus und dauert höchstens etwa polish_timeout_seconds.
    Meldungen z. B. "Verbindung steht, Antwort nach 0,8 s", "API-Key abgelehnt", "Modell
    unbekannt", "Anbieter nicht erreichbar", "Kein Guthaben oder Tarif beim Anbieter", "Zeitüberschreitung".
    """
    started = time.monotonic()
    try:
        messages = [{"role": "user", "content": "Antworte nur mit: ok"}]
        key = _key(provider, key)
        _bounded(cfg, lambda deadline: chat(provider, model, messages, 1000, cfg, key, deadline, patient=False))
    except ProviderError as exc:
        return False, str(exc)
    return True, f"Verbindung steht, Antwort nach {time.monotonic() - started:.1f} s".replace(".", ",")


test_connection.__test__ = False  # sonst hält pytest die Funktion für einen Test


def _bounded(cfg, job):
    """job(deadline) in einem eigenen Thread. So endet das Warten auch dann pünktlich, wenn der
    Server Kopfzeilen tröpfelt oder die Namensauflösung hängt; das bemerkt kein Socket-Timeout."""
    seconds = cfg["polish_timeout_seconds"]
    pool = ThreadPoolExecutor(1)
    try:
        return pool.submit(job, time.monotonic() + seconds).result(seconds)
    except TimeoutError:
        problem = ProviderError("Zeitüberschreitung")
    finally:
        pool.shutdown(wait=False)
    raise problem


def _key(provider, key):
    return secrets.get_key(provider) if key is None else "".join(key.split())


# ---- Chat-Anfrage ----

def chat(provider, model, messages, max_tokens, cfg, key, deadline, patient=True):
    """Eine Anfrage ohne Streaming. Ergebnis: der Antworttext. ProviderError, wenn keiner oder
    nur ein Teil davon ankam. deadline: Zeitpunkt auf der Uhr time.monotonic().
    patient: bei "zu viele Anfragen" bis dahin immer wieder versuchen."""
    template = _template(provider)
    needed = {"model": model or template.model, "messages": messages}
    body = {**needed, template.max_tokens: max_tokens, **template.extras}
    while True:
        try:
            return _content(_request(provider, cfg, key, "/chat/completions", body, deadline))
        except _Rejected:
            if body == needed:
                raise
            body = needed  # ein anderes Modell kennt vielleicht eine der Besonderheiten nicht
        except _Busy as busy:
            # gestreut, sonst kämen alle Abschnitte wieder im selben Moment
            wait = busy.wait + random.uniform(0.5, 1.5)
            if not patient or time.monotonic() + wait >= deadline:
                raise
            time.sleep(wait)


def _content(reply):
    try:
        choice = reply["choices"][0]
        content = choice["message"]["content"]
        if isinstance(content, list):  # Mistrals Denkmodelle liefern Teile: Gedanken und Text
            content = "".join(part["text"] for part in content if part.get("type") == "text")
        complete = choice.get("finish_reason") in ("stop", "eos", "", None)
    except (KeyError, IndexError, TypeError, AttributeError):
        complete, content = True, None
    if not isinstance(content, str) or not content.strip():
        raise ProviderError("Leere Antwort")
    if not complete:
        raise ProviderError("Unvollständige Antwort")
    return re.sub(r"^\s*<think>.*?</think>", "", content, flags=re.DOTALL).strip()  # kleine lokale Server


# ---- HTTP ----

class _Rejected(ProviderError):
    """Der Anbieter versteht die Anfrage nicht (400, 422)."""


class _Busy(ProviderError):
    """Zu viele Anfragen in kurzer Zeit (429). wait: So viele Sekunden verlangt der Anbieter Pause."""

    def __init__(self, wait):
        super().__init__("Zu viele Anfragen, bitte kurz warten")
        self.wait = wait


class _Unsafe(Exception):
    """Unverschlüsselt ins Internet: Verbindung ungenutzt geschlossen."""


class _LocalConnection(http.client.HTTPConnection):
    """Unverschlüsselt nur zu Rechnern im eigenen Netz, geprüft an der wirklichen Gegenstelle."""

    def connect(self):
        super().connect()
        if ipaddress.ip_address(self.sock.getpeername()[0].split("%")[0]).is_global:
            self.close()
            raise _Unsafe


class _LocalHandler(urllib.request.HTTPHandler):
    def http_open(self, request):
        return self.do_open(_LocalConnection, request)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args):
        return None  # aus der Weiterleitung wird ein HTTPError


def _template(provider):
    if provider not in PROVIDERS:
        raise ProviderError("Unbekannter Anbieter")
    return PROVIDERS[provider]


def base_url(provider, cfg):
    """Die geltende Basis-Adresse; ProviderError, wenn sie unbrauchbar ist."""
    own = cfg["provider_urls"].get(provider)
    url = (own.strip() if isinstance(own, str) else "") or _template(provider).url
    try:
        parts = urlsplit(url)
        extra = parts.query or parts.fragment or "@" in parts.netloc
        valid = parts.scheme in ("http", "https") and parts.hostname and not extra
    except ValueError:
        valid = False
    if not valid:
        raise ProviderError("Adresse ungültig, sie muss mit https:// beginnen")
    return url.rstrip("/")


def uses_openrouter(provider, cfg):
    """Geht die Anfrage an OpenRouter? Auch dann, wenn dessen Adresse bei einem anderen Anbieter eingetragen ist."""
    if provider == "openrouter":
        return True
    try:
        host = urlsplit(base_url(provider, cfg)).hostname.rstrip(".")
    except ProviderError:
        return False
    return host == "openrouter.ai" or host.endswith(".openrouter.ai")


def _request(provider, cfg, key, path, body, deadline):
    """Schickt body (None = GET) und liefert die JSON-Antwort. Jeder Fehler wird ein ProviderError."""
    url = base_url(provider, cfg) + path
    if uses_openrouter(provider, cfg) and cfg["openrouter_accepted"] is not True:
        raise ProviderError(NO_CONSENT)
    known = {}
    if body is not None:
        template = _template(provider)
        known = {**template.problems, **(template.free_problems if sounds_free(body["model"]) else {})}
    if not key and provider != "custom":
        raise ProviderError("Kein API-Key")
    if key and not (key.isascii() and key.isprintable()):
        raise ProviderError("API-Key enthält ungültige Zeichen")
    headers = {"Content-Type": "application/json", "Accept": "application/json",
               "User-Agent": "open-whisper"}  # Groq weist die Kennung von Python ab
    if key:
        headers["Authorization"] = f"Bearer {key}"
    # Proxy nur für https: dort sieht er die Anfrage nicht
    proxies = {scheme: proxy for scheme, proxy in urllib.request.getproxies().items() if scheme == "https"}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxies), _LocalHandler, _NoRedirect)
    try:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(url, data, headers)
        with opener.open(request, timeout=max(0.05, deadline - time.monotonic())) as response:
            reply = json.loads(_read(response, deadline))
        problem = _reply_problem(reply, known) if isinstance(reply, dict) else ProviderError("Unverständliche Antwort")
    except urllib.error.HTTPError as exc:
        problem = _http_problem(exc, deadline, known)
    except Exception as exc:
        problem = ProviderError(_network_problem(exc))
    if problem:  # erst hier auslösen, sonst hinge die ursprüngliche Exception (mit Key?) daran
        raise problem
    return reply


def _read(response, deadline):
    """Liest die Antwort und gibt auf, wenn sie nur noch tröpfelt."""
    data = b""
    while chunk := response.read1(65536):
        data += chunk
        if time.monotonic() > deadline:
            raise TimeoutError
        if len(data) > MAX_REPLY:
            raise ValueError
    return data


def _network_problem(exc):
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    if isinstance(reason, TimeoutError):
        return "Zeitüberschreitung"
    if isinstance(reason, _Unsafe):
        return "Adresse ohne https:// geht nur im eigenen Netz"
    if isinstance(reason, ssl.SSLError):
        return "Keine sichere Verbindung zum Anbieter"
    if isinstance(reason, socket.gaierror):
        return "Kein Internet oder Adresse falsch"
    if isinstance(reason, (OSError, http.client.HTTPException)):
        return "Anbieter nicht erreichbar"
    return "Unverständliche Antwort"


UNKNOWN_MODEL = re.compile(r"model[^\n]{0,120}(not (found|exist|supported)|(does not|doesn't) exist|decommissioned)"
                           r"|(invalid|unknown)[ _]model|model_not_found", re.IGNORECASE)
# "exceeded your current quota" allein genügt nicht: So meldet Google auch zu viele Anfragen
NO_CREDIT = re.compile(r"insufficient[ _](quota|balance|credit|funds)|credit balance|need a subscription", re.IGNORECASE)
SHARED_LIMIT = "upstream_provider_shared_pool"  # Kontingent, das sich bei OpenRouter alle Nutzer teilen
RESET_IN_TEXT = re.compile(r'"X-RateLimit-Reset"\s*:\s*"?(\d{13})\b', re.IGNORECASE)
RETRY_IN = re.compile(r"retry in (\d{1,5}(?:\.\d+)?) ?s", re.IGNORECASE)  # Google schreibt die Pause in den Text


def _http_problem(error, deadline, known=()):
    try:
        text = _read(error, deadline).decode("utf-8", "replace")
    except Exception:
        text = ""
    return _problem(error.code, text, error.headers, known)


def _reply_problem(reply, known):
    """Fehler, der mit HTTP 200 kommt: oben in der Antwort oder an der Auswahl, dann vielleicht mit halbem Text."""
    choices = reply.get("choices")
    choice = choices[0] if isinstance(choices, list) and choices else None
    error = reply.get("error") or (choice.get("error") if isinstance(choice, dict) else None)
    if not error:
        return None
    try:
        code = int(str(error["code"]))
    except (KeyError, TypeError, ValueError):
        code = 0
    if not 400 <= code <= 599:
        return ProviderError("Störung beim Anbieter")
    return _problem(code, json.dumps(error), {}, known)


def _limit_lasts(text, headers):
    """Gilt das Limit noch länger, also nicht nur für diese Minute? OpenRouter nennt den Zeitpunkt, ab dem es weitergeht,
    in Millisekunden seit 1970, als Kopfzeile oder in der Antwort."""
    reset = re.fullmatch(r"(\d{13})", headers.get("X-RateLimit-Reset", "")) or RESET_IN_TEXT.search(text)
    return bool(reset) and int(reset[1]) / 1000 - time.time() > 120


def _problem(code, text, headers, known):
    """Deutet eine Fehlerantwort. Ihr Text wird nur durchsucht und nie weitergegeben."""
    if code == 429 and code in known and SHARED_LIMIT in text:
        return ProviderError("Kostenloses Modell ist gerade überlastet")  # Warten hilft da selten
    if code in known and (code != 429 or _limit_lasts(text, headers)):
        return ProviderError(known[code])
    if code == 402 or NO_CREDIT.search(text):
        return ProviderError("Kein Guthaben oder Tarif beim Anbieter")
    if code == 401 or re.search(r"api[ _]key[ _](not valid|invalid)|invalid[ _]api[ _]key", text, re.IGNORECASE):
        return ProviderError("API-Key abgelehnt")
    if code in (400, 403, 404, 422) and UNKNOWN_MODEL.search(text):
        return ProviderError("Modell unbekannt")
    if code == 404:
        return ProviderError("Adresse oder Modell nicht gefunden")
    if code == 408:
        return ProviderError("Zeitüberschreitung")
    if code == 429:
        wait = re.fullmatch(r"(\d{1,5}(?:\.\d+)?)", headers.get("Retry-After", "")) or RETRY_IN.search(text)
        return _Busy(float(wait[1]) if wait else 0)
    if code in (400, 422):
        return _Rejected("Anfrage abgelehnt, passt das Modell?")
    if code == 403:
        return ProviderError("Zugriff verweigert")
    if 300 <= code < 400:
        return ProviderError("Adresse leitet weiter, bitte die richtige eintragen")
    return ProviderError(f"Störung beim Anbieter ({code})")
