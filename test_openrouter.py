"""OpenRouter als Anbieter für die Glättung: Hinweis vor der ersten Nutzung, Denken, Modell-Liste, Fehler, Key.

Der Schein-Anbieter hier verhält sich in den Punkten wie OpenRouter, in denen es anders ist als die anderen:
Die Modell-Liste gibt es ohne gültigen Key, und Fehler kommen auch mit HTTP 200.
"""

import json
import time
import types

import pytest

import conftest
from conftest import WORDS
from testdata.openrouter import model_list
from test_settings_window import Window

KEY = "sk-or-geheim-4711"
RAW = "heute kommt die rechnung"
MODEL = "mistralai/ministral-3b-2512"
SECRET = "Wortlaut des Anbieters 4711"  # darf nirgends zu sehen sein


class OpenRouter(conftest.Provider):
    """answer(Anfrage) -> (Status, Antwort) ersetzt die übliche Antwort auf Chat-Anfragen, None = wie üblich."""

    def __init__(self):
        self.answer = lambda body: None
        self.models = model_list()
        super().__init__()

    def _answer(self, handler):
        request = conftest.Request(handler)
        self.requests.append(request)
        status, reply = 200, {"data": self.models}
        if request.path == "/v1/chat/completions":
            status, reply = (401, {"error": {"code": 401, "message": SECRET}}) if request.key != KEY else \
                self.answer(request.json()) or (200, completion(self.polish(request.text)))
        data = json.dumps(reply).encode()
        handler.send_response(status)
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    @property
    def bodies(self):
        return [request.json() for request in self.chats]


def completion(text, **choice):
    return {"id": "gen-1", "choices": [{"index": 0, "finish_reason": "stop", **choice,
                                        "message": {"role": "assistant", "content": text}}]}


def failure(code, place):
    """Ein Fehler, wie OpenRouter ihn meldet: als HTTP-Status, oben in der Antwort oder an der Auswahl."""
    error = {"code": code, "message": SECRET, "metadata": {"raw": SECRET}}
    if place == "status":
        return code, {"error": error}
    if place == "oben":
        return 200, {"error": error}
    return 200, completion("Heute kommt die Rechnung", finish_reason="error", error=error)  # abgebrochen


PLACES = ["status", "oben", "auswahl"]


@pytest.fixture
def router(rig, monkeypatch):
    with monkeypatch.context() as patch:  # nie monkeypatch.undo(): Das räumt auch die Attrappen des Prüfstands ab
        patch.setattr(conftest, "Provider", OpenRouter)
        server = rig.provider("openrouter", KEY)
    rig.settings(polish=True, provider="openrouter")
    return server


@pytest.fixture
def ask(rig, router):
    """Verbindungstest wie im Einstellungsfenster, ohne Fenster: (geklappt, Meldung)."""
    from flow import config, providers

    return lambda model="": providers.test_connection("openrouter", model, config.load_config(), KEY)


# ---- Diktat ----

def test_dictation(rig, router):
    """Ganzes Diktat: Das und nur das geht hinaus."""
    rig.set_key("mistral", "sk-mistral")
    rig.start()
    assert rig.dictate(RAW) == ["Heute kommt die rechnung."]
    assert not rig.overlay.shows("ohne Glättung")

    request, = router.requests
    body = request.json()
    assert body.pop("messages")[-1]["content"] == RAW
    assert body.pop("max_tokens") > 0
    assert body == {"model": MODEL, "temperature": 0, "reasoning": {"effort": "none"}}
    assert request.key == KEY and b"sk-mistral" not in request.raw
    assert {name.lower() for name in request.headers} == {
        "accept", "accept-encoding", "authorization", "connection", "content-length", "content-type", "host", "user-agent"}


def test_template():
    from flow import providers

    names = list(providers.PROVIDERS)
    assert names[-2:] == ["openrouter", "custom"]
    template = providers.PROVIDERS["openrouter"]
    assert (template.label, template.url, template.model) == ("OpenRouter", "https://openrouter.ai/api/v1", MODEL)


