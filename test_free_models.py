"""Kostenlose Modelle von OpenRouter: erkennen, nur sie anzeigen, und was gilt, wenn das Tageslimit erreicht ist."""

import json
import time

import pytest

import conftest
from test_openrouter import KEY, PLACES, RAW, SECRET, OpenRouter, failure, press
from test_settings_window import Window

GEMMA, GLM, ROUTER = "google/gemma-4-31b-it:free", "z-ai/glm-5.3:free", "openrouter/free"
PAID = "mistralai/mistral-small-2603"
DAY_OVER = "Tageslimit für kostenlose Modelle erreicht"
STILL_PAID = "Gewählt ist noch ein kostenpflichtiges Modell."


@pytest.fixture
def router(rig, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(conftest, "Provider", OpenRouter)
        server = rig.provider("openrouter", KEY)
    rig.settings(polish=True, provider="openrouter", openrouter_accepted=True)
    return server


@pytest.fixture
def open_page(rig, router):
    """Öffnet den Bereich Glättung, model ist das gespeicherte Modell."""
    def open_page(model="", **settings):
        rig.settings(models={"openrouter": model} if model else {}, **settings)
        rig.start()
        window = Window(rig)
        window.real.show_page("glaettung")
        return window

    return open_page


def switch(window):
    """Wie ein Klick auf den Knopf."""
    window.real.free_button.press()


def note(window):
    """Was unter dem Modell-Feld zu lesen ist."""
    labels = [window.real.paid_note, window.real.model_note]
    return "\n".join(label.cget("text") for label in labels if label.winfo_manager())


def loaded(window):
    window.wait_list("Liste neu laden")
    return window.real.model_box._shown


# ---- Preise ----

@pytest.mark.parametrize("pricing, free", [
    ({"prompt": "0", "completion": "0"}, True), ({"prompt": "0.0", "completion": "0.000"}, True),
    ({"prompt": "0", "completion": "0", "request": "0"}, True),
    ({"prompt": "0", "completion": "0", "request": "0.08"}, False),  # so rechnet Google Lyria ab
    ({"prompt": "0", "completion": "0.0000001"}, False), ({"prompt": "0.0000001", "completion": "0"}, False),
    ({"prompt": "-1", "completion": "-1"}, False),  # openrouter/auto: hängt vom Modell ab
    ({"prompt": "0"}, False), ({"completion": "0"}, False), ({}, False), (None, False), ("0", False), ([], False),
    ({"prompt": "", "completion": "0"}, False), ({"prompt": None, "completion": "0"}, False),
    ({"prompt": "gratis", "completion": "0"}, False), ({"prompt": "nan", "completion": "0"}, False),
    ({"prompt": False, "completion": "0"}, False), ({"prompt": {}, "completion": "0"}, False)])
def test_what_counts_as_free(router, pricing, free):
    """Im Zweifel nicht kostenlos."""
    from flow import config, providers

    router.models = [{"id": "firma/modell:free", "pricing": pricing}, {"id": "firma/ohne"}]
    assert providers.find_models("openrouter", config.load_config(), KEY) == {"firma/modell:free": free, "firma/ohne": False}


def test_free_models_of_the_real_list(router):
    from flow import config, providers

    cfg = config.load_config()
    models = providers.find_models("openrouter", cfg, KEY)
    free = [name for name in models if models[name]]
    assert {GEMMA, GLM, ROUTER} <= set(free) and len(free) == 13
    assert not [name for name in free if "lyria" in name or name.startswith("~")]
    assert list(models) == providers.list_models("openrouter", cfg, KEY)
    assert all(providers.sounds_free(name) == models[name] for name in models), "Ohne Liste zählt der Name"


# ---- Knopf ----

def test_button_only_with_openrouter(open_page):
    window = open_page()
    assert window.real.free_button.winfo_manager()
    for name in ("mistral", "custom"):
        window.choose_provider(name)
        assert not window.real.free_button.winfo_manager()
        assert "ostenlos" not in note(window)
    window.choose_provider("openrouter")
    assert window.real.free_button.winfo_manager()


def test_button_shows_only_free_models(router, open_page):
    """Klappt die Liste auf, lädt sie einmal, und Tippen sucht nur noch darin."""
    window = open_page()
    assert router.requests == []
    switch(window)
    assert window.real.free_button.on
    shown = loaded(window)
    assert len(shown) == 13 and GEMMA in shown and window.real.model_box._current == ""
    window.real.model_box.open(typed="glm")
    assert window.real.model_box._shown == [GLM]
    assert "kostenlos" in window.list_texts

    switch(window)
    assert not window.real.free_button.on
    window.open_models()
    assert len(loaded(window)) > 330
    assert len(router.requests) == 1
    window.real.model_box.open(typed="gemma-4-31b")
    assert set(window.real.model_box._shown) == {GEMMA, "google/gemma-4-31b-it", "google/gemma-4-31b-it:tee"}
    assert window.list_texts.count("kostenlos") == 1, "Der Zusatz gehört nur zum kostenlosen"


def test_loading_shows_no_paid_model(rig, open_page):
    """Solange die Liste noch nicht da ist, steht auch die kostenpflichtige Vorgabe nicht darin."""
    rig.set_key("openrouter", None)
    window = open_page()
    switch(window)
    assert window.real.model_box.is_open and window.real.model_box._shown == []
    assert "Mit einem API-Key" in "\n".join(window.list_texts)


def test_switch_with_open_list_keeps_the_note(rig, open_page):
    """Ist die Liste schon offen, darf der Knopf keinen leeren Kasten hinterlassen."""
    rig.set_key("openrouter", None)
    window = open_page()
    window.real.model_box.open()
    for _ in range(2):
        switch(window)
        assert window.real.model_box.is_open and "Mit einem API-Key" in "\n".join(window.list_texts)


def test_no_free_model_at_all(router, open_page):
    router.models = [{"id": "firma/teuer", "pricing": {"prompt": "1", "completion": "1"}}]
    window = open_page()
    switch(window)
    assert loaded(window) == [] and "Keine kostenlosen Modelle gefunden" in "\n".join(window.list_texts)


def test_no_request_without_consent(rig, router, open_page):
    window = open_page(openrouter_accepted=False)
    window.real.notice.close()
    switch(window)
    assert window.real.notice.is_open and not window.real.free_button.on
    rig.pass_time(0.2)
    assert router.requests == []
    press(window, "Verstanden")
    switch(window)
    assert GEMMA in loaded(window)


# ---- Gewähltes Modell und Hinweise ----

def test_chosen_model_stays_until_another_is_picked(open_page):
    window = open_page(PAID)
    model = window.connection("openrouter").model
    assert "ostenlos" not in note(window)
    switch(window)
    assert STILL_PAID in note(window), "Auch schon, bevor die Liste da ist"
    loaded(window)
    assert model.get() == PAID and STILL_PAID in note(window)
    box = window.real.model_box
    box._choose(box._shown.index(GEMMA))
    assert model.get() == GEMMA and STILL_PAID not in note(window)
    for part in ("Kostenlose Modelle", "Training", "OpenRouter-Konto", "Datenschutz", "50 Anfragen am Tag", "Guthaben"):
        assert part in note(window)
    switch(window)
    assert "Training" in note(window), "Das Modell ist weiter kostenlos"
    model.set(PAID)
    assert "ostenlos" not in note(window)


def test_default_model_costs_too(open_page):
    """Leeres Feld heißt Vorgabe. Halb Getipptes ist noch kein Modell."""
    window = open_page()
    switch(window)
    assert STILL_PAID in note(window)
    loaded(window)
    assert STILL_PAID in note(window)
    window.connection("openrouter").model.set("gem")
    assert STILL_PAID not in note(window) and "Training" in note(window)
    window.connection("openrouter").models = [GEMMA]
    window.connection("openrouter").model.set("")
    assert STILL_PAID in note(window), "Auch wenn die Vorgabe nicht mehr in der Liste steht"


@pytest.mark.parametrize("model, on", [(GEMMA, True), (ROUTER, True), (PAID, False), ("", False)])
def test_button_follows_the_saved_model(rig, router, open_page, model, on):
    """Beim Öffnen, ohne Anfrage. Der Knopf allein ist keine Änderung."""
    window = open_page(model)
    before = (rig.data / "settings.json").read_bytes()
    assert window.real.free_button.on == on and ("Training" in note(window)) == on
    assert router.requests == [] and STILL_PAID not in note(window)
    switch(window)
    assert window.real.free_button.on != on and not window.real.is_dirty()
    window.real.close()
    assert not window.real.visible and (rig.data / "settings.json").read_bytes() == before
    window.open()
    assert window.real.free_button.on == on


# ---- Fehler ----

@pytest.fixture
def ask(router):
    from flow import config, providers

    return lambda model: providers.test_connection("openrouter", model, config.load_config(), KEY)


@pytest.mark.parametrize("place", PLACES)
def test_free_model_not_allowed(router, ask, place):
    router.answer = lambda body: failure(404, place)
    for model in (GEMMA, ROUTER):
        assert ask(model) == (False, "Im OpenRouter-Konto nicht erlaubt oder nicht mehr verfügbar")
    assert ask(PAID) == (False, "Modell unbekannt oder im OpenRouter-Konto ausgeschlossen")


def limit(reset, where):
    """429 mit dem Zeitpunkt, ab dem es weitergeht: als Kopfzeile oder in der Antwort."""
    error = {"code": 429, "message": SECRET}
    if where == "kopf":
        return 429, {"error": error}, {"X-RateLimit-Reset": reset}
    error["metadata"] = {"headers": {"X-RateLimit-Limit": "50", "X-RateLimit-Remaining": "0", "X-RateLimit-Reset": reset}}
    return (429 if where == "antwort" else 200), {"error": error}


def in_ms(seconds):
    return str(round((time.time() + seconds) * 1000))


@pytest.mark.parametrize("where", ["kopf", "antwort", "antwort mit 200"])
def test_day_limit_does_not_wait(rig, router, where):
    router.answer = lambda body: limit(in_ms(5 * 3600), where)
    rig.settings(models={"openrouter": GEMMA})
    rig.start()
    started = time.monotonic()
    assert rig.dictate(RAW) == [RAW]
    assert time.monotonic() - started < 5 and len(router.bodies) == 1
    assert rig.overlay.shows(f"ohne Glättung: {DAY_OVER}")


def crowded(status=429):
    """So antwortete OpenRouter am 22.12.2026 auf eine einzelne Anfrage: Alle Nutzer teilen sich das Kontingent."""
    error = {"message": "Provider returned error", "code": 429, "metadata": {
        "raw": f"{GEMMA} is temporarily rate-limited upstream. {SECRET}", "provider_name": "Google AI Studio",
        "limit_source": "upstream_provider_shared_pool", "retry_after_seconds": 5}}
    return status, {"error": error}, {"Retry-After": "5"}


@pytest.mark.parametrize("status", [429, 200])
def test_crowded_free_model_does_not_wait(rig, router, status):
    router.answer = lambda body: crowded(status)
    rig.settings(models={"openrouter": GEMMA})
    rig.start()
    started = time.monotonic()
    assert rig.dictate(RAW) == [RAW]
    assert time.monotonic() - started < 4 and len(router.bodies) == 1
    assert rig.overlay.shows("ohne Glättung: Kostenloses Modell ist gerade überlastet")


def test_crowded_paid_model_waits_as_before(rig, router):
    router.answer = lambda body: (*crowded()[:2], {}) if len(router.bodies) == 1 else None
    rig.settings(models={"openrouter": PAID})
    rig.start()
    assert rig.dictate(RAW) != [RAW]
    assert len(router.bodies) == 2


@pytest.mark.parametrize("reset", [in_ms(30), in_ms(-3600), "bald", "", "9" * 400, str(round(time.time()) + 5 * 3600)])
def test_short_limit_waits_as_before(rig, router, reset):
    """Limit je Minute, Unsinn oder Sekunden statt Millisekunden: Das gilt nicht erkennbar für den Tag."""
    router.answer = lambda body: limit(reset, "kopf") if len(router.bodies) == 1 else None
    rig.settings(models={"openrouter": GEMMA})
    rig.start()
    assert rig.dictate(RAW) == ["Heute kommt die rechnung."] and len(router.bodies) == 2


def test_day_limit_is_about_free_models_only(rig, router, ask):
    router.answer = lambda body: limit(in_ms(5 * 3600), "kopf")
    assert ask(GEMMA) == (False, DAY_OVER)
    assert ask(PAID) == (False, "Zu viele Anfragen, bitte kurz warten")


def test_file_format_is_untouched(rig, open_page):
    """Kein neuer Schlüssel: Gespeichert wird nur das Modell."""
    window = open_page()
    before = json.loads((rig.data / "settings.json").read_text(encoding="utf-8"))
    switch(window)
    window.real.model_box._choose(loaded(window).index(GLM))
    window.save()
    after = json.loads((rig.data / "settings.json").read_text(encoding="utf-8"))
    assert after == {**before, "models": {"openrouter": GLM}}
