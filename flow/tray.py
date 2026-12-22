"""System-Tray-Icon (Mikrofon-Symbol) mit Statusanzeige, Einstellungen, erneutem Versuch und Beenden."""

import logging

import pystray
from PIL import Image, ImageDraw

log = logging.getLogger(__name__)

STATE_COLORS = {
    "loading": "#fb8c00",
    "idle": "#43a047",
    "recording": "#e53935",
    "error": "#757575",
}


def _make_image(color):
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # stilisiertes Mikrofon: Kapsel, Bügel, Fuß
    d.rounded_rectangle([24, 6, 40, 36], radius=8, fill=color)
    d.arc([16, 18, 48, 48], start=0, end=180, fill=color, width=5)
    d.line([32, 48, 32, 56], fill=color, width=5)
    d.line([22, 58, 42, 58], fill=color, width=5)
    return img


class Tray:
    def __init__(self, on_quit, get_status, on_settings, on_retry, can_retry):
        self._get_status = get_status
        self.icon = pystray.Icon(
            "lokal_diktat",
            icon=_make_image(STATE_COLORS["loading"]),
            title="Lokales Diktat",
            menu=pystray.Menu(
                pystray.MenuItem(lambda item: self._get_status(), None, enabled=False),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Einstellungen", lambda icon, item: on_settings()),
                pystray.MenuItem("Letztes Diktat erneut versuchen", lambda icon, item: on_retry(),
                                 enabled=lambda item: can_retry()),
                pystray.MenuItem("Beenden", lambda icon, item: on_quit()),
            ),
        )

    def start(self):
        self.icon.run_detached()

    def set_state(self, state):
        try:  # pystray schreibt das Bild in eine Temp-Datei, das scheitert bei voller Platte
            self.icon.icon = _make_image(STATE_COLORS.get(state, STATE_COLORS["idle"]))
            self.icon.title = f"Lokales Diktat – {self._get_status()}"
        except Exception:
            log.exception("Tray-Icon konnte nicht aktualisiert werden")
        self.refresh()

    def refresh(self):
        """Menü neu aufbauen: Windows fragt Texte und Ausgrautes nicht von selbst neu ab."""
        try:
            self.icon.update_menu()
        except Exception:
            log.exception("Tray-Menü konnte nicht aktualisiert werden")

    def stop(self):
        self.icon.stop()
