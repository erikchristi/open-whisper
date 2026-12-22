---
name: verify
description: Prüft eine Änderung an Open-Whisper (Lokales Diktat), indem die App im frischen Klon wirklich installiert und benutzt wird - Hotkey, Aufnahme, echtes Modell, Einfügen, Pille und Einstellungsfenster als Bild. Ohne Mikrofon und Bildschirm, nur mit Testdaten. Verwenden nach jeder Änderung an app.py, flow/, config.json, requirements.txt oder setup.bat, vor jedem Commit oder PR, und wenn jemand fragt, ob etwas funktioniert.
---

# Verify: Open-Whisper wirklich benutzen

Pflicht bei jeder Änderung:

1. den geänderten Teil durchlaufen (Tabelle unten),
2. mindestens einen Fall ausführen, der scheitern soll,
3. Ausgabe oder Bild zeigen. "Müsste gehen" zählt nicht.

Zuerst im Projektordner die schnelle Prüfung: `bash scripts/check.sh`. Ist sie rot, erst das klären.

Alle Befehle sind für Git Bash. Jeder Block setzt sein Verzeichnis selbst, Variablen gelten nur im
eigenen Block.

## Nie auf dem Rechner des Nutzers

- **`app.py` oder `start_diktat.bat` nicht von Hand starten.** Die App belegt F8/F9 systemweit, öffnet
  das Mikrofon, fügt in das aktive Fenster ein und legt beim ersten Start `Open-Whisper.lnk` auf
  Desktop und Startmenü an.
  Auch eine kaputte oder fehlende `config.json` löst das aus, denn der Standardwert von
  `shortcuts_prompted` ist `false`. Vorhandene Verknüpfungen überschreibt die App nicht.
- Stattdessen `verify_app.py` nehmen. Es startet die App auf einem eigenen, unsichtbaren
  Windows-Desktop und stoppt nur Prozesse, die es selbst gestartet hat.
- Einstellungen, Verlauf und Keys des Nutzers bleiben außen vor: `verify_app.py` setzt `APPDATA` und
  `LOCALAPPDATA` auf ein Wegwerf-Profil, schaltet `keyring` per `PYTHON_KEYRING_BACKEND` ab und entfernt
  `*_API_KEY`. Die Blöcke unten setzen `APPDATA` und `keyring` selbst; bei eigenen Befehlen nicht weglassen.
- Nie `taskkill /IM python.exe`: Das trifft auch die laufende App des Nutzers.
- Nur TTS-Sprache verwenden, keine echten Aufnahmen.

## 1. Frischer Klon, abgesichert

Im Projektordner ausführen. Nimmt den aktuellen Branch samt nicht eingecheckter Änderungen
(gelöschte Dateien ausgenommen). Der Pfad muss kurz sein (260-Zeichen-Grenze von Windows).

```bash
KLON=/c/Temp/ow-verify
cd "$(git rev-parse --show-toplevel)" && test ! -e "$KLON" &&
git clone -q --branch "$(git branch --show-current)" . "$KLON" &&
{ git diff --name-only --diff-filter=d -z HEAD; git ls-files -o --exclude-standard -z; } |
  xargs -0 -r cp --parents -t "$KLON" &&
cd "$KLON" && python - <<'EOF'
import json, pathlib
p = pathlib.Path("config.json")
c = json.loads(p.read_text("utf-8"))
c.update(shortcuts_prompted=True, input_device=9999, hotkey_ptt="", hotkey_toggle="")
p.write_text(json.dumps(c, indent=2), "utf-8")
print("Klon abgesichert:", pathlib.Path.cwd())
EOF
```

Erwartet: `Klon abgesichert: C:\Temp\ow-verify`. Kommt nichts, gibt es den Ordner schon: erst
Schritt 7, dann neu. `input_device` 9999 gibt es nicht, das Mikrofon bleibt also zu.

## 2. Installieren (CPU)

```bash
cd /c/Temp/ow-verify && SETUP_NOPAUSE=1 cmd //c '.\setup.bat cpu' > setup.log 2>&1; echo "exit=$?"; tail -n 3 setup.log
```

