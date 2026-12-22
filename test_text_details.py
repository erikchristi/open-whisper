"""Feinheiten der Textbearbeitung: Fälle, die in der Durchsicht falsch liefen."""

import json
import time

import pytest

RAW = "heute kommt die rechnung"


def polished(rig, spoken, answer, **settings):
    """Diktiert spoken wörtlich, der Anbieter antwortet answer. Ergebnis: (Text, Hinweis)."""
    from flow import config, polish

    provider = rig.provider("mistral", "sk-test")
    provider.polish = answer if callable(answer) else lambda text: answer
    rig.settings(polish=True, provider="mistral", **settings)
    return polish.finish_text(spoken, config.load_config(rig.config_path), ("", ""))


# ---- Wörterbuch und Snippets ----

@pytest.mark.parametrize("write, heard, spoken, expected", [
    ("Große Straße", ["lange straße"], "in der lange straße", "in der Große Straße"),
    ("Logikfusion", [], "die logikfusion kommt", "die Logikfusion kommt"),
    ("IT", ["ei ti"], "it is ei ti", "it is IT"),
    ("Logikfusion", ["logik fusion"], "der Logik. Fusion ist", "der Logik. Fusion ist"),
    ("Müller GmbH & Co. KG", ["müller gmbh"], "die Müller GmbH & Co. KG", "die Müller GmbH & Co. KG"),
], ids=["Eszett", "eigene Schreibweise", "Kurzes nur ueber heard", "nicht ueber Satzende", "nicht verdoppeln"])
def test_dictionary_details(write, heard, spoken, expected):
    """Ein zweiter Durchgang (nach dem Glätten) darf nichts mehr ändern."""
    from flow import textrules

    dictionary = [{"write": write, "heard": heard}]
    assert textrules.apply_dictionary(spoken, dictionary) == expected
    assert textrules.apply_dictionary(expected, dictionary) == expected


def test_literal_placeholder_stays(rig):
    """Ein diktiertes [[1]] bleibt stehen, das Snippet landet trotzdem an seiner Stelle."""
    snippets = [{"trigger": "viele grüße", "text": "Gruß\nMax"}]
    assert polished(rig, "siehe [[1]] bitte viele grüße", lambda text: text, snippets=snippets) == (
        "siehe [[1]] bitte Gruß\nMax", "")


# ---- Antwort des Modells ----

@pytest.mark.parametrize("answer", [
    "„{}“", '"{}"', "**{}**", "```\n{}\n```", "Korrigierter Text: {}", "Hier ist der korrigierte Text:\n\n{}",
    "{} (Text korrigiert)", 'Hier ist der korrigierte Text:\n"{}"',
])
def test_wrapping_is_removed(rig, answer):
    """Was das Modell um den Text legt, wird nicht mit eingefügt."""
    assert polished(rig, RAW, answer.format("Heute kommt die Rechnung.")) == ("Heute kommt die Rechnung.", "")


def test_dictated_quotes_stay(rig):
    """Anführungszeichen, die schon im Diktat stehen, sind keine Verpackung."""
    assert polished(rig, '"heute kommt die rechnung"', '"Heute kommt die Rechnung."')[0] == '"Heute kommt die Rechnung."'


LONG = " ".join(f"Im Kapitel {i} geht es um Dinge, die uns im Alltag begegnen." for i in range(1, 31))


