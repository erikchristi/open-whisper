# Open Whisper einrichten (Anleitung für Claude Code)

Diese Datei liest Claude Code und richtet die App damit ein oder aktualisiert sie. Du willst alles selbst machen? Dann
folge der [README](README.md#installieren-und-starten).

**So nutzt du sie:** Öffne Claude Code auf deinem Windows-Rechner und schick ihm diesen Text:

```
Richte mir Open Whisper auf diesem Windows-PC ein. Lies dafür zuerst
https://raw.githubusercontent.com/erikchristi/open-whisper/main/SETUP.md
und folge der Anleitung Schritt für Schritt. Ich bin Anfänger, erklär mir kurz und einfach, was du tust.
```

Derselbe Text geht auch, wenn du die App schon hast. Dann wird sie aktualisiert.

---

Ab hier: Anweisungen für Claude Code. Die Befehle sind für PowerShell.

## Regeln

- Antworte in der Sprache des Nutzers, kurz und ohne Fachbegriffe.
- Sag vor jeder Installation, was du installierst, und warte auf ein Ja.
- Frag nie nach einem API-Key und nimm keinen im Chat an. Den trägt der Nutzer selbst im Einstellungsfenster ein.
- Beende die App nie selbst. Läuft sie, bitte den Nutzer: Rechtsklick auf das Mikrofon-Symbol neben der Uhr, „Beenden“.
- Ändere nichts am Code. Klappt ein Schritt nicht, zeig die Fehlermeldung und erklär sie.

## 1. Ist die App schon da?

Frag den Nutzer, ob er Open Whisper schon hat und in welchem Ordner. Wenn ja, weiter bei [Aktualisieren](#aktualisieren).

## 2. Python 3.14 und Git

Prüfe beides:

```powershell
py -3.14 --version
git --version
```

Fehlt etwas, installiere es nach einem Ja des Nutzers:

```powershell
winget install --id Python.Python.3.14 -e --source winget --accept-source-agreements --accept-package-agreements
winget install --id Git.Git -e --source winget --accept-source-agreements --accept-package-agreements
```

Python 3.15 geht noch nicht, weil `onnxruntime` dafür fehlt. Eine andere Python-Version darf daneben installiert bleiben.

Danach kennt das offene Fenster die neuen Programme noch nicht. Lade den Suchpfad neu, und zwar im selben Befehl wie
alles, was `py` oder `git` braucht:

```powershell
$env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')
```

Gibt es `winget` nicht, soll der Nutzer Python von
https://www.python.org/ftp/python/3.14.10/python-3.14.10-amd64.exe laden und beim Installieren „Add python.exe to PATH“
anhaken. Git gibt es unter https://git-scm.com/download/win.

## 3. Herunterladen

Der Pfad muss kurz sein, sonst scheitert die Installation an der Windows-Grenze von 260 Zeichen. Gibt es den Ordner
schon, sieh erst hinein und überschreib nichts.

```powershell
New-Item -ItemType Directory -Force C:\Tools | Out-Null
git clone https://github.com/erikchristi/open-whisper.git C:\Tools\open-whisper
```

## 4. Einrichten

Leg die Umgebung zuerst selbst mit Python 3.14 an. `setup.bat` benutzt sie dann und greift nicht zu einer neueren Version:

```powershell
Set-Location C:\Tools\open-whisper
py -3.14 -m venv .venv
```

Prüfe mit `nvidia-smi -L`, ob eine Grafikkarte von NVIDIA da ist. Wenn ja, frag den Nutzer: Mit ihr geht die Erkennung
schneller, dafür werden einige GB zusätzlich geladen. Ohne Karte oder bei Nein nimm `cpu`.

```powershell
$env:SETUP_NOPAUSE = '1'
.\setup.bat        # mit NVIDIA-Karte
.\setup.bat cpu    # ohne
```

Das dauert mehrere Minuten, mit NVIDIA-Karte länger. Lass es im Hintergrund laufen und warte, bis es fertig ist. Am Ende
muss „Fertig“ dastehen und der Exit-Code 0 sein.

## 5. Starten

Sag dem Nutzer vorher, dass die App danach F8 und F9 belegt und das Mikrofon offen hält.

```powershell
.\start_diktat.bat
```

Die App hat kein Hauptfenster. Beim ersten Start lädt sie das Sprachmodell (etwa 0,65 GB, mit NVIDIA-Karte etwa 2,4 GB).
Warte, bis in `app.log` „Modell bereit“ steht. Steht dort ein Fehler, hilft die Tabelle
[Wenn etwas nicht klappt](README.md#wenn-etwas-nicht-klappt).

Biete an, eine Verknüpfung anzulegen. Der Befehl erzeugt `Open-Whisper.lnk` im Projektordner, die kopierst du auf den
Desktop:

```powershell
powershell -ExecutionPolicy Bypass -File make_shortcut.ps1
Copy-Item Open-Whisper.lnk ([Environment]::GetFolderPath('Desktop'))
```

## 6. Dem Nutzer erklären

1. Das Mikrofon-Symbol sitzt unten rechts neben der Uhr, oft hinter dem Pfeil **^**. Grün heißt bereit.
2. In ein Textfeld klicken, **F8 halten**, sprechen, loslassen. Für lange Texte **F9** drücken und am Ende noch einmal.
   **Esc** bricht ab.
3. Steht danach „ohne Glättung: API-Key fehlt“ in der Anzeige, ist das kein Fehler. Diktieren geht ohne Key.
4. Wer Satzzeichen und Versprecher aufräumen lassen will, erstellt bei einem Anbieter einen Key:
   [OpenRouter](https://openrouter.ai/settings/keys), [OpenAI](https://platform.openai.com/api-keys) oder
   [Mistral](https://console.mistral.ai/api-keys). Eintragen: Rechtsklick auf das Symbol, „Einstellungen“, „Glättung“,
   Anbieter wählen, Key einfügen, „Verbindung testen“, „Speichern“. Der Text geht dann an diesen Anbieter.

## Aktualisieren

1. Der Nutzer beendet die App über das Symbol.
2. Im App-Ordner `git status --short` ausführen. Hat der Nutzer `config.json` geändert, sichere sie als
   `config.alt.json`, frag ihn und setz sie dann mit `git checkout -- config.json` zurück. Die Einstellungen macht er
   danach im Einstellungsfenster neu.
3. `git pull --ff-only`. Gibt es keinen Ordner `.git`, wurde die App als ZIP geladen: Dann lade sie wie in Schritt 3 in
   einen neuen Ordner und mach ab dort weiter. Den alten Ordner löscht der Nutzer selbst.
4. Fehlt der Ordner `.venv`, prüfe Python wie in Schritt 2 und leg ihn wie in Schritt 4 an. Dann `setup.bat` wie in
   Schritt 4 ausführen und die App starten.
