"""Schritt 2 der Verarbeitung: aus Rohtext wird der fertige Text. Gehört Thread C.

Der ganze Textschritt liegt in finish_text(): Wörterbuch, Snippets und Glättung greifen
ineinander (ein Snippet muss vor dem Glätten geschützt und danach wieder eingesetzt werden).
Bis dahin gibt es keine Nachbearbeitung: Der Rohtext bleibt, wie er ist.
"""


def finish_text(raw, cfg, window):
    """Bearbeitet den Rohtext mit den Einstellungen dieses Diktats.

    window: (Programmname, Fenstertitel) beim Start der Aufnahme, ("", "") wenn unbekannt. Der
    Titel verlässt den Rechner nie.

    Ergebnis: (Text, Hinweis). Der Hinweis erscheint in der Pille hinter "Eingefügt", z. B.
    "ohne Glättung", wenn die Glättung gewollt war und ausgefallen ist; sonst ist er leer.
    Ausfälle fängt diese Funktion selbst ab. Bei einer Exception gilt der Rohtext.

    Läuft in einem Hintergrund-Thread und darf dauern.
    """
    return raw, ""