def test_key_goes_to_openrouter_only(rig, router):
    """OpenRouter und Mistral haben je einen Key: Keiner sieht den des anderen."""
    mistral = rig.provider("mistral", "sk-mistral")
    rig.settings(asr="mistral")
    rig.start()
    assert rig.dictate(RAW) == ["Server heute kommt die rechnung."]
    assert {r.key for r in mistral.requests} == {"sk-mistral"} and {r.key for r in router.requests} == {KEY}
    assert not router.transcriptions, "Die Tonaufnahme geht nie an OpenRouter"
    assert not any(KEY.encode() in r.raw for r in mistral.requests)


def test_long_text_in_sections(rig, router):
    """Jeder Abschnitt kommt durch, auch wenn das Modell denken muss."""
    router.answer = lambda body: (400, {"error": {"code": 400, "message": SECRET}}) if "reasoning" in body else None
    router.polish = lambda text: text
    rig.asr.spelling = {word: f"Hier steht {word} und danach folgt noch ein ganz normaler Satz." for word in WORDS}
    rig.start()
    text, = rig.dictate(" ".join(WORDS))
    assert text.split() == " ".join(rig.asr.spelling.values()).split()
    assert len(router.bodies) >= 4
    assert not rig.overlay.shows("ohne Glättung")


# ---- Denken ----

@pytest.mark.parametrize("place", PLACES)
@pytest.mark.parametrize("code", [400, 422])
def test_model_that_must_think(rig, router, code, place):
    """Lehnt ein Modell "nicht nachdenken" ab, klappt es ohne diese Angabe."""
    router.answer = lambda body: failure(code, place) if "reasoning" in body else None
    rig.start()
    assert rig.dictate(RAW) == ["Heute kommt die rechnung."]
    first, second = router.bodies
    assert first["reasoning"] == {"effort": "none"} and "reasoning" not in second
    assert second["model"] == MODEL and second["messages"] == first["messages"]


@pytest.mark.parametrize("place", PLACES)
def test_rejected_twice_ends(router, ask, place):
    router.answer = lambda body: failure(400, place)
    assert ask() == (False, "Anfrage abgelehnt, passt das Modell?")
    assert len(router.bodies) == 2


# ---- Fehler ----

@pytest.mark.parametrize("place", PLACES)
@pytest.mark.parametrize("code, message", [
    (401, "API-Key abgelehnt"), (402, "Kein Guthaben oder Tarif beim Anbieter"), (403, "Zugriff verweigert"),
    (429, "Zu viele Anfragen, bitte kurz warten"), (502, "Das Modell ist gerade gestört"),
    (500, "Störung beim Anbieter (500)"),
    # Beides kann auch an den Datenschutz-Einstellungen im Konto des Nutzers liegen
    (404, "Modell unbekannt oder im OpenRouter-Konto ausgeschlossen"),
    (503, "Kein Betreiber frei oder im OpenRouter-Konto ausgeschlossen")])
def test_errors(router, ask, code, message, place):
    router.answer = lambda body: failure(code, place)
    worked, text = ask()
    assert not worked and text.startswith(message) and "4711" not in text
    assert len(router.bodies) == 1


@pytest.mark.parametrize("error, message", [
    ({"code": "402", "message": SECRET}, "Kein Guthaben oder Tarif beim Anbieter"),
    ({"code": "seltsam", "message": SECRET}, "Störung beim Anbieter"),
    ({"message": SECRET}, "Störung beim Anbieter"),
    (SECRET, "Störung beim Anbieter"),
    ({"code": 200, "message": SECRET}, "Störung beim Anbieter"),
    ({"code": None}, "Störung beim Anbieter")])
def test_odd_errors(router, ask, error, message):
    router.answer = lambda body: (200, {"error": error})
    assert ask() == (False, message)


def test_empty_error_field_is_no_error(router, ask):
    router.answer = lambda body: (200, {**completion("ok", error=None), "error": None})
    assert ask()[0]


