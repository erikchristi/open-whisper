"""Glättung und Erkennung über Cloud-Anbieter: Ausfälle, Datenschutz, Keys."""

import base64
import logging
from urllib.parse import quote

import pytest

from conftest import WORDS

KEY = "sk-geheim/4711+Xy="
RAW = "heute kommt die rechnung"


# ---- Glättung ----

@pytest.mark.xfail(strict=True, raises=AssertionError, reason="Thread C: Glättung")
def test_polished_text_is_pasted(rig):
    """Gutfall: Der geglättete Text wird eingefügt, ohne Hinweis auf einen Ausfall."""
    provider = rig.provider("mistral", KEY)
    rig.settings(polish=True, provider="mistral")
    rig.start()

    assert rig.dictate(RAW) == ["Heute kommt die rechnung."]
    assert provider.chats[0].key == KEY
    assert not rig.overlay.shows("ohne Glättung")


BAD_ANSWERS = {
    "leer": "",
    "null": None,
    "abgeschnitten": "Heute kommt die",
    "zu kurz": "Ok.",
    "zu lang": "Gern! Hier ist ein Entwurf für deine Rechnung. " * 30,  # geantwortet statt geglättet
}


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="Thread C: Rohtext mit Hinweis, wenn Glätten scheitert")
@pytest.mark.parametrize("problem", ["server aus", "keine Antwort", "401", "kein JSON", *BAD_ANSWERS])
def test_raw_text_survives_polish_failure(rig, problem):
    """Egal, was beim Glätten schiefgeht: Der Rohtext kommt unverändert an, mit Hinweis."""
    provider = rig.provider("mistral", KEY)
    rig.settings(polish=True, provider="mistral", polish_timeout_seconds=1)
    if problem in BAD_ANSWERS:
        provider.polish = lambda text: BAD_ANSWERS[problem]
        provider.finish_reason = "length" if problem == "abgeschnitten" else "stop"
    else:
        provider.fail(problem)
    rig.start()

    assert rig.dictate(RAW, timeout=8) == [RAW]
    assert provider.chats or problem == "server aus", "Es wurde gar nicht versucht zu glätten"
    assert rig.overlay.shows("ohne Glättung"), "Hinweis 'ohne Glättung' fehlt"


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="Thread C: Glättung in Abschnitten")
def test_long_text_loses_only_the_failing_section(rig):
    """Langer Text geht in Abschnitten hinaus. Scheitert einer, bleibt nur dieser roh."""
    def polish(text):
        if "heizöl" in text:
            raise ValueError
        return text.replace("Hier", "Dort")

    provider = rig.provider("mistral", KEY)
    provider.polish = polish
    rig.settings(polish=True, provider="mistral")
    # jedes gesprochene Wort wird zu einem ganzen Satz, zusammen über 4.000 Zeichen
    rig.asr.spelling = {word: f"Hier steht {word} und danach folgt noch ein ganz normaler Satz." for word in WORDS}
    sentences = list(rig.asr.spelling.values())
    rig.start()

    text, = rig.dictate(" ".join(WORDS))
    assert text.replace("Dort", "Hier").split() == " ".join(sentences).split(), "Sätze fehlen oder sind vertauscht"
    failed = next((r.text for r in provider.chats if "heizöl" in r.text), "")
    assert 0 < sum(s in failed for s in sentences) < len(sentences), "Der Text wurde nicht aufgeteilt"
    assert [s for s in sentences if s in text] == [s for s in sentences if s in failed]


# ---- Was den Rechner verlässt ----

@pytest.mark.xfail(strict=True, raises=AssertionError, reason="Thread C: Glättung, ohne sie beweist der Test nichts")
def test_local_recognition_sends_no_audio(rig):
    """Einstellung „Lokal“: Nur Text verlässt den Rechner, kein einziges Stück Aufnahme."""
    provider = rig.provider("mistral", KEY)
    rig.settings(asr="local", polish=True, provider="mistral")
    rig.start()

    rig.dictate(" ".join([RAW] * 5))  # 10 s Ton sind 320.000 Byte
    assert provider.chats, "Es ging gar nichts hinaus, der Test beweist so nichts"
    for request in provider.requests:
        assert "audio" not in request.path
        assert len(request.body) < 8_000, "Anfrage ist zu groß für reinen Text"
        assert b"input_audio" not in request.body


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="Thread C: Glättung mit Wörterbuch und Snippets")
def test_polish_request_contains_terms_but_no_snippet(rig):
    """Beim Glätten gehen die Wörterbuch-Begriffe mit, der Snippet-Text bleibt hier."""
    provider = rig.provider("mistral", KEY)
    rig.settings(polish=True, provider="mistral", dictionary=[{"write": "Logikfusion", "heard": ["logik fusion"]}],
                 snippets=[{"trigger": "meine signatur", "text": "Max Mustermann, Tel. 0123"}])
    rig.start()

    rig.dictate("bitte prüfen meine signatur")
    assert provider.chats, "Es wurde gar nicht geglättet"
    assert "Logikfusion" in provider.chats[0].instructions
    assert not any(b"Mustermann" in r.raw or b"0123" in r.raw for r in provider.requests)