Erwartet: `exit=0` und `Fertig. Starte die App mit start_diktat.bat`. Dauert etwa 1 Minute, ohne
pip-Cache länger. `//c` und `.\` müssen so bleiben: Git Bash macht aus `/c` sonst `C:\`, und ohne `.\`
findet cmd die Datei in Claude Code nicht.

## 3. Normalfall

```bash
cd /c/Temp/ow-verify && export PYTHONIOENCODING=utf-8 APPDATA=C:/Temp/ow-verify/out/profil PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring
PY=.venv/Scripts/python.exe
$PY test_recorder.py; echo "exit=$?"
$PY test_pipeline.py; echo "exit=$?"
$PY .claude/skills/verify/verify_app.py diktat out; echo "exit=$?"
$PY .claude/skills/verify/verify_app.py start out; echo "exit=$?"
$PY app.py --file "$TEMP/diktat_test.wav"; echo "exit=$?"
```

Der erste Lauf auf einem Rechner lädt das Modell nach `~/.cache/huggingface` (int8, ca. 0,65 GB).
Diesen Cache nie löschen, die App des Nutzers braucht ihn.

| Befehl | Was wirklich läuft | Erwartet, jeweils `exit=0` |
|---|---|---|
| `test_recorder.py` | Pre-Roll, Ringpuffer, Zeitlimit | `Alle Recorder-Tests bestanden.` |
| `test_pipeline.py` | TTS-WAV, echtes Modell, Text | `OK – Pipeline funktioniert (3/4 Kernwörter erkannt).` ("Cursor" hört das Modell oft falsch) |
| `verify_app.py diktat` | Tastendruck durch den registrierten Hook, Aufnahme in Echtzeit, Modell, Pille, Einfügen | `[OK]` für `f8_halten`, `f9_umschalten`, `stille`, `nur_angetippt` |
| `app.py --file` | dieselbe TTS-WAV (von `test_pipeline.py`) als Datei, ohne App | der Satz auf stdout, davor höchstens `Hinweis: ohne Glättung ...` auf stderr |
| `verify_app.py start` | `app.py` unverändert als Prozess, zweiter Start daneben | viermal `[OK]`, darunter `Zweitstart abgewiesen` |

`start` endet mit `ABBRUCH`, wenn die App des Nutzers gerade läuft (gleicher Port). Dann den Nutzer
fragen, nicht beenden. Der Traceback `Error querying device 9999` in der Ausgabe von `start` gehört dazu:
Er zeigt, dass die App ein fehlendes Mikrofon meldet und weiterläuft. `diktat` zeigt je Fall, was die Pille anzeigte und was eingefügt wurde; Bilder
und `diktat.log` liegen in `out/`.

## 4. Was scheitern soll

`stille` und `nur_angetippt` aus Schritt 3 gehören dazu: Pille `Nichts erkannt` und `Zu kurz`, Eingefügt
beide Male `nichts`.

Falscher Modellname, muss sauber gemeldet werden:

```bash
cd /c/Temp/ow-verify && export PYTHONIOENCODING=utf-8 APPDATA=C:/Temp/ow-verify/out/profil PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring
.venv/Scripts/python.exe -c "
import test_pipeline as t
echt = t.load_config
t.load_config = lambda: {**echt(), 'model': 'gibt-es-nicht'}
t.main()"; echo "exit=$?"
```

Erwartet: `FEHLER: Modell konnte nicht geladen werden: Model 'gibt-es-nicht' not supported!`, `exit=1`.

Dasselbe in der App: Diktat ohne Modell.

```bash
cd /c/Temp/ow-verify && .venv/Scripts/python.exe .claude/skills/verify/verify_app.py diktat out --modell gibt-es-nicht; echo "exit=$?"
```

Erwartet: `[OK] modell_fehlt`, Pille `Fehler: Modell nicht geladen ... Aufnahme gesichert`, nichts eingefügt,
`exit=0`.

Datei fehlt oder ist kein WAV:

```bash
cd /c/Temp/ow-verify && export PYTHONIOENCODING=utf-8 APPDATA=C:/Temp/ow-verify/out/profil PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring
for f in gibt-es-nicht.wav README.md; do .venv/Scripts/python.exe app.py --file $f; echo "exit=$?"; done
```

Erwartet: `Fehler: Datei nicht gefunden: gibt-es-nicht.wav` und `Fehler: README.md ist keine lesbare WAV-Datei ...`,
beide Male `exit=1`.

Für eine eigene Änderung den passenden Fehlerfall ergänzen, nicht nur diese wiederholen.

## 5. Pille als Bild

```bash
cd /c/Temp/ow-verify && .venv/Scripts/python.exe .claude/skills/verify/verify_app.py overlay out; echo "exit=$?"
```

Dauert knapp 1 Minute. Durchläuft alle Zustände bei 100, 125, 150 und 200 % und einmal im Ersatzfenster
(`UpdateLayeredWindow` scheitert absichtlich). Danach in `C:\Temp\ow-verify\out` mit Read ansehen und zeigen:
`overlay_alle_100.png`, `overlay_alle_200.png`, `overlay_alle_ersatz.png` (je links auf Weiß, rechts auf
Dunkel) und `overlay_kanten.png` (vierfach vergrößert, Kanten müssen weich auslaufen).

Erwartet: `OK: alle Zustände wie erwartet`, `exit=0`. Der Befehl prüft selbst, dass die Pille im Bild bleibt,
Klicks und Fokus ablehnt, nach der Zeitwarnung zur Aufnahme zurückkehrt und nach `hide()` verschwindet.
Fehlerfälle: `fehler_ueberlang` (zwei Zeilen, in der Mitte gekürzt, „erneut versuchen“ lesbar) und der
Durchlauf im Ersatzfenster.

Die Bilder sind das, was die Pille an Windows übergibt: Fenster mit Transparenz je Pixel lassen sich auf
dem unsichtbaren Desktop nicht abfotografieren. Nur das Ersatzfenster ist echt fotografiert.

## 6. Einstellungsfenster

```bash
cd /c/Temp/ow-verify && .venv/Scripts/python.exe .claude/skills/verify/verify_app.py einstellungen out; echo "exit=$?"
```

Dauert etwa 30 Sekunden. Öffnet das echte Fenster über den Tray-Eintrag, bedient es (Auswahllisten, Key, Verbindungstest,
Taste wählen, Speichern, Diktat in ein Feld, Esc) und fragt dabei nur einen Schein-Anbieter auf `127.0.0.1`. Keys landen in
einer Ablage im Arbeitsspeicher. Attrappen sind Mikrofon, Sprachmodell, Zwischenablage und Strg+V.

Erwartet: nur `[OK]`, zuletzt `OK: alle Fälle wie erwartet`, `exit=0`. Fehlerfälle: `Fehler steht in der Liste`,
`falscher Key wird abgelehnt`, `unlesbare settings.json wird gemeldet`. Bei `offene Liste hält die App nicht an` steht die
längste Wartezeit der Oberfläche, üblich sind etwa 35 ms.

Danach mit Read ansehen und zeigen, in `C:\Temp\ow-verify\out`: `einstellungen_*.png`, je Bereich eins, dazu
`einstellungen_glaettung_key_abgelehnt.png`, `einstellungen_adresse_rueckfrage.png` und
`einstellungen_aufnahmen_rueckfrage.png` (je drei Knöpfe neben dem Text),
`einstellungen_rueckfrage.png`, `einstellungen_datei_unlesbar.png` und je
Bereich `einstellungen_150_*.png` (Bildschirm mit 150 %). Dazu die Auswahllisten, `einstellungen_liste_*.png` und
`einstellungen_150_liste_*.png`: bündig am Feld, eine Umrandung um beides, nichts scheint durch. Zu OpenRouter
`einstellungen_openrouter*.png` und `einstellungen_150_openrouter*.png`: der Hinweis vor der ersten Nutzung, der Satz
unter dem Anbieter, die lange Liste ganz und gefiltert. Dazu `einstellungen_kostenlos_*.png` und
`einstellungen_150_kostenlos_*.png`: der Knopf „Nur kostenlose“ an und aus, mit Liste und Hinweisen. Auf
abgeschnittenen Text, Kontrast und Abstände achten.

## Geändert -> ausführen

| Geändert | Ausführen | Fehlerfall |
|---|---|---|
| `flow/recorder.py` | `test_recorder.py`, `test_pipeline.py` (Resampling), `diktat` | `stille`, `nur_angetippt`; `start` meldet Gerät 9999 in `out/app.log` und läuft weiter |
| `flow/transcriber.py` | `test_pipeline.py`, `diktat` | falscher Modellname |
| `flow/settings_window.py`, `flow/select_box.py` | `einstellungen` | falscher Key, kaputte Datei |
| `flow/providers.py`, `flow/secrets.py` | `einstellungen` | falscher Key |
| `flow/history.py` | `diktat`, `einstellungen` | `diktat --modell gibt-es-nicht` |
| `flow/file_mode.py` | `app.py --file` aus Schritt 3 | Datei fehlt, kein WAV |
| `flow/config.py`, `config.json` | `start`, `einstellungen`, dazu Block "Config" | kaputte Datei |
| `flow/overlay.py` | `overlay`, `diktat` | `fehler_ueberlang`, Ersatzfenster |
| `app.py` | `diktat`, `start`, `einstellungen`, `--file` | `diktat --modell gibt-es-nicht`, Zweitstart |
| `flow/hotkey.py` | `diktat` (Tasten aus `config.json` des Klons, leer = F8/F9), `einstellungen` | `nur_angetippt` |
| `flow/injector.py` | `diktat`, einmal mit `"paste_method": "type"` in der `config.json` des Klons | `stille`: nichts eingefügt, Zwischenablage unverändert |
| `flow/shortcuts.py` | Block "Verknüpfungen" | |
| `flow/tray.py` | `start` (nur: startet ohne Absturz), `einstellungen` | |
| `setup.bat`, `requirements.txt` | Schritt 1 bis 3 komplett neu | |

Config, kaputte Datei. Die App liest `config.json`, darüber `%APPDATA%\open-whisper\settings.json`, und
schreibt nur die zweite. Unlesbares schaltet Verlauf und Glättung aus, nie ein. Erwartet: erst zwei Meldungen
`... konnte nicht gelesen werden`, dann `True`; danach
`... ist kaputt`, `True`, und neben der neuen `settings.json` liegt die kaputte als `settings.kaputt-*.json`.

```bash
cd /c/Temp/ow-verify && mkdir -p out && export PYTHONIOENCODING=utf-8 APPDATA=C:/Temp/ow-verify/out/profil PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring
.venv/Scripts/python.exe -c "
import pathlib, flow.config as c
p = pathlib.Path('out/kaputt.json'); p.write_text('{kaputt')
c.data_dir().mkdir(parents=True, exist_ok=True); (c.data_dir() / 'settings.json').write_text('{kaputt')
print(c.load_config(p) == {**c.DEFAULTS, **c.PRIVATE})
print(c.save_settings({'max_seconds': 60}), *(f.name for f in c.data_dir().iterdir()))"
rm -r out/profil/open-whisper
```

Verknüpfungen, in ein Wegwerf-Profil statt auf den echten Desktop. Erwartet: `True True` und zwei
`.lnk` unter `out/heim`.

```bash
cd /c/Temp/ow-verify && H=C:/Temp/ow-verify/out/heim && mkdir -p "$H" &&
USERPROFILE="$H" APPDATA="$H/AppData" .venv/Scripts/python.exe -c "
from flow import shortcuts as s
print(s.create_desktop_shortcut(), s.create_startmenu_shortcut())" && find "$H" -name '*.lnk'
```

## 7. Aufräumen

Erst Bilder und Logs sichern, die gezeigt werden sollen. Dann:

```bash
cd / && rm -rf /c/Temp/ow-verify; rmdir /c/Temp 2>/dev/null; rm -f "$TEMP/diktat_test.wav"
powershell -NoProfile -Command '$w = New-Object -ComObject WScript.Shell
$l = Get-ChildItem "$env:USERPROFILE\Desktop\*.lnk", "$([Environment]::GetFolderPath("Programs"))\*.lnk" |
  Where-Object { $w.CreateShortcut($_.FullName).Arguments -like "*ow-verify*" }
