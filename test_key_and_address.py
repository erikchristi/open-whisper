"""Key und Adresse gehören zusammen: Kein Server bekommt den Key eines anderen, egal wann gespeichert wird."""

import threading

import pytest

from test_settings_window import Window

OLD, NEW = "alter-key-1234", "neuer-key-5678"


class Case:
    """Ein Anbieter mit altem Server und Key, dazu ein zweiter Server, auf den das Fenster umstellt."""

    def __init__(self, rig, way):
        self.rig, self.way = rig, way
        self.name = "custom" if way == "Glättung" else "mistral"
        self.old = rig.provider(self.name, OLD)
        self.new = rig.provider("groq", None)  # nur ein zweiter Server, seine Adresse tippt move() ein
        rig.settings(provider_urls={self.name: self.old.url}, provider="custom", models={"custom": "m"},
                     **({"polish": True} if way == "Glättung" else {"asr": "mistral", "polish": False}))
        rig.start()
        self.window = Window(rig)

    def move(self):
        """Neue Adresse und neuer Key, gespeichert wie von Hand."""
        connection = self.window.connection(self.name)
        connection.url.set(self.new.url)
        connection.key.set(NEW)
        self.window.save()
        assert "Gespeichert" in self.window.status

    def check(self):
        assert {r.key for r in self.old.requests} <= {OLD}, "Der alte Server sieht den neuen Key"
        assert {r.key for r in self.new.requests} <= {NEW}, "Der neue Server sieht den alten Key"
        used = self.new.chats if self.way == "Glättung" else self.new.transcriptions
        assert [r.key for r in used] == [NEW], "Das Diktat ging nicht mit Adresse und Key von jetzt hinaus"


ways = pytest.mark.parametrize("way", ["Glättung", "Erkennung"])


@ways
def test_saved_during_recording(rig, way, caplog):
    """F9, sprechen, neue Adresse mit neuem Key speichern, F9."""
    caplog.set_level("DEBUG")
    case = Case(rig, way)
    rig.begin()
    rig.say("hallo welt")
    case.move()
    rig.finish()
    case.check()
    assert rig.pasted == ["Hallo welt." if way == "Glättung" else "server hallo welt"]
    for key in (OLD, NEW):
        assert key not in caplog.text and rig.files_containing(key) == []
        assert key not in repr((rig.app.cfg, rig.app.dictation_cfg)), "Ein Key steht in den Einstellungen"


@ways
def test_saved_during_retry(rig, way):
    """„Erneut versuchen“ hat seine Einstellungen schon gelesen, da kommen neue Adresse und neuer Key."""
    case = Case(rig, way)
    case.old.fail("500")
    rig.asr.fail = RuntimeError("kaputt")
    rig.dictate("hallo welt")
    case.old.requests.clear()
    rig.asr.fail = None

    started, gate, load = threading.Event(), threading.Event(), rig.app.history.load_audio
    rig.app.history.load_audio = lambda *args: (started.set(), gate.wait(20), load(*args))[-1]
    rig.click_tray("erneut")
    rig.wait(started.is_set, "Der Versuch beginnt nicht")
    case.move()
    gate.set()
    rig.wait(lambda: rig.app.state == "idle", "Der Versuch endet nicht")
    case.check()
    assert "hallo welt" in rig.clipboard.text.lower()


@ways
def test_saved_while_key_is_read(rig, way):
    """Umgekehrt: Der alte Key ist gelesen, dann gilt die neue Adresse. Er darf nicht dorthin."""
    case = Case(rig, way)
    started, gate, read = threading.Event(), threading.Event(), rig.keyring.module.get_password

    def slow(service, user):
        key = read(service, user)
        if user == case.name and not started.is_set() and "einstellungen" not in threading.current_thread().name:
            started.set()
            gate.wait(20)
        return key

    rig.keyring.module.get_password = slow
    rig.begin()
    rig.say("hallo welt")
    rig.keys.tap("f9")
    rig.wait(started.is_set, "Der Key wird nicht gelesen")
    case.move()
    gate.set()
    rig.finish()
    case.check()


def test_saved_during_connection_test(rig):
    """„Verbindung testen“ mit gespeichertem Key, dann sofort neue Adresse und neuer Key."""
    case = Case(rig, "Glättung")
    case.window.real.show_page("glaettung")
    started, gate, read = threading.Event(), threading.Event(), rig.keyring.module.get_password

    def slow(service, user):
        if not started.is_set():
            started.set()
            gate.wait(20)
        return read(service, user)

    rig.keyring.module.get_password = slow
    case.window.click("Verbindung testen")
    rig.wait(started.is_set, "Der Key wird nicht gelesen")
    case.move()
    gate.set()
    rig.pass_time(0.5)
    assert NEW not in {r.key for r in case.old.requests}, "Der alte Server sieht den neuen Key"