@pytest.mark.parametrize("place", PLACES)
def test_too_many_requests_waits(rig, router, place):
    router.answer = lambda body: failure(429, place) if len(router.bodies) == 1 else None
    rig.start()
    assert rig.dictate(RAW) == ["Heute kommt die rechnung."]
    assert len(router.bodies) == 2


# ---- Modell-Liste ----

def test_model_list(router):
    """Nur Textausgabe, keine Stapel-Varianten und keine Aliase."""
    from flow import config, providers

    started = time.monotonic()
    found = providers.list_models("openrouter", config.load_config(), KEY)
    assert time.monotonic() - started < 2
    assert len(router.models) == 488 and 330 < len(found) < 360
    assert found == sorted(found) and MODEL in found
    assert not [name for name in found if name.endswith(":batch") or name.startswith("~")]
    assert len([name for name in found if name.endswith(":free")]) > 5
    assert len([name for name in found if name.endswith(":tee")]) > 5
    assert not {m["id"] for m in router.models if m["architecture"]["output_modalities"] != ["text"]} & set(found)


@pytest.mark.parametrize("entry", [{}, {"architecture": None}, {"architecture": {}},
                                   {"architecture": {"output_modalities": None}}])
def test_model_list_without_details(router, entry):
    """Fehlt die Auskunft, bleibt das Modell in der Liste. Es verschwindet lieber keins ohne Grund."""
    from flow import config, providers

    router.models = [{"id": "firma/modell", **entry}]
    assert providers.list_models("openrouter", config.load_config(), KEY) == ["firma/modell"]


def test_other_lists_stay_as_they_are(rig, router):
    from flow import config, providers

    entries = [{"id": "~alias"}, {"id": "modell:batch"},
               {"id": "malt-auch", "architecture": {"output_modalities": ["text", "bild"]}}]
    router.models = entries
    rig.settings(provider_urls={name: router.url for name in providers.PROVIDERS})
    for name in providers.PROVIDERS:
        if name != "openrouter":
            assert providers.list_models(name, config.load_config(), KEY) == ["malt-auch", "modell:batch", "~alias"]


# ---- Hinweis im Einstellungsfenster ----

def press(window, text):
    """Drückt einen Knopf im Hinweis."""
    assert window.real.notice.is_open, "Der Hinweis ist nicht offen"
    next(b for b in window.real.notice.buttons if b.cget("text") == text).invoke()


def stored(rig):
    return json.loads((rig.data / "settings.json").read_text(encoding="utf-8"))


@pytest.fixture
def polish_page(rig, router):
    """Fenster mit dem Bereich Glättung. Gespeichert ist Mistral, für OpenRouter liegt schon ein Key bereit."""
    rig.settings(provider="mistral")
    rig.start()
    window = Window(rig)
    window.real.show_page("glaettung")
    assert not window.real.notice.is_open
    return window


def test_notice_says_what_happens(polish_page):
    polish_page.choose_provider("openrouter")
    text = polish_page.all_texts()
    for part in ("an OpenRouter und von dort an den Betreiber", "gespeichert", "Training", "Tonaufnahme",
                 "Datenschutz-Einstellungen deines OpenRouter-Kontos"):
        assert part in text


def test_nothing_goes_out_before_consent(rig, router, polish_page):
    """Hinweis offen: keine Anfrage. Gespeichert wird höchstens anderes, nie der Anbieter."""
    window, before = polish_page, stored(rig)
    window.choose_provider("openrouter")
    assert window.real.notice.is_open and window.real._provider == "mistral"
    assert window.real.save_button.cget("state") == "disabled"
    window.real._minutes.set("7")
    window.real.save()
    rig.wait(lambda: not window.real.saving, "Speichern endet nicht")
    assert stored(rig) == {**before, "max_seconds": 420}
    assert window.real.notice.is_open and window.real.save_button.cget("state") == "disabled"
    rig.wait(lambda: True, "")
    assert router.requests == []