$p = Get-CimInstance Win32_Process | Where-Object { $_.Name -like "python*" -and $_.CommandLine -like "*ow-verify*" }
"Verknüpfungen zum Klon: $(@($l).Count), Prozesse aus dem Klon: $(@($p).Count)"'
```

Erwartet: beide Zahlen 0. Sonst genau diese Verknüpfung oder PID entfernen, keine andere.

## Was dieser Ablauf nicht prüft

- echtes Mikrofon, Gerätewahl und Liveness-Probe in `Recorder.open`
- echtes Strg+V in fremde Programme: Zwischenablage und Tastendruck sind in `diktat` Attrappen, weil die
  Zwischenablage für die ganze Sitzung gilt
- ob Windows einen physischen Tastendruck an den Hook liefert: `diktat` setzt direkt dahinter an
- Tray-Icon und Menü, GPU/CUDA
- Einstellungsfenster auf dem sichtbaren Desktop: Titelleiste, Wechsel zwischen echten Bildschirmen, echte Keys und Anbieter
- Transparenz und Einblenden der Pille auf dem sichtbaren Desktop, echte Bildschirme mit 125 % und mehr,
  mehrere Bildschirme (die Skalierung ist in `overlay` nachgestellt)
- Erkennungsqualität: TTS spricht sauberer als ein Mensch, ein Satz ist keine Messung

Tk braucht eine angemeldete Windows-Sitzung. Sichtbar sein muss nichts; gesperrter Bildschirm, SSH und
Windows-Dienste sind nicht getestet. Ohne deutsche TTS-Stimme (Windows-Einstellungen, Sprache) liest
eine englische den Satz, dann scheitern die Kernwörter.
