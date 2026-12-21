"""Wörterbuch und Snippets: feste Regeln, die ganz auf diesem Rechner laufen.

Beide suchen ganze Wörter, egal ob groß oder klein, mit Bindestrich oder Komma dazwischen.
Ein Snippet wird erst durch ein einzelnes Platzhalter-Zeichen ersetzt und ganz am Ende
eingesetzt. Dazwischen kann weder das Wörterbuch noch das Glättungsmodell seinen Text ändern.
"""

import re

MARK = 0xE000  # Beginn der Unicode-Zeichen zur freien Verwendung: kommt in Diktaten nicht vor
MARKS = "\ue000-\uf8ff"
GAP = rf"[^\w{MARKS}]{{1,3}}"  # zwischen zwei Wörtern: Leerzeichen, Bindestrich, Komma ...
EDGES = ".,;:!?\"'()„“”"


def _words(phrase):
    """Die Wörter einer Wortgruppe, klein und ohne Satzzeichen am Rand; "c++" und "z.b" bleiben ganz."""
    return tuple(word for word in (part.strip(EDGES) for part in phrase.casefold().split()) if word)


def _replace(text, targets, replacement):
    """Ersetzt ganze Wortgruppen durch replacement(Fund, Ziel). targets: {_words(Wortgruppe): Ziel}.

    Alles in einem Durchgang, längste Wortgruppe zuerst: Eingesetztes wird nicht nochmal ersetzt.
    """
    phrases = sorted(targets.keys() - {()}, key=lambda words: -len("".join(words)))
    if not phrases:
        return text
    options = "|".join(f"({GAP.join(map(re.escape, words))})" for words in phrases)
    return re.sub(rf"(?<!\w)(?:{options})(?!\w)",
                  lambda match: replacement(match[0], targets[phrases[match.lastindex - 1]]), text, flags=re.IGNORECASE)


# ---- Wörterbuch ----

def _entries(dictionary):
    """Die brauchbaren Einträge als (Schreibweise, [Gehörtes]); settings.json ist von Hand änderbar."""
    for entry in dictionary:
        if isinstance(entry, dict) and isinstance(entry.get("write"), str) and entry["write"].strip():
            heard = entry.get("heard") or []
            heard = [heard] if isinstance(heard, str) else heard
            yield entry["write"].strip(), [h for h in heard if isinstance(h, str)] if isinstance(heard, list) else []


def terms(dictionary):
    """Die gewünschten Schreibweisen, für die Anweisungen an das Modell."""
    return list(dict.fromkeys(" ".join(write.split()) for write, _heard in _entries(dictionary)))


def apply_dictionary(text, dictionary):
    """Ersetzt Gehörtes durch die gewünschte Schreibweise.

    Zweimal angewendet ändert sich nichts mehr: Was schon richtig dasteht, wird erkannt und
    bleibt, auch wenn es selbst Gehörtes enthält ("Logik Fusion GmbH" bei "logik fusion").
    """
    entries = list(_entries(dictionary))
    targets = {_words(heard): write for write, all_heard in entries for heard in all_heard}
    for write, _heard in entries:
        if targets.get(_words(write)) != write:
            targets[_words(write)] = None  # so lassen, wie es dasteht
    return _replace(text, targets, lambda found, write: write or found)


# ---- Snippets ----

def hide_snippets(text, snippets, hidden):
    """Ersetzt jeden Auslöser durch ein Platzhalter-Zeichen und hängt den Snippet-Text an hidden an."""
    texts = {_words(s["trigger"]): s["text"] for s in snippets
             if isinstance(s, dict) and isinstance(s.get("trigger"), str) and isinstance(s.get("text"), str) and s["text"]}

    def hide(_found, snippet):
        hidden.append(snippet)
        return chr(MARK + len(hidden) - 1)

    return _replace(text, texts, hide)


def insert_snippets(text, hidden):
    """Setzt die Snippet-Texte zeichengenau an ihre Platzhalter.

    Ein Punkt direkt dahinter stammt aus dem Diktat ("Meine Signatur."). Er entfällt am
    Zeilenende und hinter Texten, die mehrzeilig sind oder selbst mit einem Satzzeichen enden.
    """
    def insert(match):
        snippet = hidden[ord(match[1]) - MARK]
        unwanted = match[3] is not None or "\n" in snippet or snippet.rstrip()[-1:] in tuple(".!?")
        return snippet + ("" if unwanted else match[2])

    return re.sub(rf"([{MARKS}])(\.?)(?=([ \t]*(?:\n|$))?)", insert, text)


def encode_marks(text):
    """Platzhalter so geschrieben, dass ein Sprachmodell sie abschreiben kann: [[1]], [[2]], ..."""
    return re.sub(f"[{MARKS}]", lambda match: f"[[{ord(match[0]) - MARK + 1}]]", text)


def decode_marks(text, sent):
    """Gegenstück zu encode_marks(). None, wenn die Platzhalter nicht genau die aus sent sind."""
    wanted = re.findall(f"[{MARKS}]", sent)
    if re.findall(r"\[\[\d+\]\]", encode_marks(sent)) != re.findall(r"\[\[\d+\]\]", text):
        return None
    marks = iter(wanted)
    return re.sub(r"\[\[\d+\]\]", lambda _match: next(marks, ""), text)
