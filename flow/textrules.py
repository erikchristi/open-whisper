"""Wörterbuch und Snippets: feste Regeln, die ganz auf diesem Rechner laufen.

Beide suchen ganze Wörter, egal ob groß oder klein, mit Bindestrich oder Komma dazwischen.
Ein Snippet wird erst durch ein einzelnes Platzhalter-Zeichen ersetzt und ganz am Ende
eingesetzt. Dazwischen kann weder das Wörterbuch noch das Glättungsmodell seinen Text ändern.
"""

import re

MARK = 0xE000  # Beginn der Unicode-Zeichen zur freien Verwendung: kommt in Diktaten nicht vor
MARKS = "\ue000-\uf8ff"
GAP = rf"[^\w{MARKS}.!?…\n]{{1,3}}"  # zwischen zwei Wörtern: Leerzeichen, Bindestrich, Komma, aber kein Satzende
EDGES = ",;:!?\"'()„“”"
ENFORCED = 4  # ab so vielen Zeichen gilt eine Schreibweise auch ohne "heard"; "it" bleibt neben "IT" möglich


def _words(phrase):
    """Die Wörter einer Wortgruppe, klein und ohne Satzzeichen am Rand; "c++", "z.b" und "dr." bleiben ganz."""
    return tuple(word for word in (part.strip(EDGES) for part in phrase.lower().strip(EDGES + ". ").split()) if word)


def _pattern(words):
    """Regex für eine Wortgruppe. Der Punkt einer Abkürzung ("dr. müller") darf fehlen."""
    return GAP.join(re.escape(word.rstrip(".")) + r"\.?" * word.endswith(".") for word in words)


def _replace(text, targets, replacement):
    """Ersetzt ganze Wortgruppen durch replacement(Treffer, Ziel). targets: {_words(Wortgruppe): Ziel}.

    Alles in einem Durchgang, längste Wortgruppe zuerst: Eingesetztes wird nicht nochmal ersetzt.
    """
    phrases = sorted(targets.keys() - {()}, key=lambda words: -len("".join(words)))
    if not phrases:
        return text
    options = "|".join(f"({_pattern(words)})" for words in phrases)
    return re.sub(rf"(?<!\w)(?:{options})(?!\w)",
                  lambda match: replacement(match, targets[phrases[match.lastindex - 1]]), text, flags=re.IGNORECASE)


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

    Auch die Schreibweise selbst wird gesucht: "logikfusion" wird "Logikfusion", und "Logik Fusion
    GmbH" bleibt ganz, obwohl "logik fusion" darin vorkommt. Kurzes wie "IT" bleibt dabei, wie es
    dasteht, sonst würde jedes "it" groß. Zweimal angewendet ändert sich nichts mehr.
    """
    entries = list(_entries(dictionary))
    targets = {_words(heard): write for write, all_heard in entries for heard in all_heard}
    for write, _heard in entries:
        if targets.get(_words(write)) != write:
            targets[_words(write)] = write if len(write) >= ENFORCED else None  # None: nicht anfassen

    def correct(match, write):
        if write is None:
            return match[0]
        doubled = write.endswith(".") and text.startswith(".", match.end())  # "z. B." vor einem Punkt
        return write[:-1] if doubled else write

    return _replace(text, targets, correct)


# ---- Snippets ----

def hide_snippets(text, snippets, hidden):
    """Ersetzt jeden Auslöser durch ein Platzhalter-Zeichen und hängt den Snippet-Text an hidden an."""
    texts = {_words(s["trigger"]): s["text"] for s in snippets
             if isinstance(s, dict) and isinstance(s.get("trigger"), str) and isinstance(s.get("text"), str) and s["text"]}

    def hide(_match, snippet):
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


TOKEN = re.compile(r"\[\[(\d{1,9})\]\]")


def _tokens(text):
    """{Platzhalter-Zeichen: "[[1]]", "[[2]]", ...}, so wie ein Sprachmodell sie abschreiben kann.

    Steht so etwas schon wörtlich im Text, beginnt die Zählung erst dahinter.
    """
    first = max(map(int, TOKEN.findall(text)), default=0) + 1
    return {mark: f"[[{number}]]" for number, mark in enumerate(re.findall(f"[{MARKS}]", text), first)}


def encode_marks(text):
    """Text für das Modell, mit lesbaren Platzhaltern."""
    return text.translate(str.maketrans(_tokens(text)))


def decode_marks(reply, text):
    """Gegenstück zu encode_marks(text). None, wenn reply nicht genau dieselben Platzhalter enthält."""
    if TOKEN.findall(reply) != TOKEN.findall(encode_marks(text)):
        return None
    for mark, token in _tokens(text).items():
        reply = reply.replace(token, mark)
    return reply
