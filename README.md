# Open Whisper

Open Whisper schreibt für dich mit. Du hältst eine Taste, sprichst, und der Text steht dort, wo dein Cursor ist: in der
Mail, im Chat, im Browser, im Editor. Die Spracherkennung läuft auf deinem Windows-Rechner und kostet nichts. Auf Wunsch
setzt ein Anbieter deiner Wahl danach Satzzeichen und streicht „äh“ und Versprecher.

![Die Anzeige am unteren Bildschirmrand in vier Zuständen: Aufnahme mit Pegel und Zeit, Transkribiere, Eingefügt, Nichts erkannt](docs/bilder/pille.png)

**Inhalt:** [Installieren und starten](#installieren-und-starten) · [Dein erstes Diktat](#dein-erstes-diktat) ·
[Funktionen](#funktionen) · [Datenschutz](#datenschutz) · [Kosten](#kosten) · [Wenn etwas nicht klappt](#wenn-etwas-nicht-klappt) ·
[Alle Einstellungen als Datei](#alle-einstellungen-als-datei) · [Entwickeln und prüfen](#entwickeln-und-prüfen) · [Lizenz](#lizenz)

## Was du brauchst

| | |
|---|---|
| Windows | 10 oder 11, 64 Bit |
| Python | 3.14. Mit 3.15 klappt die Installation noch nicht |
| Arbeitsspeicher | mindestens 8 GB |
| Freier Platz | etwa 1 GB, mit Grafikkarte von NVIDIA etwa 6 GB |
| Mikrofon | irgendeins, das eingebaute im Notebook reicht |
| Grafikkarte | nicht nötig. Mit einer von NVIDIA (ab RTX 20xx) geht die Erkennung schneller |
| Internet | für die Installation und den ersten Start. Danach nur für Glättung und Mistral-Erkennung |

Getestet unter Windows 11 mit Python 3.14 und einer NVIDIA RTX 2060.

## Installieren und starten

**Mit Claude Code geht es fast von allein:** Schick ihm den Text aus [SETUP.md](SETUP.md), dann lädt und installiert er alles
und fragt vorher nach. Auch das Aktualisieren geht so. Von Hand sind es vier Schritte:

**1. Python installieren.** Lade [Python 3.14](https://www.python.org/ftp/python/3.14.10/python-3.14.10-amd64.exe) und setze bei
der Installation das Häkchen bei **„Add python.exe to PATH“**. Nimm nicht das neuere 3.15, dafür fehlt noch ein nötiges Paket.
Zur Kontrolle öffnest du im Startmenü „PowerShell“ und tippst `python --version`. Es muss 3.14 erscheinen.

**2. Open Whisper herunterladen.** Klick auf der GitHub-Seite des Projekts auf „Code“, dann auf „Download ZIP“, und entpacke
die Datei. Nimm einen Ordner mit kurzem Pfad, zum Beispiel `C:\Tools\open-whisper`. Bei sehr langen Pfaden scheitert die
Installation an einer Grenze von Windows (260 Zeichen). Mit Git geht es so:

```
git clone https://github.com/erikchristi/open-whisper.git
```

**3. Einrichten.** Doppelklick auf `setup.bat` und warten, bis „Fertig“ dasteht. Alles landet im Ordner `.venv` im Projekt,
dein übriges Python bleibt, wie es ist. Mit einer Grafikkarte von NVIDIA lädt das Skript einige GB zusätzlich (CUDA 13 und
cuDNN 9), dafür muss nur der Grafiktreiber aktuell sein. Willst du das nicht, starte in PowerShell `.\setup.bat cpu`.

**4. Starten.** Doppelklick auf `start_diktat.bat`. **Das schwarze Fenster schließt sich sofort wieder. Das ist richtig so.**
Die App läuft danach unsichtbar weiter und hat kein Hauptfenster. Du findest sie als kleines **Mikrofon-Symbol unten rechts
neben der Uhr**, oft versteckt hinter dem Pfeil **^**. Zieh es von dort auf die Taskleiste, dann bleibt es sichtbar.

Beim ersten Start lädt die App das Sprachmodell: etwa 0,65 GB, mit NVIDIA-Karte etwa 2,4 GB. Das passiert nur einmal.

**Das Symbol zeigt dir, was los ist:**

| Farbe | Bedeutung |
|---|---|
| Orange | Das Sprachmodell lädt noch |
| Grün | Bereit |
| Rot | Aufnahme läuft |
| Grau | Das Sprachmodell ließ sich nicht laden, Details stehen in `app.log` |

**Rechtsklick auf das Symbol** öffnet das Menü: „Einstellungen“, „Letztes Diktat erneut versuchen“ und „Beenden“.

**Verknüpfung anlegen:** Dieser Befehl in PowerShell, ausgeführt im Projektordner, erzeugt dort `Open-Whisper.lnk`. Die
Datei kannst du auf den Desktop legen oder auf die Taskleiste ziehen.

```
powershell -ExecutionPolicy Bypass -File make_shortcut.ps1
```

**Mit Windows starten:** Das macht die App nicht von selbst. Drück Windows+R, gib `shell:startup` ein und leg die
Verknüpfung in den Ordner, der aufgeht.

**Aktualisieren:** App über das Symbol beenden, die neue Fassung laden (`git pull` oder ZIP), dann `setup.bat` noch einmal
ausführen. Das repariert auch eine kaputte Installation. Deine Einstellungen bleiben, sie liegen in einem anderen Ordner.

## Dein erstes Diktat

1. Warte, bis das Symbol grün ist.
2. Klick in ein Textfeld, zum Beispiel in eine neue Mail.
3. **Halte F8** und sprich einen Satz. Unten in der Bildschirmmitte erscheint eine dunkle Anzeige, ihre Balken schlagen mit
   deiner Stimme aus.
4. Lass F8 los. Kurz danach steht der Text im Feld.

Meldet die Anzeige danach „ohne Glättung: API-Key fehlt“, ist das kein Fehler. Der Text ist da, nur ohne Nachbearbeitung.
Trag einen Key ein ([so geht es](#text-glätten)) oder schalte die Glättung in den Einstellungen aus.

## Funktionen

Eingestellt wird alles im selben Fenster: Rechtsklick auf das Symbol, „Einstellungen“. Klick am Ende auf „Speichern“. Es
gilt ab dem nächsten Diktat, nur ein anderes Mikrofon braucht einen Neustart der App.

### Diktieren mit zwei Tasten

**Was es tut:** Eine Taste ist für kurze Sätze da, die andere für lange Texte.

| Taste | Wirkung |
|---|---|
| **F8 halten** | Die Aufnahme läuft, solange du hältst |
| **F9 drücken** | Startet die Aufnahme, noch einmal F9 beendet sie. Deine Hände bleiben frei |
| **Esc** | Bricht eine laufende Aufnahme ab, eingefügt wird nichts. Sonst wirkt Esc wie immer |

**So benutzt du es:** Klick ins Textfeld, drück die Taste und sprich. Eingefügt wird in das Fenster, das am Ende aktiv ist.
Text, den du vorher kopiert hattest, liegt danach wieder in der Zwischenablage. Ein kopiertes Bild geht dabei verloren.

**Beispiel:** Im Chat F8 halten, „Bin in zehn Minuten da“ sagen, loslassen.

Die letzten 0,4 Sekunden vor dem Tastendruck gehören zur Aufnahme, damit das erste Wort nicht fehlt. Dafür bleibt das Mikrofon
offen, solange die App läuft, und Windows zeigt sein Mikrofon-Zeichen an. Außerhalb einer Aufnahme wird nichts gespeichert. Der
kurze Puffer wird laufend überschrieben und verlässt nie den Arbeitsspeicher.

### Lange Diktate

**Was es tut:** Ein Diktat darf bis zu 20 Minuten dauern.

**So benutzt du es:** F9 drücken und sprechen. Eine Minute vor Schluss meldet die Anzeige „Noch 1 Minute bis zum Zeitlimit“
und zählt danach die Sekunden herunter. Ist die Zeit um, endet die Aufnahme von selbst und der Text wird eingefügt.

**Beispiel:** Für ein Protokoll von einer Stunde stellst du unter „Aufnahme“ die längste Aufnahme auf 60 Minuten. Möglich
sind 0,2 bis 240.

### Die Anzeige am unteren Rand

**Was es tut:** Sie sagt dir, was gerade passiert, ohne dir Klicks oder den Cursor wegzunehmen.

**So benutzt du es:** Nur hinsehen.

| Du liest | Das heißt |
|---|---|
| Balken und Zeit | Aufnahme läuft. Bewegen sich die Balken beim Sprechen, kommt dein Mikrofon an |
| „Transkribiere“ | Der Text entsteht gerade |
| „Modell lädt noch“ | Dein Diktat ist aufgenommen und kommt dran, sobald das Sprachmodell bereit ist |
| „Eingefügt“ | Fertig. Dahinter kann ein Hinweis stehen, etwa „ohne Glättung“ mit dem Grund |
| „Abgebrochen“ | Du hast Esc gedrückt, es wurde nichts eingefügt |
| „Zu kurz“ | Die Taste war kürzer als 0,3 Sekunden gedrückt |
| „Nichts erkannt“ | Es war nichts zu hören, oder das Sprachmodell hat nichts verstanden |
| „Noch beschäftigt“ | Das vorige Diktat ist noch in Arbeit, gleich noch einmal drücken |
| „Fehler …“ | Der Grund steht dahinter. Bei „Aufnahme gesichert“ [holst du den Text zurück](#ein-diktat-zurückholen) |

### Erkennung: auf deinem Rechner oder bei Mistral

**Was es tut:** Macht aus deiner Stimme Text, möglichst so, wie du es gesagt hast. „Äh“ und Versprecher bleiben meist
stehen, die räumt erst die [Glättung](#text-glätten) auf. Voreingestellt ist „Auf diesem Rechner“: Dort arbeitet
[Parakeet TDT 0.6B v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3) von NVIDIA. Es versteht 25 europäische Sprachen,
darunter Deutsch und Englisch, und merkt selbst, welche du sprichst. Alternativ schickt die App deine Aufnahme an Mistral.

**So benutzt du es:** Für die Erkennung auf deinem Rechner musst du nichts tun. Für Mistral wählst du unter „Erkennung“ den
Punkt „Mistral (Cloud)“, trägst deinen Mistral-Key ein und speicherst.

**Beispiel:** Du sagst „treffen wir uns um zwei äh nein um drei“. Daraus wird „Treffen wir uns um zwei, äh nein, um drei?“.

**Wenn Mistral ausfällt:** Du hast Mistral gewählt und bist ohne Netz unterwegs. Dann erkennt dein Rechner dieselbe Aufnahme, und die
Anzeige sagt „lokal erkannt“ mit dem Grund. Genauso ist es ohne Key oder ohne Guthaben.

### Text glätten

**Was es tut:** Ein Sprachmodell setzt Satzzeichen, korrigiert Groß- und Kleinschreibung und streicht „äh“, doppelte Wörter
und Versprecher. Aufzählungen wie „erstens, zweitens“ werden eine Liste, „neue Zeile“ und „neuer Absatz“ werden Umbrüche.
Deine Wortwahl soll bleiben. Weicht die Antwort zu stark vom Gesagten ab, nimmt die App den Text ohne Glättung.

**Beispiel:** Aus „Treffen wir uns um zwei, äh nein, um drei?“ wird „Treffen wir uns um drei?“. Auch ein Neuanfang klappt: „Der Zug
kommt um acht. Ach Mist, nochmal von vorne. Der Zug kommt um neun.“ wird zu „Der Zug kommt um neun.“

![Bereich Glättung mit aufgeklappter Modell-Liste: oben das empfohlene Modell mit Häkchen, darunter weitere Modelle, unten Liste neu laden](docs/bilder/auswahlliste.png)

**So benutzt du es:**

1. Leg bei einem der Anbieter ein Konto an und erzeuge dort einen API-Key. Das ist eine lange Zeichenfolge, mit der sich die
   App bei ihm ausweist.
2. Öffne in den Einstellungen „Glättung“, wähl den Anbieter und füg den Key ein.
3. Das Modell kannst du leer lassen, dann gilt das empfohlene. Sonst klick auf den Pfeil: Die App lädt die Liste vom Anbieter.
   Tippst du ins Feld, zeigt sie nur passende Namen. Du kannst auch einen Namen eintragen, der nicht darin steht.
4. „Verbindung testen“ zeigt, ob Key und Modell funktionieren.
5. Klick auf „Speichern“.

| Anbieter | Empfohlenes Modell |
|---|---|
| Mistral | `ministral-3b-2512` |
| OpenAI | `gpt-6-luna` |
| Groq | `openai/gpt-oss-20b` |
| Google | `gemini-3.5-flash-lite` |
| DeepSeek | `deepseek-flash` |
| OpenRouter | `openai/gpt-6-luna` |
| Eigener Server | keins, den Namen gibst du an |

Dein Key liegt nur in der Windows-Anmeldeinformationsverwaltung, nicht in einer Datei, und wird nicht wieder angezeigt. Mit
„Key löschen“ entfernst du ihn.

**OpenRouter:** Ein Konto und ein Key für Hunderte Modelle verschiedener Firmen. In der Liste hilft Tippen: „mistral 3b“ zeigt
nur Namen, in denen beides vorkommt. OpenRouter gibt deinen Text an den Betreiber des Modells weiter. Darauf weist dich das
Fenster hin, wenn du OpenRouter zum ersten Mal wählst. Bevor du auf „Verstanden“ geklickt und gespeichert hast, geht kein Diktat
dorthin, der Text wird ungeglättet eingefügt. Das gilt auch, wenn du OpenRouter von Hand in `settings.json` einträgst oder seine
Adresse bei „Eigener Server“. Die Modell-Liste kommt auch mit falschem Key, ob er stimmt, zeigt erst „Verbindung testen“.
OpenRouter glättet nur, die Erkennung läuft weiter auf deinem Rechner oder bei Mistral.

**Kostenlos mit OpenRouter:** Der Knopf „Nur kostenlose“ neben dem Modell-Feld zeigt nur Modelle, für die OpenRouter nichts
berechnet, zum Beispiel `google/gemma-4-31b-it:free`. Klick eins davon an und speichere. Bis dahin bleibt dein bisheriges Modell
gewählt. Du bezahlst mit deinem Text: Der Betreiber darf ihn in der Regel zum Training nutzen. Diktier damit also nichts
Vertrauliches. In deinem OpenRouter-Konto musst du das unter Datenschutz erlauben, sonst lehnt OpenRouter das Modell ab. Ohne
gekauftes Guthaben gehen 50 Anfragen am Tag, ab 10 gekauften Credits 1000 ([Quelle](https://openrouter.ai/docs/faq)). Ein langes
Diktat braucht mehrere Anfragen. Kostenlose Modelle sind oft überlastet, weil sich alle Nutzer ein Kontingent teilen. Dann oder
beim Tageslimit fügt die App deinen Text sofort ungeglättet ein. Für den Alltag ist ein bezahltes Modell zuverlässiger.

**Eigener Server:** Damit kann auch der Text bei dir bleiben. Läuft zum Beispiel [Ollama](https://ollama.com) auf diesem
Rechner, wählst du „Eigener Server“, lässt Adresse und Key, wie sie sind, und suchst dir das Modell aus der Liste. Es geht
jeder Server, der die Schnittstelle von OpenAI spricht. Außerhalb deines Netzes muss die Adresse mit `https://` beginnen.
Änderst du sie später, fragt das Fenster, ob der gespeicherte Key dorthin gehen darf.

### Stil je App

**Was es tut:** Die Glättung richtet sich danach, wo du gerade schreibst.

| Wo | Wirkung |
|---|---|
| Mail (etwa Outlook, Thunderbird, Gmail im Browser) | Diktierte Anrede und Gruß bekommen eigene Absätze |
| Chat (etwa Slack, Teams, WhatsApp) | Bleibt locker, ohne zusätzliche Absätze |
| Code (etwa VS Code, Terminal) | Befehle und Dateinamen bleiben stehen, alles in einer Zeile |
| Alles andere | Neutraler Fließtext |

**So benutzt du es:** Du musst nichts einstellen. Entscheidend ist das Fenster, das beim Start der Aufnahme aktiv ist. An den
Anbieter geht nur „Mail“, „Chat“, „Code“ oder „Sonstiges“, nie der Fenstertitel.

**Beispiel:** „Hallo Frau Weber, das Angebot kommt morgen, viele Grüße“ bekommt in Outlook Absätze. In Slack bleibt es am Stück.

### Wörterbuch

**Was es tut:** Namen und Fachwörter stehen so da, wie du sie schreibst. Es wirkt auch ohne Glättung.

**So benutzt du es:** Unter „Wörterbuch“ auf „Neu“ klicken. Oben steht die richtige Schreibweise, darunter, was die Erkennung
daraus macht. Mehreres trennst du mit Komma. Stimmt nur Groß- und Kleinschreibung nicht, darf das untere Feld leer bleiben.
Das klappt ab vier Zeichen.

![Bereich Wörterbuch: links die Liste der Einträge, rechts die gewünschte Schreibweise Logikfusion und darunter das Gehörte „logik fusion“](docs/bilder/woerterbuch.png)

**Beispiel:** Geschrieben „Dr. Müller“, gehört „doktor müller“.

### Snippets

**Was es tut:** Ein kurzer Auslöser wird durch einen längeren Text ersetzt, genau so, wie du ihn hinterlegt hast.

**So benutzt du es:** Unter „Snippets“ auf „Neu“ klicken, Auslöser und Text eintragen, speichern. Den Auslöser kannst du
allein sagen oder mitten im Diktat. Der Text dazu verlässt deinen Rechner nicht, auch nicht bei der Glättung.

**Beispiel:** Auslöser „meine Signatur“, Text „Viele Grüße, Max Mustermann, Tel. 030 1234567“.

### Verlauf

**Was es tut:** Merkt sich deine letzten 100 Diktate, nur auf diesem Rechner.

**So benutzt du es:** Unter „Verlauf“ einen Eintrag anklicken, dann „Kopieren“ oder „Löschen“. „Alle löschen“ räumt auch die
gesicherten Aufnahmen weg. Schaltest du „Verlauf führen“ aus, kommt nichts Neues dazu, und die App löscht beim Beenden
gesicherte Aufnahmen. Vorhandene Texte bleiben, bis du sie löschst.

**Beispiel:** Du hast das Mailfenster ohne Senden geschlossen. Der diktierte Text steht noch im Verlauf.

### Ein Diktat zurückholen

**Was es tut:** Jede Aufnahme wird vor der Erkennung gesichert und normalerweise erst gelöscht, wenn der Text angekommen ist.
Geht etwas schief, musst du nicht noch einmal sprechen.

**So benutzt du es:** Rechtsklick auf das Symbol, „Letztes Diktat erneut versuchen“. Der Text liegt danach in der
Zwischenablage, mit Strg+V fügst du ihn ein. Ist der Verlauf eingeschaltet, geht das auch nach einem Neustart der App.
Aufgehoben werden höchstens die 30 jüngsten Aufnahmen ohne Text aus den letzten 100 Diktaten.

**Beispiel:** Du beendest die App mitten in einer Aufnahme. Beim nächsten Start holst du sie über das Menü zurück.

### Mikrofon und Tasten ändern

**Was es tut:** Du bestimmst, welches Mikrofon zuhört und welche Tasten die Aufnahme starten.

![Bereich Aufnahme: Auswahl des Mikrofons, Taste zum Halten F8, Taste zum Umschalten F9, längste Aufnahme 20 Minuten](docs/bilder/einstellungen.png)

**So benutzt du es:** Unter „Aufnahme“ das Mikrofon aus der Liste wählen, speichern und die App neu starten. Für eine Taste
klickst du auf „Taste drücken“ und drückst sie. Möglich sind F1 bis F24, sie gelten sofort nach dem Speichern. Die gewählte
Taste ist dann in allen Programmen für das Diktieren belegt. Ein leeres Feld schaltet sie ab, eine von beiden muss bleiben.

**Beispiel:** Dein Programm braucht F9 selbst. Stell „Taste zum Umschalten“ auf F10.

Kombinationen wie Strg+Umschalt+D gehen nur zum Umschalten und nur [über die Datei](#alle-einstellungen-als-datei)
(`"hotkey_toggle": "ctrl+shift+d"`). Sie kommen auch im aktiven Programm an.

### Eine Tondatei in Text umwandeln

**Was es tut:** Erkennt eine WAV-Datei statt deiner Stimme, mit denselben Einstellungen, auch Mistral und Glättung.

**So benutzt du es:** PowerShell im Projektordner öffnen und den Namen der Datei angeben. Der Text erscheint darunter.

**Beispiel:**

```
.venv\Scripts\python.exe app.py --file aufnahme.wav
```

Die WAV-Datei muss unkomprimiert sein (PCM), MP3 geht nicht. Das klappt auch, während die App läuft, und schreibt nichts in den
Verlauf. Ist die Datei abgeschnitten, erkennt die App den vorhandenen Teil und sagt es. Für Skripte: Der Text geht nach stdout,
Hinweise und Fehler gehen nach stderr, und bei einem Fehler ist der Exit-Code ungleich 0.

## Datenschutz

| | Bleibt auf deinem Rechner | Geht hinaus |
|---|---|---|
| Erkennung „Auf diesem Rechner“ (Voreinstellung) | Tonaufnahme und Text | nichts |
| Erkennung „Mistral“ | | Tonaufnahme und die Schreibweisen aus deinem Wörterbuch, an Mistral |
| Glättung (eingeschaltet, arbeitet aber erst mit Key oder eigenem Server) | Tonaufnahme, Snippet-Texte, Fenstertitel | der erkannte Text, die Schreibweisen aus deinem Wörterbuch und „Mail“, „Chat“, „Code“ oder „Sonstiges“, an den gewählten Anbieter |
| Glättung mit OpenRouter | dasselbe | dasselbe, an OpenRouter und von dort an den Betreiber des gewählten Modells |
| Verlauf und gesicherte Aufnahmen | in `%APPDATA%\open-whisper` | nichts |
| API-Keys | in der Windows-Anmeldeinformationsverwaltung | nur an den Anbieter, zu dem sie gehören |

Je nach Betreiber kann das bei OpenRouter-Modellen gespeichert oder zum Training genutzt werden. Die App schränkt das nicht
ein. Das geht in den Datenschutz-Einstellungen deines OpenRouter-Kontos. Schließt du dort Betreiber aus, kann ein Modell
wegfallen, dann meldet die App „im OpenRouter-Konto ausgeschlossen“ und fügt den Text ungeglättet ein.

Wählst du den eigenen Server mit Ollama auf diesem Rechner, bleibt auch bei der Glättung alles hier. Beim ersten Start lädt
die App das Sprachmodell von Hugging Face. Öffnest du die Modell-Liste, tippst ins Modellfeld oder testest die Verbindung, fragt
sie den gewählten Anbieter mit deinem Key.

## Kosten

Die Erkennung auf deinem Rechner kostet nichts. Mistral nennt für die Erkennung auf seiner Preisseite 0,0035 $ je Minute Ton.
Was die Glättung kostet, hängt von Anbieter und Modell ab und steht auf dessen Preisseite. Abgerechnet wird über dein Konto
beim Anbieter.

OpenRouter schlägt auf die Preise der Modelle nichts auf, nimmt aber beim Aufladen per Karte 5,5 %, mindestens 0,80 $ (Stand
Dezember 2026, [Quelle](https://openrouter.ai/docs/faq)). Die Vorgabe `openai/gpt-6-luna` kostet dort 0,10 $ je Million
Tokens Eingabe und 0,50 $ je Million Tokens Ausgabe. Manche Modelle müssen nachdenken und lehnen die erste Anfrage ab. Die App
fragt dann gleich noch einmal, das dauert etwas länger. Kostenlose Modelle gibt es auch, siehe [Glättung](#text-glätten).

## Wenn etwas nicht klappt

Die Datei `app.log` im Projektordner enthält alle Meldungen im Einzelnen.

| Problem | Lösung |
|---|---|
| **Nach dem Start ist nichts zu sehen** | Das ist normal, die App hat kein Hauptfenster. Such das Mikrofon-Symbol neben der Uhr, auch hinter dem Pfeil **^**. Fehlt es auch dort, schau in `app.log` |
| **„Die App ist noch nicht eingerichtet“** | Führe zuerst `setup.bat` aus |
| **„ohne Glättung: API-Key fehlt“** | Trag unter „Glättung“ einen Key ein oder schalte die Glättung aus |
| **„ohne Glättung“ mit einem anderen Grund** | Der Text ist da, nur ungeglättet. „Verbindung testen“ unter „Glättung“ prüft Key und Modell. Bei „Zeitüberschreitung“ war der Anbieter zu langsam |
| **„Kein Guthaben oder Tarif beim Anbieter“** | Lade dein Konto beim Anbieter auf oder wähl einen anderen |
| **„Tageslimit für kostenlose Modelle erreicht“** | Morgen geht es weiter. Sofort hilft ein kostenpflichtiges Modell, auf Dauer Guthaben bei OpenRouter |
| **„Kostenloses Modell ist gerade überlastet“** | Versuch es später noch einmal oder wähl ein anderes Modell, am zuverlässigsten ein bezahltes |
| **„Im OpenRouter-Konto nicht erlaubt oder nicht mehr verfügbar“** | Erlaube kostenlose Modelle in den Datenschutz-Einstellungen deines OpenRouter-Kontos oder wähl ein anderes |
| **„… im OpenRouter-Konto ausgeschlossen“** | Wähl ein anderes Modell oder lockere die Datenschutz-Einstellungen in deinem OpenRouter-Konto. Vielleicht ist auch nur der Modellname falsch oder gerade kein Betreiber frei |
| **„OpenRouter erst in den Einstellungen bestätigen“** | Öffne „Glättung“, lies den Hinweis, klick auf „Verstanden“ und dann auf „Speichern“ |
| **„API-Key abgelehnt“** | Der Key stimmt nicht oder gehört zu einem anderen Anbieter. Erzeuge einen neuen und trag ihn ein |
| **Die Balken bewegen sich nicht** | Die App hört das falsche Mikrofon. Wähl es unter „Aufnahme“ und starte die App neu. In `app.log` steht „Mikrofon-Stream aktiv“, wenn Ton ankommt |
| **„Mikrofon-Fehler“** | Prüf, ob das Mikrofon angesteckt ist und ob Windows Desktop-Apps den Zugriff darauf erlaubt. Danach die App neu starten |
| **Der Text landet im falschen Fenster** | Eingefügt wird dort, wo der Cursor am Ende steht. Wechsle das Fenster erst nach „Eingefügt“. Den Text findest du im Verlauf |
| **In einem Programm erscheint kein Text** | Läuft es mit Administratorrechten, nimmt es von normalen Programmen nichts an. Starte dann auch Open Whisper mit „Als Administrator ausführen“ |
| **Eine Taste tut nichts** | Vielleicht belegt sie ein anderes Programm. Wähl unter „Aufnahme“ eine andere |
| **„Einstellungen nicht verfügbar“** | Nach einem Update fehlt ein Paket. App beenden, `setup.bat` ausführen |
| **`setup.bat` meldet, dass die App noch läuft** | Rechtsklick auf das Symbol, „Beenden“, dann noch einmal |
| **`setup.bat` bricht mit „No such file or directory“ oder „Long Path“ ab** | Der Pfad ist zu lang. Verschieb den Ordner, zum Beispiel nach `C:\Tools`, lösch darin `.venv` und starte `setup.bat` neu |
| **Die NVIDIA-Karte wird nicht genutzt** | Such in `app.log` die Zeile „Modell bereit“. Steht dort `cpu`, nennt „Modell-Load auf cuda fehlgeschlagen“ den Grund. Meist hilft: Grafiktreiber aktualisieren, App beenden, `setup.bat` ausführen |

## Alle Einstellungen als Datei

Das meiste hiervon steht im Einstellungsfenster, du brauchst die Datei also nur für Besonderes. Deine Werte liegen in
`%APPDATA%\open-whisper\settings.json`. Dort genügt, was abweicht, zum Beispiel `{"max_seconds": 600}`. Die Voreinstellungen
stehen in `config.json` im Projektordner, `settings.json` hat Vorrang.

Die App liest beide Dateien vor jedem Diktat neu. Nur `hotkey_*`, `input_device`, `sample_rate`, `pre_roll_seconds`, `device`,
`model` und `quantization_*` brauchen einen Neustart, wenn du sie in der Datei änderst.

| Schlüssel | Voreinstellung | Bedeutung |
|---|---|---|
| `hotkey_ptt` | `"f8"` | Taste zum Halten, `""` schaltet sie ab |
| `hotkey_toggle` | `"f9"` | Taste zum Umschalten, `""` schaltet sie ab. Auch Kombinationen wie `"ctrl+shift+d"` |
| `input_device` | `null` | Mikrofon, Name oder Nummer. `null` = Standard von Windows. Liste: `.venv\Scripts\python.exe -m sounddevice` |
| `max_seconds` | `1200` | längste Aufnahme in Sekunden |
| `pre_roll_seconds` | `0.4` | so viel Ton von vor dem Tastendruck kommt dazu |
| `sample_rate` | `16000` | Abtastrate für die Erkennung. Lass sie, wie sie ist |
| `paste_method` | `"clipboard"` | `clipboard` fügt mit Strg+V ein, `type` tippt Zeichen für Zeichen und lässt die Zwischenablage in Ruhe |
| `asr` | `"local"` | Erkennung: `local` oder `mistral` |
| `asr_model` | `""` | Modell für die Mistral-Erkennung, leer = Vorgabe |
| `asr_timeout_seconds` | `60` | so lange wartet die App auf Mistral, dann erkennt sie selbst |
| `polish` | `true` | Glättung an oder aus |
| `polish_timeout_seconds` | `20` | so lange wartet die App auf die Glättung, dann gilt der ungeglättete Text |
| `provider` | `"mistral"` | `mistral`, `openai`, `groq`, `google`, `deepseek`, `openrouter` oder `custom` (eigener Server) |
| `openrouter_accepted` | `false` | `true`, sobald du den Hinweis zu OpenRouter bestätigt und gespeichert hast. Ohne `true` geht nichts an OpenRouter |
| `models` | `{}` | Modell je Anbieter, zum Beispiel `{"groq": "openai/gpt-oss-20b"}` |
| `provider_urls` | `{}` | Adresse je Anbieter, zum Beispiel `{"custom": "http://127.0.0.1:11434/v1"}` |
| `dictionary` | `[]` | `[{"write": "Logikfusion", "heard": ["logik fusion"]}]` |
| `snippets` | `[]` | `[{"trigger": "meine signatur", "text": "Viele Grüße"}]` |
| `history` | `true` | Verlauf der letzten 100 Diktate in `history.json` im selben Ordner. Bei `false` kommen keine neuen dazu, und gesicherte Aufnahmen werden beim Beenden gelöscht |
| `device` | `"auto"` | `auto` (Grafikkarte, sonst Prozessor), `cuda` oder `cpu` |
| `model` | `"nemo-parakeet-tdt-0.6b-v3"` | Sprachmodell für [onnx-asr](https://github.com/istupakov/onnx-asr) |
| `quantization_gpu` | `null` | Genauigkeit auf der Grafikkarte, `null` = volle |
| `quantization_cpu` | `"int8"` | Genauigkeit auf dem Prozessor |
| `shortcuts_prompted` | `true` | Bei `false` legt die App beim nächsten Start Verknüpfungen auf dem Desktop und im Startmenü an, danach steht hier wieder `true` |

**Wenn die Datei kaputt ist:** Die App sagt es nach dem Diktat in der Anzeige. Bis dahin gilt der letzte lesbare Stand. Gibt es
keinen, bleiben Verlauf und Glättung vorsichtshalber aus, und die Erkennung bleibt auf deinem Rechner. Gesicherte Aufnahmen löscht
die App nur, wenn du den Verlauf selbst abgeschaltet hast. Im Einstellungsfenster steht, was nicht stimmt, und „Speichern“
ersetzt es durch die dort gezeigten Werte. Gingen dabei gesicherte Aufnahmen verloren, fragt es vorher. Eine unlesbare Datei
bleibt umbenannt liegen.

## Entwickeln und prüfen

Mit sichtbaren Meldungen startest du die App so:

```
.venv\Scripts\python.exe app.py
```

Stil, Syntax und Tests auf einmal, in Git Bash. Das nutzt eine eigene Umgebung (`.venv-check`) und braucht weder Mikrofon noch
Sprachmodell:

```
bash scripts/check.sh
```

Diese beiden laufen einzeln mit der Umgebung der App:

```
.venv\Scripts\python.exe test_pipeline.py     (Sprache erzeugen, echt erkennen, Ergebnis prüfen)
.venv\Scripts\python.exe test_recorder.py     (Vorlauf, Puffer und Zeitlimit der Aufnahme)
```

Wie sich die ganze App samt Fenstern auf einem unsichtbaren Desktop prüfen lässt, steht in
[.claude/skills/verify/SKILL.md](.claude/skills/verify/SKILL.md).

## Lizenz

Open Whisper steht unter der [Apache-Lizenz 2.0](LICENSE). Die Erkennung auf deinem Rechner nutzt
[Parakeet TDT 0.6B v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3) von NVIDIA über
[onnx-asr](https://github.com/istupakov/onnx-asr). Vorbild für die Bedienung ist [Wispr Flow](https://wisprflow.ai).
