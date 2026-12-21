"""Aktives Fenster, damit der Stil zur Anwendung passt. Gehört Thread C.

Bis dahin fragt die App Windows gar nicht: Das Fenster ist immer unbekannt.
"""


def active_window():
    """(Programmname, Fenstertitel) des aktiven Fensters, z. B. ("OUTLOOK.EXE", "Angebot"),
    oder ("", ""), wenn es sich nicht ermitteln lässt.

    Die App ruft das im Tk-Hauptthread auf, unmittelbar vor jeder Aufnahme. Es muss deshalb in
    wenigen Millisekunden fertig sein und darf nie eine Exception auslösen.
    """
    return "", ""