@pytest.mark.parametrize("spoken, answer", [
    (LONG, LONG[: len(LONG) * 52 // 100]),
    ("der termin ist am 12. mai um 14 uhr", "Der Termin ist am 13. Mai um 14 Uhr."),
    ("wie spät ist es", "Es ist 15 Uhr."),
    ("der vertrag gilt nicht für bestandskunden", "Der Vertrag gilt für Bestandskunden."),
    ("nein, das geht nicht", "Nein, das geht."),
    ("Ich warte nicht auf dich.", "Ich warte auf dich."),
    ("Wir fangen nicht von vorne an.", "Wir fangen von vorne an."),
    ("Er nimmt die Entschuldigung nicht an.", "Er nimmt die Entschuldigung an."),
    ("Ich habe gestern mit dem Vermieter über die Heizung gesprochen. Wir treffen uns um acht, nein, um neun.",
     "Wir treffen uns um neun."),
    ("Können wir den Termin mit dem Steuerberater verschieben? Nein, das geht nicht. Er hat keine Zeit.",
     "Nein, das geht nicht. Er hat keine Zeit."),
    (LONG.replace(".", "") + " wir treffen uns am montag nein am dienstag", "Wir treffen uns am Dienstag."),
    (LONG + " Der Zug kommt um acht. Ach Mist, nochmal von vorne. Der Zug kommt um neun.", "Der Zug kommt um neun."),
], ids=["abgebrochen", "Zahl geaendert", "Frage beantwortet", "nicht verloren", "nein am Anfang", "warten",
        "von vorne", "Entschuldigung", "Satz davor weg", "Frage davor weg", "ohne Satzzeichen", "Neuanfang am Ende"])
def test_changed_meaning_is_rejected(rig, spoken, answer):
    """Verfälscht die Antwort das Diktat, gilt der Rohtext, mit Hinweis."""
    text, hint = polished(rig, spoken, answer)
    assert text == spoken
    assert "ohne Glättung" in hint


@pytest.mark.parametrize("spoken, answer", [
    ("Bitte warte nicht auf mich, ich komme später.", "Bitte warte auf mich, ich komme später."),
    ("So ein Mist, das geht so nicht.", "So ein Mist, das geht so."),
    ("Ich bitte um Entschuldigung. Ich kann morgen nicht kommen.", "Ich bitte um Entschuldigung. Ich kann morgen kommen."),
    ("Hallo Frau Weber, Entschuldigung, ich kann morgen nicht kommen.", "Hallo Frau Weber, ich kann morgen kommen."),
    ("Mach das bitte nochmal neu, aber nicht heute.", "Mach das bitte nochmal neu, aber heute."),
    ("Ja, so war das nicht gemeint.", "Ja, so war das gemeint."),
    ("Please do not start over with the draft.", "Please start over with the draft."),
    ("Der Zug kommt um acht. Mist, nochmal von vorne. Der Zug kommt nicht um neun.", "Der Zug kommt um neun."),
    ("Das Angebot kostet 500 Euro. Ach übrigens, die Lieferung kommt am Montag.", "Die Lieferung kommt am Montag."),
    ("Der Kunde hat die Rechnung noch nicht bezahlt. Mist, das wird knapp.", "Mist, das wird knapp."),
    ("Ich komme heute etwas später ins Büro. Warte bitte auf mich.", "Warte bitte auf mich."),
    ("Your order was shipped on Monday from our warehouse in Berlin. No further action is required.",
     "No further action is required."),
    ("Die Rechnung ist seit gestern bezahlt. Entschuldigung für die späte Antwort.",
     "Entschuldigung für die späte Antwort."),
    ("Der Kunde kommt am Montag in das Büro. Das war falsch.", "Das war falsch."),
    ("Der Kunde kommt am Montag nicht in das Büro. Das war falsch. ", "Der Kunde kommt Montag."),
    ("Das Angebot kostet 500 Euro. Mach den Entwurf bitte nochmal neu. Danach rufst du Anna an.",
     "Danach rufst du Anna an."),
    ("Das Angebot kostet jetzt 500 Euro. Ach ja. Danach rufst du bitte Anna an.", "Danach rufst du bitte Anna an."),
    ("Der Zug kommt um acht. Nee, nochmal von vorne. Der Zug kommt nicht um neun.", "Der Zug kommt um neun."),
    ("Du hast den Kunden am Telefon angeschrien. Das war falsch. Ruf ihn bitte an.", "Ruf ihn bitte an."),
    ("Der Kunde will zwanzig Prozent Rabatt. Vergiss das. Wir bleiben beim alten Preis.",
     "Wir bleiben beim alten Preis."),
    ("Hast du die Rechnung an Herrn Klein geschickt? Stimmt nicht. Ich habe sie nie bekommen.",
     "Ich habe sie nie bekommen."),
])
def test_everyday_words_are_no_restart(rig, spoken, answer):
    """Neu angefangen hat nur, wer es in einem eigenen Satz sagt. Sonst darf weder ein "nicht" noch ein Satz fehlen."""
    text, hint = polished(rig, spoken, answer)
    assert text == spoken and "ohne Glättung" in hint


@pytest.mark.parametrize("spoken, answer", [
    ("am donnerstag ach nee quatsch am freitag", "Am Freitag."),
    ("ich komme nicht am montag nein am dienstag", "Ich komme am Dienstag."),
    ("das kostet zweitausendfünfhundert euro bis 2027", "Das kostet 2.500 Euro bis 2027."),
    ("am 1. märz um 14 uhr 30", "Am 1. März um 14:30 Uhr."),
    ("wir brauchen 3 dinge brot milch und käse", "Wir brauchen 3 Dinge:\n1. Brot\n2. Milch\n3. Käse"),
    ("u s b", "USB"),
    ("okey", "Okay."),
    ("Der Zug kommt um acht. Ach Mist, nochmal von vorne. Der Zug kommt um neun und ich hole dich ab.",
     "Der Zug kommt um neun und ich hole dich ab."),
    ("Die Rechnung geht an die Firma Berger in Köln. Entschuldigung, nee, das war falsch. Die Rechnung geht an "
     "Frau Berger.", "Die Rechnung geht an Frau Berger."),
    ("Wir liefern am Montag. Und äh, und Entschuldigung, nee, so war das nicht. Wir liefern am Mittwoch.",
     "Wir liefern am Mittwoch."),
    ("Bitte überweise vierhundert Euro, Entschuldigung, fünfhundert Euro an Herrn Klein.",
     "Bitte überweise fünfhundert Euro an Herrn Klein."),
    ("Die Bohrmaschine liegt im Auto. Nee, stimmt nicht, warte, nochmal neu. Die Bohrmaschine liegt im Keller.",
     "Die Bohrmaschine liegt im Keller."),
    ("Das war die alte Fassung. Nee warte, ich fange nochmal an. Die neue Fassung ist kürzer. Gefällt sie dir?",
     "Die neue Fassung ist kürzer. Gefällt sie dir?"),
    ("Wir liefern am Montag um zehn Uhr. Warte, nochmal neu. Wir liefern am Dienstag.", "Wir liefern am Dienstag."),
    ("The meeting is on Friday in the big room. Scratch that. The meeting is on Monday.", "The meeting is on Monday."),
    ("das das ist ist ein ein test test", "Das ist ein Test."),
])
def test_normal_polishing_is_accepted(rig, spoken, answer):
    """Selbstkorrekturen, Ziffern statt Zahlwörter und Listen sind keine Verfälschung."""
    assert polished(rig, spoken, answer) == (answer, "")


# ---- Anbieter ----

def test_patience_when_rate_limited(rig, monkeypatch):
    """Der Anbieter nimmt nur eine Anfrage je halbe Sekunde an: Trotzdem wird jeder Abschnitt glatt."""
    from conftest import Provider

    real, accepted = Provider._answer, []

    def limited(provider, handler):
        busy = accepted and time.monotonic() - accepted[-1] < 0.5
        provider._problem = "429" if busy else None
        if not busy:
            accepted.append(time.monotonic())
        real(provider, handler)

    monkeypatch.setattr(Provider, "_answer", limited)
    text = " ".join([LONG] * 5)
    assert polished(rig, text, lambda section: section) == (text, "")
    assert len(accepted) > 4, "Der Text wurde nicht aufgeteilt"


@pytest.mark.parametrize("status, body, message", [
    (429, {"message": "You exceeded your current quota. Please retry in 30s."}, "Zu viele Anfragen"),
    (429, {"message": "You exceeded your current quota", "code": "insufficient_quota"}, "Kein Guthaben"),
    (402, {"message": "You need a subscription to access this API."}, "Kein Guthaben oder Tarif"),
], ids=["Google zu schnell", "OpenAI ohne Guthaben", "Mistral ohne Tarif"])
def test_reason_is_named(status, body, message):
    """Zu viele Anfragen und fehlendes Guthaben werden nicht verwechselt."""
    import io
    from email.message import Message
    from urllib.error import HTTPError

    from flow import providers

    error = HTTPError("", status, "", Message(), io.BytesIO(json.dumps({"error": body}).encode()))
    assert message in str(providers._http_problem(error, time.monotonic() + 5))