@pytest.mark.parametrize("how", ["Knopf", "Esc"])
def test_cancel_restores_everything(rig, router, polish_page, how):
    window, before = polish_page, stored(rig)
    window.choose_provider("groq")
    window.connection("groq").key.set("gsk-neu")
    window.connection("groq").model.set("mein-modell")
    window.connection("openrouter").key.set("sk-or-neu")
    window.choose_provider("openrouter")
    press(window, "Abbrechen") if how == "Knopf" else window.real._escape(None)
    assert not window.real.notice.is_open and window.real.visible
    assert window.real._provider == "groq" and window.real.save_button.cget("state") == "normal"
    assert window.connection("groq").key.get() == "gsk-neu" and window.connection("groq").model.get() == "mein-modell"
    assert window.connection("openrouter").key.get() == "sk-or-neu"
    assert stored(rig) == before and router.requests == []
    window.choose_provider("openrouter")
    assert window.real.notice.is_open, "Abbrechen ist keine Zustimmung"


def test_consent_is_remembered_with_saving(rig, router, polish_page):
    window = polish_page
    window.choose_provider("openrouter")
    window.real._key_pressed(key("Return"))
    assert not window.real.notice.is_open and window.real._provider == "openrouter"
    assert "openrouter_accepted" not in stored(rig), "Gespeichert wird erst auf Klick"
    window.choose_provider("mistral")
    window.choose_provider("openrouter")
    assert not window.real.notice.is_open, "Im selben Fenster nicht noch einmal fragen"
    window.save()
    assert stored(rig)["provider"] == "openrouter" and stored(rig)["openrouter_accepted"] is True
    window.real.close()
    window.open()
    assert window.real._provider == "openrouter" and not window.real.notice.is_open


def test_consent_without_saving_is_forgotten(rig, polish_page):
    window = polish_page
    window.choose_provider("openrouter")
    press(window, "Verstanden")
    window.choose_provider("mistral")
    assert not window.real.is_dirty(), "Wieder wie vorher, also nichts zu speichern"
    window.real.close()
    window.open()
    window.choose_provider("openrouter")
    assert window.real.notice.is_open


def test_window_closes_normally(rig, router, polish_page):
    """X bei offenem Hinweis: ohne Änderung einfach zu, sonst mit der üblichen Rückfrage."""
    window = polish_page
    window.choose_provider("openrouter")
    window.real.close()
    assert not window.real.visible
    window.open()
    assert not window.real.notice.is_open and window.real._provider == "mistral"

    window.real._minutes.set("7")
    window.choose_provider("openrouter")
    window.real.close()
    assert window.real.visible and "noch nicht gespeichert" in window.status
    window.real._escape(None)  # gilt zuerst der Rückfrage
    assert window.real.notice.is_open and not window.real._question
    window.real.close()
    window.click("Verwerfen")
    assert not window.real.visible and "max_seconds" not in stored(rig)


@pytest.mark.parametrize("answer", ["Verstanden", "Abbrechen"])
def test_entered_by_hand(rig, router, answer):
    """OpenRouter steht ohne Zustimmung in der Datei: Diktate laufen, der Hinweis kommt bei "Glättung"."""
    before = stored(rig)
    rig.start()
    window = Window(rig)
    assert not window.real.notice.is_open
    window.real.show_page("glaettung")
    assert window.real.notice.is_open
    assert rig.dictate(RAW) == ["Heute kommt die rechnung."] and window.real.notice.is_open
    asked = len(router.requests)
    window.real.close()
    assert not window.real.visible, "Nichts geändert, also keine Rückfrage"
    window.open()
    assert window.real.notice.is_open, "Der Bereich ist beim Öffnen schon gewählt"

    press(window, answer)
    assert stored(rig) == before and len(router.requests) == asked
    assert window.real._provider == ("openrouter" if answer == "Verstanden" else "mistral")
    window.save()
    changed = {"openrouter_accepted": True} if answer == "Verstanden" else {"provider": "mistral"}
    assert stored(rig) == {**before, **changed}