@pytest.mark.parametrize("settings", [
    pytest.param({"asr": "mistral"}, id="Erkennung", marks=pytest.mark.xfail(
        strict=True, raises=AssertionError, reason="Thread B: Mistral-Erkennung, ohne sie beweist der Test nichts")),
    pytest.param({"polish": True}, id="Glaettung", marks=pytest.mark.xfail(
        strict=True, raises=AssertionError, reason="Thread C: Glättung, ohne sie beweist der Test nichts")),
])
def test_key_never_leaks(rig, caplog, capfd, settings):
    """Der Key steht in keiner Datei, keinem Log, keiner Ausgabe und nicht in der Pille, auch
    nicht verschlüsselt geschrieben und auch nicht, wenn die Fehlerantwort ihn enthält."""
    caplog.set_level(logging.DEBUG)
    provider = rig.provider("mistral", KEY)
    provider.fail("401")
    rig.settings(provider="mistral", **settings)
    rig.start()

    assert rig.dictate(RAW) == [RAW]
    assert provider.requests and provider.requests[0].key == KEY, "Der Key war gar nicht im Einsatz"
    rig.close()

    visible = "\n".join([caplog.text, *capfd.readouterr(), *rig.overlay.texts])
    # Base64 sieht je nach Zeichen davor anders aus, daher drei Verschiebungen ohne die Ränder
    encoded = [base64.b64encode(b" " * shift + KEY.encode()).decode()[4:-4] for shift in range(3)]
    for spelling in [KEY, quote(KEY, safe=""), *encoded]:
        assert spelling not in visible
        assert rig.files_containing(spelling) == []


# ---- Erkennung durch Mistral ----

@pytest.mark.xfail(strict=True, raises=AssertionError, reason="Thread B: Mistral-Erkennung")
def test_mistral_recognition(rig):
    """Einstellung „Mistral“: Der Text kommt vom Server, das Wörterbuch geht mit."""
    provider = rig.provider("mistral", KEY)
    rig.settings(asr="mistral", dictionary=[{"write": "Logikfusion", "heard": ["logik fusion"]}])
    rig.start()

    assert rig.dictate(RAW) == ["server " + RAW]
    request, = provider.transcriptions
    assert request.key == KEY
    bias = [value.decode() for name, value in request.form() if name.startswith("context_bias")]
    assert "Logikfusion" in " ".join(bias)


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="Thread B: Mistral-Erkennung mit lokalem Ersatz")
@pytest.mark.parametrize("problem", ["500", "server aus", "keine Antwort", "kein Key"])
def test_mistral_outage_falls_back_to_local(rig, problem):
    """Erst klappt Mistral, dann fällt es aus: Dieselbe Aufnahme wird lokal erkannt."""
    provider = rig.provider("mistral", KEY)
    rig.settings(asr="mistral")
    rig.start()
    assert rig.dictate("hallo welt") == ["server hallo welt"]

    rig.settings(asr_timeout_seconds=1)
    if problem == "kein Key":
        rig.set_key("mistral", None)
    else:
        provider.fail(problem)
    assert rig.dictate(RAW, timeout=8) == [RAW]
    assert problem != "kein Key" or len(provider.requests) == 1, "Anfrage ohne Key"


# ---- Anbieter und Keys ----

@pytest.mark.xfail(strict=True, raises=AssertionError, reason="Thread B und C: grün, sobald beide drin sind")
def test_two_providers_get_only_their_own_key(rig):
    """Mistral erkennt, OpenAI glättet, im selben Diktat: Jeder sieht nur den eigenen Key."""
    mistral = rig.provider("mistral", "sk-mistral")
    openai = rig.provider("openai", "sk-openai")
    rig.settings(asr="mistral", polish=True, provider="openai")
    rig.start()

    assert rig.dictate(RAW) == ["Server heute kommt die rechnung."]
    assert {r.key for r in mistral.requests} == {"sk-mistral"}
    assert {r.key for r in openai.requests} == {"sk-openai"}
    assert not any(b"sk-openai" in r.raw for r in mistral.requests)
    assert not any(b"sk-mistral" in r.raw for r in openai.requests)


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="Thread C: Glättung mit Anbieterwahl")
def test_new_key_and_provider_apply_to_next_dictation(rig):
    """Erst den Key ersetzt, dann den Anbieter gewechselt, ohne Neustart: Es gilt sofort das
    Neue, samt Modell, und der neue Anbieter sieht keinen alten Key."""
    old = rig.provider("mistral", "sk-alt")
    new = rig.provider("openai", "sk-neu")
    rig.settings(polish=True, provider="mistral", models={"mistral": "modell-alt", "openai": "modell-neu"})
    rig.start()

    rig.dictate("hallo")
    assert [r.key for r in old.chats] == ["sk-alt"]
    rig.set_key("mistral", "sk-ersetzt")
    rig.dictate("hallo")
    assert [r.key for r in old.chats] == ["sk-alt", "sk-ersetzt"]
    assert new.requests == []

    rig.settings(provider="openai")
    rig.dictate("welt")
    assert [r.key for r in new.chats] == ["sk-neu"]
    assert len(old.chats) == 2, "Der alte Anbieter wurde nach dem Wechsel noch gefragt"
    assert (old.chats[0].json()["model"], new.chats[0].json()["model"]) == ("modell-alt", "modell-neu")
    assert not any(b"sk-alt" in r.raw or b"sk-ersetzt" in r.raw for r in new.requests)


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="Thread C: Glättung mit Anbieterwahl")
@pytest.mark.parametrize("name, asked", [("groq", False), ("custom", True)])
def test_provider_without_key(rig, name, asked):
    """Ohne Key wird niemand gefragt, nur der eigene Server (z. B. Ollama) darf ohne arbeiten."""
    provider = rig.provider(name, None)
    rig.settings(polish=True, provider=name)
    rig.start()

    assert rig.dictate("morgen") == ["Morgen." if asked else "morgen"]
    assert bool(provider.requests) == asked
    assert rig.overlay.shows("ohne Glättung") != asked
