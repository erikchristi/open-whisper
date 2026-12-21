"""Wörterbuch, Snippets und Stil je App."""

import re

import pytest

from conftest import WORDS


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="Thread C: Wörterbuch")
@pytest.mark.parametrize("heard, write, spoken, spelling, expected", [
    ("ute", "Ute", "ute wartet eine minute häute", {}, "Ute wartet eine minute häute"),
    ("logik fusion", "Logikfusion", "hallo logik fusion und logik", {}, "hallo Logikfusion und logik"),
    ("öl", "Öl", "heizöl öl ölig", {}, "heizöl Öl ölig"),
    ("logik fusion", "Logikfusion", "logik fusion wartet", {"logik": "Logik", "fusion": "Fusion,"}, "Logikfusion, wartet"),
], ids=["nur ganze Woerter", "Wortgruppe", "Umlaut am Rand", "Gross und mit Komma"])
def test_dictionary_replaces_whole_words_only(rig, heard, write, spoken, spelling, expected):
    """„ute“ wird „Ute“, aber „minute“ bleibt. Gilt auch neben Umlauten, für Wortgruppen und
    wenn das Modell groß schreibt oder ein Satzzeichen anhängt."""
    rig.asr.spelling = spelling
    rig.settings(dictionary=[{"write": write, "heard": [heard]}])
    rig.start()

    assert rig.dictate(spoken) == [expected]


def mangle_links(text):
    """Modell, das Links „verbessert“ und Leerraum zusammenzieht."""
    return " ".join(text.replace("https://", "http://www.").replace("?a=1&b=2", "").split())


def drop_unknown_tokens(text):
    """Modell, das alles weglässt, was kein normales Wort ist (auch Platzhalter)."""
    return " ".join(word for word in text.split() if word.lower() in WORDS)


def reword_trigger(text):
    """Modell, das umformuliert: Wer erst danach nach dem Auslöser sucht, findet ihn nicht."""
    return re.sub("meine signatur", "unterschrift", text, flags=re.IGNORECASE)


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="Thread C: Snippets")
@pytest.mark.parametrize("model, spelling", [
    (mangle_links, {}), (drop_unknown_tokens, {}), (reword_trigger, {}),
    (mangle_links, {"meine": "Meine", "signatur": "Signatur."}),
], ids=["Links veraendert", "Unbekanntes weggelassen", "Ausloeser umformuliert", "Gross und mit Punkt"])
def test_snippet_stays_exact_despite_polishing(rig, model, spelling):
    """Der Snippet-Text kommt genau einmal und zeichengenau an, der Rest des Satzes bleibt."""
    snippet = "Viele Grüße\n  Max\nhttps://example.com/Termin?a=1&b=2"
    provider = rig.provider("mistral", "sk-test")
    provider.polish = model
    rig.asr.spelling = spelling
    rig.settings(polish=True, provider="mistral", snippets=[{"trigger": "meine signatur", "text": snippet}])
    rig.start()

    text, = rig.dictate("bitte prüfen meine signatur danke")
    assert text.count(snippet) == 1
    before, after = text.split(snippet)
    assert "bitte prüfen" in before.lower() and "danke" in after.lower()
    assert "signatur" not in (before + after).lower(), "Das Auslösewort steht noch im Text"
    assert provider.chats, "Es wurde gar nicht geglättet"


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="Thread C: Stil je App")
def test_style_depends_on_app_but_title_stays_private(rig):
    """In Outlook gelten andere Anweisungen als in Slack. Der Fenstertitel geht nie hinaus."""
    provider = rig.provider("mistral", "sk-test")
    rig.settings(polish=True, provider="mistral")
    rig.start()

    for rig.window in [("OUTLOOK.EXE", "Geheimkunde - Nachricht"), ("slack.exe", "Geheimkunde - Slack")]:
        rig.dictate("hallo welt")
    assert len(provider.chats) == 2, "Es wurde gar nicht geglättet"
    mail, chat = (request.instructions for request in provider.chats)
    assert mail != chat
    assert not any(b"Geheimkunde" in r.raw for r in provider.requests)