def test_dictation_goes_on_behind_the_notice(rig, polish_page):
    """Hotkeys, Aufnahme und Einfügen laufen. Esc gehört zuerst der Aufnahme."""
    rig.settings(polish=False)
    window = polish_page
    window.choose_provider("openrouter")
    assert rig.dictate(RAW) == [RAW] and window.real.notice.is_open
    rig.keys.down("f8")
    rig.wait(lambda: rig.app.state == "recording", "Aufnahme startet nicht")
    assert not rig.keys.tap("esc")
    window.real._escape(None)  # und selbst wenn Esc ankäme
    assert window.real.notice.is_open
    rig.keys.up("f8")
    rig.wait(lambda: rig.app.state == "idle", "Esc bricht die Aufnahme nicht ab")
    window.real._escape(None)
    assert not window.real.notice.is_open


def key(keysym):
    return types.SimpleNamespace(keysym=keysym, state=0)


def test_keys_stay_in_the_notice(polish_page, monkeypatch):
    """Tab führt nicht zu den Feldern dahinter. Das Enter, mit dem man in der Liste gewählt hat, zählt nicht."""
    from flow import settings_window

    window = polish_page
    monkeypatch.setattr(settings_window, "_enter_is_down", lambda: True)
    window.choose_provider("openrouter")
    for keysym in ("Tab", "a", "space", "Return", "Return"):  # noch gehalten: wiederholt sich
        assert window.real._key_pressed(key(keysym)) == "break"
    assert window.real.notice.is_open
    window.real._key_released(key("Return"))
    window.real._key_pressed(key("Return"))
    assert not window.real.notice.is_open and window.real._provider == "openrouter"
    assert window.real._key_pressed(key("Tab")) is None


def test_note_stays_below_the_provider(polish_page):
    window = polish_page
    assert not window.real.provider_note.winfo_manager()
    window.choose_provider("openrouter")
    press(window, "Verstanden")
    assert window.real.provider_note.winfo_manager() and "Betreiber" in window.real.provider_note.cget("text")
    window.choose_provider("mistral")
    assert not window.real.provider_note.winfo_manager()


# ---- Modell-Liste und Key im Fenster ----

def test_window_does_not_vouch_for_the_key(rig, router):
    """Die Liste kommt auch mit falschem Key. Das Fenster sagt es, und der Verbindungstest prüft ihn wirklich."""
    rig.set_key("openrouter", None)
    rig.settings(provider="mistral")
    rig.start()
    window = Window(rig)
    window.real.show_page("glaettung")
    labels = list(window.real._labels.values())
    assert labels[-2:] == ["OpenRouter", "Eigener Server"]
    window.choose_provider("openrouter")
    press(window, "Verstanden")
    window.connection("openrouter").key.set("sk-or-falsch")
    window.open_models()
    window.wait_list("Liste neu laden")
    shown = "\n".join(window.list_texts)
    assert "Verbindung testen" in shown and "Key" in shown, "Es wirkt, als sei der Key bestätigt"
    window.real.model_box.close()

    window.click("Verbindung testen")
    window.wait_note("API-Key abgelehnt")
    window.connection("openrouter").key.set(KEY)
    window.click("Verbindung testen")
    window.wait_note("Verbindung steht")
    window.save()
    assert rig.keyring.keys["open-whisper", "openrouter"] == KEY
    assert rig.dictate(RAW) == ["Heute kommt die rechnung."] and router.bodies

    # Bei Anbietern, die den Key schon für die Liste prüfen, wäre der Hinweis falsch
    groq = rig.provider("groq", "gsk")
    window.real.close()
    window.open()
    window.choose_provider("groq")
    window.open_models()
    window.wait_list("testmodell")
    assert groq.requests and "Verbindung testen" not in "\n".join(window.list_texts)


