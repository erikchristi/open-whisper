# Lokales Diktat

Eine lokale Alternative zu [Wispr Flow](https://wisprflow.ai) für Windows. Du drückst einen
Hotkey, sprichst, und der Text erscheint an der Cursorposition, egal in welcher Anwendung
(Editor, Browser, Mail, Chat und so weiter). Die Spracherkennung läuft normalerweise **auf deinem Rechner** mit
NVIDIAs [Parakeet TDT 0.6B v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3) über
[onnx-asr](https://github.com/istupakov/onnx-asr). Das Modell versteht 25 europäische Sprachen
(darunter Deutsch und Englisch) und erkennt die Sprache automatisch.

Auf Wunsch glättet ein Cloud-Anbieter deiner Wahl den erkannten Text (Satzzeichen, „äh“, Versprecher), und auf
Wunsch übernimmt Mistral auch die Erkennung. Beides braucht einen eigenen API-Key. Ohne Key bleibt alles lokal.

## Was auf deinem Rechner bleibt und was nicht

| | Bleibt hier | Geht hinaus |
|---|---|---|
| Erkennung „Auf diesem Rechner“ (Voreinstellung) | Tonaufnahme und Text | nichts |
| Erkennung „Mistral“ | | die Tonaufnahme und die Schreibweisen aus deinem Wörterbuch, an Mistral. Fällt Mistral aus oder fehlt der Key, wird dieselbe Aufnahme lokal erkannt |
| Glättung (eingeschaltet, arbeitet aber erst mit Key oder eigenem Server) | Tonaufnahme, Snippet-Texte, Fenstertitel | der erkannte Text, die Schreibweisen aus deinem Wörterbuch und die Art der Anwendung (Mail, Chat, Code, Sonstiges), an den gewählten Anbieter |
| Verlauf und gesicherte Aufnahmen | in `%APPDATA%\open-whisper` | nichts |
| API-Keys | in der Windows-Anmeldeinformationsverwaltung | nur an den Anbieter, zu dem sie gehören |

Wählst du bei der Glättung „Eigener Server“ und lässt die Adresse auf Ollama stehen, bleibt auch der Text auf deinem
Rechner. Beim ersten Start lädt die App außerdem das Sprachmodell von Hugging Face.

**Kosten:** Die lokale Erkennung kostet nichts. Mistral nennt für die Erkennung auf seiner Preisseite 0,0035 $ je
Minute Ton. Was die Glättung kostet, hängt von Anbieter und Modell ab und steht auf dessen Preisseite.

## Systemanforderungen

| Bereich | Anforderung |
|---|---|
| Betriebssystem | Windows 10 oder Windows 11 (64 Bit) |
| Python | Version 3.10 oder neuer ([python.org](https://www.python.org/downloads/)) |
| Arbeitsspeicher | mindestens 8 GB RAM |
| Festplatte | ca. 1 GB frei für den CPU-Betrieb, ca. 6 GB mit GPU-Unterstützung (Sprachmodell plus CUDA-Bibliotheken) |
| Mikrofon | ein beliebiges Eingabegerät (eingebautes Notebook-Mikrofon reicht) |
| Grafikkarte | optional, aber empfohlen: NVIDIA-GPU mit CUDA-Unterstützung. Ohne GPU läuft die App auf der CPU, dann etwas langsamer |
| Internet | für den ersten Start, um das Sprachmodell zu laden. Danach nur für Glättung und Mistral-Erkennung |

Getestet wurde die App unter Windows 11 mit Python 3.14 und einer NVIDIA RTX 2060. Andere
Konfigurationen funktionieren ebenfalls, sofern die obigen Punkte erfüllt sind.

## Schnellstart in vier Schritten

Wenn du wenig Erfahrung mit Python hast, folge einfach dieser Reihenfolge. Alle Pakete landen in
einer eigenen virtuellen Umgebung (`.venv` im Projektordner), dein System-Python bleibt unberührt.

**1. Python installieren.** Lade Python von [python.org](https://www.python.org/downloads/) und
setze bei der Installation das Häkchen bei **"Add Python to PATH"**. Prüfe danach in der
Eingabeaufforderung (PowerShell), ob es funktioniert:

```
python --version
```

**2. Projekt herunterladen.** Lade dieses Repository als ZIP herunter und entpacke es, oder klone
es mit Git:

```
git clone https://github.com/erikchristi/open-whisper.git
cd open-whisper
```

Lege den Ordner möglichst an einen kurzen Pfad (zum Beispiel `C:\Tools\open-whisper`). Sehr lange
Pfade stoßen an die 260-Zeichen-Grenze von Windows und lassen die Installation scheitern.

**3. Einrichten.** Doppelklick auf `setup.bat`. Das Skript legt die `.venv` an und installiert alle
Abhängigkeiten. Findet es eine NVIDIA-Grafikkarte (ab RTX 20xx / Turing, aktueller Treiber nötig),
installiert es automatisch die GPU-Variante samt CUDA 13 und cuDNN 9 (einige GB, kein
CUDA-Toolkit nötig). Ohne NVIDIA-Karte läuft alles auf der CPU.

- `setup.bat cpu` erzwingt die CPU-Variante, auch wenn eine GPU vorhanden ist.
- `setup.bat` erneut ausführen aktualisiert oder repariert die Installation, nötig auch nach jedem
  `git pull`, der `requirements.txt` ändert. Beende die App vorher
  über das Tray-Icon, sonst sind ihre Dateien gesperrt.

**4. App starten.** Doppelklick auf `start_diktat.bat` (startet ohne Konsolenfenster) oder mit
sichtbarer Konsole in PowerShell:

```
.venv\Scripts\python.exe app.py
```

Beim allerersten Start lädt die App das Sprachmodell herunter (Parakeet in voller Genauigkeit
mit ca. 2,4 GB bei GPU, int8-quantisiert mit ca. 0,65 GB bei CPU). Das dauert einen Moment und passiert nur einmal.
Danach liegt es auf deinem Rechner und die lokale Erkennung funktioniert ohne Internet.

## Bedienung

| Taste | Funktion |
|---|---|
| **F8 halten** | Push to talk: solange gedrückt wird aufgenommen, beim Loslassen wird transkribiert und eingefügt |
| **F9** | Umschalten: einmal drücken startet die Aufnahme, erneut drücken stoppt sie (für längere Diktate) |
| **Esc** | bricht die laufende Aufnahme ab, nichts wird eingefügt. Außerhalb einer Aufnahme bleibt Esc unberührt |

Ein kleines Overlay unten in der Bildschirmmitte zeigt den Status
(Aufnahme, Transkribiere, Eingefügt). Während der Aufnahme läuft dort ein **VU-Meter** mit. Wenn
die Balken beim Sprechen ausschlagen, kommt dein Mikrofon nachweislich in der App an. Im
System-Tray sitzt ein Mikrofon-Icon mit Statusanzeige und den Menüpunkten "Einstellungen",
"Letztes Diktat erneut versuchen" und "Beenden".

**Wenn etwas schiefgeht:** Jede Aufnahme wird vor der Erkennung gesichert und normalerweise erst
gelöscht, wenn der Text angekommen ist. Aufgehoben werden höchstens die 30 jüngsten Aufnahmen ohne Text aus
den letzten 100 Diktaten, ältere löscht die App. Scheitert die Erkennung oder das Einfügen, holt "Letztes Diktat erneut versuchen"
im Tray-Menü den Text zurück, auch nach einem Neustart. Er liegt dann in der Zwischenablage.

**Hinweis zum Mikrofon:** Der Mikrofon-Stream bleibt dauerhaft offen, solange die App läuft
(der Windows-Mikrofon-Indikator leuchtet also durchgehend). Das ist Absicht, denn nur so startet
die Aufnahme ohne Verzögerung. Ein Ringpuffer von 0,4 Sekunden sorgt außerdem dafür, dass auch
Wörter erfasst werden, die minimal vor dem Tastendruck beginnen. Außerhalb einer Aufnahme wird
nichts gespeichert. Der Puffer wird laufend überschrieben und verlässt nie den Arbeitsspeicher.

## Einstellungen

Rechtsklick auf das Mikrofon-Icon im Tray, dann "Einstellungen". Gespeichertes gilt ab dem nächsten
Diktat, nur ein anderes Mikrofon braucht einen Neustart der App.

| Bereich | Was du dort einstellst |
|---|---|
| Erkennung | auf diesem Rechner oder durch Mistral, dazu der Mistral-Key |
| Glättung | an oder aus, Anbieter (Mistral, OpenAI, Groq, Google, DeepSeek, eigener Server), Key, Modell, Verbindungstest |
| Aufnahme | Mikrofon, beide Tasten, längste Aufnahme |
| Wörterbuch | wie Namen und Fachwörter geschrieben werden sollen |
| Snippets | Auslöser, die durch einen festen Text ersetzt werden, etwa „meine Signatur“ |
| Verlauf | die letzten 100 Diktate ansehen, kopieren, löschen, oder den Verlauf ganz abschalten |

**API-Key:** Du legst ihn beim Anbieter an und trägst ihn im Fenster ein. Er liegt danach nur in der
Windows-Anmeldeinformationsverwaltung, nicht in einer Datei, und wird nicht mehr angezeigt. Änderst du die Adresse
eines Servers, fragt das Fenster, ob der gespeicherte Key dorthin gehen darf.

**Tasten:** Im Fenster wählst du einzelne Tasten von F1 bis F24. Kombinationen wie `ctrl+shift+d` gehen nur für
`hotkey_toggle` in `settings.json` (siehe unten). Die App hört sie mit, fängt sie aber nicht ab: Sie kommen auch im
aktiven Programm an.

## Eine Datei erkennen

```
.venv\Scripts\python.exe app.py --file aufnahme.wav
```

Gibt den Text auf stdout aus, Hinweise und Fehler auf stderr. Es gelten deine Einstellungen, auch Mistral und
Glättung. Das geht neben der laufenden App und schreibt nichts in den Verlauf. Gebraucht wird eine unkomprimierte
WAV-Datei (PCM). Fehlt ihr Ende, wird der vorhandene Teil erkannt und stderr sagt es. Bei Fehlern ist der Exit-Code ungleich 0.

## Konfiguration als Datei

Das meiste davon steht im Einstellungsfenster. Alle Werte haben sinnvolle Voreinstellungen, du musst nichts
ändern, um loszulegen. Die
Voreinstellungen stehen in `config.json` im Projektordner. Deine eigenen Werte gehören in
`%APPDATA%\open-whisper\settings.json`; dort genügt, was abweicht, zum Beispiel
`{"max_seconds": 600}`. Änderungen in `config.json` wirken weiterhin, `settings.json` hat aber Vorrang.

Die App liest beide Dateien vor jedem Diktat neu. Nur Tasten, Mikrofon, Vorlauf und Modell
(`hotkey_*`, `input_device`, `pre_roll_seconds`, `device`, `model`, `quantization_*`) brauchen einen Neustart,
wenn du sie in der Datei änderst.

Ist eine der Dateien unlesbar, meldet die Pille das nach dem Diktat. Bis dahin gilt der letzte lesbare
Stand von `settings.json`; ohne den bleiben Verlauf und Glättung aus. Gesicherte Aufnahmen löscht die App nur, wenn du
den Verlauf selbst abgeschaltet hast. Unbrauchbare Werte nennt das Einstellungsfenster, Speichern ersetzt sie durch die
dort gezeigten. Gingen dabei gesicherte Aufnahmen verloren, fragt es vorher.

| Option | Voreinstellung | Bedeutung |
|---|---|---|
| `hotkey_ptt` | `"f8"` | Push-to-talk-Taste (halten); leerer Wert `""` deaktiviert sie |
| `hotkey_toggle` | `"f9"` | Umschalt-Taste; leerer Wert `""` deaktiviert sie. Auch Kombinationen, zum Beispiel `"ctrl+shift+d"`, die kommen dann zusätzlich im aktiven Programm an |
| `device` | `"auto"` | `auto` (nutzt GPU, sonst CPU), `cuda` oder `cpu` |
| `model` | `"nemo-parakeet-tdt-0.6b-v3"` | Modellname für onnx-asr (die Sprache wird automatisch erkannt) |
| `quantization_gpu` / `quantization_cpu` | `null` / `"int8"` | Quantisierung je nach Gerät (`null` steht für volle Genauigkeit) |
| `input_device` | `null` | Mikrofon, Name oder Index (`null` steht für Standardmikrofon; Liste anzeigen mit `.venv\Scripts\python.exe -m sounddevice`) |
| `paste_method` | `"clipboard"` | `clipboard` (Strg+V, Zwischenablage wird danach wiederhergestellt) oder `type` (zeichenweise tippen) |
| `max_seconds` | `1200` | Maximale Aufnahmedauer in Sekunden, danach wird automatisch transkribiert |
| `pre_roll_seconds` | `0.4` | Vorlauf aus dem Ringpuffer, der jeder Aufnahme vorangestellt wird |
| `history` | `true` | Verlauf der letzten 100 Diktate in `%APPDATA%\open-whisper\history.json`. Bei `false` kommen keine neuen Texte dazu, und nicht erkannte Aufnahmen werden beim Beenden gelöscht. Ältere Einträge bleiben, bis du sie im Einstellungsfenster löschst |
| `asr` | `"local"` | Erkennung: `local` oder `mistral` |
| `asr_model` / `asr_timeout_seconds` | `""` / `60` | Modell für Mistral (leer = Vorgabe) und die Zeit, nach der lokal erkannt wird |
| `polish` / `polish_timeout_seconds` | `true` / `20` | Glättung an oder aus und die Zeit, nach der der ungeglättete Text gilt |
| `provider` | `"mistral"` | Anbieter für die Glättung: `mistral`, `openai`, `groq`, `google`, `deepseek`, `custom` |
| `models` / `provider_urls` | `{}` | Modell und Basis-Adresse je Anbieter, zum Beispiel `{"groq": "..."}` |
| `dictionary` | `[]` | `[{"write": "Logikfusion", "heard": ["logik fusion"]}]` |
| `snippets` | `[]` | `[{"trigger": "meine signatur", "text": "Viele Grüße"}]` |

## Tests ohne Mikrofon

```
.venv\Scripts\python.exe test_pipeline.py     (TTS-Audio erzeugen, transkribieren, Ergebnis prüfen)
.venv\Scripts\python.exe test_recorder.py     (Pre-Roll, Ringpuffer und Zeitlimit des Recorders)
```

## Fehlersuche

- **Logs**: Die Datei `app.log` im Projektordner enthält alle Meldungen.
- **Kein Text erscheint**: Manche Apps, die mit Administratorrechten laufen, empfangen keine
  Eingaben von normalen Prozessen. Starte die App in dem Fall ebenfalls über "Als Administrator
  ausführen".
- **Falsches Mikrofon**: Wähle es in den Einstellungen unter "Aufnahme" und starte die App neu. Ohne Angabe wählt die App
  automatisch den WASAPI-Standardeingang mit nativer Abtastrate und prüft, ob wirklich Daten
  fließen (in `app.log` erscheint dann "Mikrofon-Stream aktiv"). Schlägt das VU-Meter bei der
  Aufnahme nicht aus, greift die App auf das falsche Gerät zu.
- **"ohne Glättung" in der Pille**: Dahinter steht der Grund. Fehlt der Key, trag ihn in den Einstellungen unter
  "Glättung" ein oder schalte die Glättung dort aus. "Verbindung testen" prüft Key und Modell.
- **"Einstellungen nicht verfügbar"**: Nach einem Update fehlt ein Paket. App beenden, `setup.bat` ausführen.
- **GPU wird nicht genutzt**: Prüfe `app.log` auf die Zeile "Modell bereit". Steht dort `cpu`,
  zeigt die Zeile "Modell-Load auf cuda fehlgeschlagen" den Grund. Häufigste Ursachen: die
  CPU-Variante `onnxruntime` ist installiert, CUDA 13 oder cuDNN fehlen, oder der Grafiktreiber
  ist zu alt. Abhilfe: Treiber aktualisieren, App beenden und `setup.bat` erneut ausführen.
- **Installation bricht mit "No such file or directory" oder "Long Path" ab**: Der Projektpfad ist
  zu lang. Verschiebe den Ordner an einen kürzeren Pfad, lösche `.venv` und starte `setup.bat` neu.

## Grenzen dieser Version

- Ohne Glättung bleiben Füllwörter so, wie du sie sprichst.
- Kein automatischer Start mit Windows. Bei Bedarf legst du eine Verknüpfung zu
  `start_diktat.bat` in den Autostart-Ordner (`shell:startup`).

## Lizenz

Lizenziert unter der [Apache-Lizenz 2.0](LICENSE).