def test_long_list_filters_by_parts(rig, router):
    rig.settings(openrouter_accepted=True)
    rig.start()
    window = Window(rig)
    window.real.show_page("glaettung")
    window.open_models()
    window.wait_list("Liste neu laden")
    box = window.real.model_box
    assert box._shown[0] == MODEL and len(box._shown) > 330
    slowest = 0
    for typed in ("m", "mistral", "mistral 3", "mistral 3b", "3b mistral"):
        started = time.monotonic()
        box.open(typed=typed)
        slowest = max(slowest, time.monotonic() - started)
    assert MODEL in box._shown and all("mistral" in name and "3b" in name for name in box._shown)
    assert slowest < 0.2, f"Eine Eingabe braucht {slowest:.2f} s"


# ---- Die anderen Anbieter ----

BODIES = {  # aufgezeichnet vor OpenRouter: erste Anfrage und Wiederholung nach 400
    "mistral": [b'{"model": "ministral-3b-2512", "messages": [{"role": "user", "content": "Gr\\u00fc\\u00dfe"}], '
                b'"max_tokens": 1000, "temperature": 0}',
                b'{"model": "ministral-3b-2512", "messages": [{"role": "user", "content": "Gr\\u00fc\\u00dfe"}]}'],
    "openai": [b'{"model": "gpt-6-luna", "messages": [{"role": "user", "content": "Gr\\u00fc\\u00dfe"}], '
               b'"max_completion_tokens": 1000, "reasoning_effort": "none"}',
               b'{"model": "gpt-6-luna", "messages": [{"role": "user", "content": "Gr\\u00fc\\u00dfe"}]}'],
    "groq": [b'{"model": "openai/gpt-oss-20b", "messages": [{"role": "user", "content": "Gr\\u00fc\\u00dfe"}], '
             b'"max_completion_tokens": 1000, "temperature": 0, "reasoning_effort": "low", "include_reasoning": false}',
             b'{"model": "openai/gpt-oss-20b", "messages": [{"role": "user", "content": "Gr\\u00fc\\u00dfe"}]}'],
    "google": [b'{"model": "gemini-3.5-flash-lite", "messages": [{"role": "user", "content": "Gr\\u00fc\\u00dfe"}], '
               b'"max_tokens": 1000, "temperature": 0, "reasoning_effort": "minimal"}',
               b'{"model": "gemini-3.5-flash-lite", "messages": [{"role": "user", "content": "Gr\\u00fc\\u00dfe"}]}'],
    "deepseek": [b'{"model": "deepseek-flash", "messages": [{"role": "user", "content": "Gr\\u00fc\\u00dfe"}], '
                 b'"max_tokens": 1000, "temperature": 0, "thinking": {"type": "disabled"}}',
                 b'{"model": "deepseek-flash", "messages": [{"role": "user", "content": "Gr\\u00fc\\u00dfe"}]}'],
    "custom": [b'{"model": "", "messages": [{"role": "user", "content": "Gr\\u00fc\\u00dfe"}], '
               b'"max_tokens": 1000, "temperature": 0}',
               b'{"model": "", "messages": [{"role": "user", "content": "Gr\\u00fc\\u00dfe"}]}'],
}


@pytest.mark.parametrize("name", BODIES)
def test_other_providers_send_the_same_as_before(rig, name):
    from flow import config, providers

    server = rig.provider(name, KEY)
    server.fail("400")
    with pytest.raises(providers.ProviderError, match="passt das Modell"):
        providers.chat(name, "", [{"role": "user", "content": "Grüße"}], 1000, config.load_config(), KEY,
                       time.monotonic() + 10)
    assert [request.body for request in server.chats] == BODIES[name]


@pytest.mark.parametrize("code, message", [
    ("404", "Adresse oder Modell nicht gefunden"), ("502", "Störung beim Anbieter (502)"),
    ("503", "Störung beim Anbieter (503)")])
def test_other_providers_keep_their_messages(rig, code, message):
    from flow import config, providers

    rig.provider("groq", KEY).fail(code)
    assert providers.test_connection("groq", "", config.load_config(), KEY) == (False, message)
