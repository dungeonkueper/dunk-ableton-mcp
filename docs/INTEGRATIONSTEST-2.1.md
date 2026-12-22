# Integrationstest 2.1: Sidechain, Monitoring, Spurfarben, Warp-Marker, Groove

Für Remote Script 2.1.0+dunk.1. Bisher ist alles nur gegen ein nachgebautes Live getestet. Dieser Durchlauf prüft, ob das echte Live sich genauso verhält. Du gibst Claude den Prompt und vergleichst mit dem, was Live zeigt.

**Dauer:** etwa 30 bis 40 Minuten. Die Blöcke sind unabhängig. Bei Abweichungen bitte die Antwort des Tools kopieren.

## 0. Vorbereitung

- [ ] Alle Sets speichern, dann ein **neues, leeres Set** als `MCP-2.1-Test` anlegen.
- [ ] Live schließen und PR #10 installieren: `py "%USERPROFILE%\.dunk-ableton-mcp\install.py" --ref pr/10`
- [ ] Analyse-Pakete nachinstallieren, falls PR #8 noch nicht dabei ist: `uv sync --frozen --all-extras --directory "%USERPROFILE%\.dunk-ableton-mcp\current"`
- [ ] Live und Claude starten. *„Zeig mir die Remote-Script-Info.“* → `script_version` und `expected_version` sind `2.1.0+dunk.1`.
- [ ] Spuren anlegen: MIDI `UT SC Kick`, MIDI `CL Bass`, Audio `LY Mix`, Audio `LY Drums`, Audio `UT PRINT`, Audio `Gesang` und einen Return `B HALL`. Auf `CL Bass` und auf `B HALL` je einen **Compressor**, auf `CL Bass` dahinter einen **Glue Compressor**.

## 1. Sidechain-Quelle

| # | Prompt | Erwartet in Live | OK |
|---|---|---|---|
| 1.1 | *„Lies die Sidechain-Quellen vom Compressor auf CL Bass.“* | Alle Spuren stehen in der Liste. **Bitte notieren, wie Live sie nennt** (`UT SC Kick` oder `1-UT SC Kick`) | [ ] |
| 1.2 | *„Sidechain vom Compressor auf CL Bass: UT SC Kick, Post FX.“* | Sidechain-Bereich an, Audio From `UT SC Kick`, `Post FX` | [ ] |
| 1.3 | Strg+Z | Quelle, Abgriff und Schalter sind mit **einem** Schritt zurück | [ ] |
| 1.4 | *„Dasselbe für den Compressor auf dem Return B HALL.“* | wie 1.2 | [ ] |
| 1.5 | *„Setz die Sidechain-Quelle im Glue Compressor.“* | Klare Absage: geht nur von Hand | [ ] |
| 1.6 | *„Sidechain auf CL Bass: Spur Gibtsnicht.“* | Fehler mit der Liste der Quellen, in Live ändert sich nichts | [ ] |

## 2. Monitoring

| # | Prompt | Erwartet in Live | OK |
|---|---|---|---|
| 2.1 | *„Monitor auf UT PRINT aus.“* | Monitor steht auf Off | [ ] |
| 2.2 | *„Wieder auf Auto.“* | Auto | [ ] |
| 2.3 | Zwei Spuren von Hand gruppieren, dann *„Monitor der Gruppe aus.“* | Verständlicher Fehler, nichts ändert sich | [ ] |

## 3. Spurfarben

| # | Prompt | Erwartet in Live | OK |
|---|---|---|---|
| 3.1 | *„Zeig mir erst, welche Spuren du nach Präfix färben würdest.“* | Nur eine Liste, keine Farbe ändert sich | [ ] |
| 3.2 | *„Färbe die Spuren nach Präfix.“* | LY violett, CL blau, UT grau. `Gesang` und `B HALL` bleiben, wie sie sind | [ ] |
| 3.3 | Strg+Z | Alle alten Farben mit einem Schritt zurück | [ ] |
| 3.4 | *„Färbe Gesang orange.“* | orange | [ ] |

## 4. Flow-Autowarp

Dafür einen Flow-Song als WAV (Mix und Drums-Stem) in Slot 1 von `LY Mix` und `LY Drums` ziehen. Metronom an.

| # | Prompt | Erwartet in Live | OK |
|---|---|---|---|
| 4.1 | *„Lies die Warp-Marker von LY Mix.“* | Marker wie in Live. `length_s` ist die echte Länge der Datei (wichtig bei 48-kHz-Dateien im 44,1-kHz-Set) | [ ] |
| 4.2 | *„Autowarp für LY Mix, LY Drums bekommt dasselbe Raster.“* | Beide Clips: Marker auf der ersten Eins und auf dem letzten Schlag, gleiche BPM, Clip-Start auf 1.1.1 | [ ] |
| 4.3 | Beide Clips mit Metronom starten: Anfang, Mitte, letzte Takte | Klick sitzt überall, die Stems laufen zusammen | [ ] |
| 4.4 | Clip-Ende ansehen | Der Clip endet am Ende der Datei. BPM hinter dem letzten Marker notieren: `____` | [ ] |
| 4.5 | Strg+Z | Alte Marker und alter Bereich in beiden Clips mit einem Schritt zurück | [ ] |
| 4.6 | Warp bei LY Mix ausschalten, dann 4.2 wiederholen | Warp geht an, Ergebnis wie 4.2 | [ ] |
| 4.7 | *„Die Eins liegt einen Schlag später.“* | Raster rückt um einen Schlag, BPM bleibt | [ ] |
| 4.8 | Song in die Arrangement-Ansicht ziehen, Autowarp dort | Marker wie 4.2. **Bitte notieren:** Bleibt der Clip an seiner Stelle, stimmen Anfang und Länge? | [ ] |
| 4.9 | Aufnahme mit schwankendem Tempo (live gespielt) | Nichts wird geändert, das Tool nennt den Grund | [ ] |

## 5. Warp-Marker von Hand

| # | Prompt | Erwartet in Live | OK |
|---|---|---|---|
| 5.1 | *„Setz in LY Mix einen Marker auf Beat 64, 20 ms später als jetzt.“* | Ein Marker mehr, der Rest bleibt | [ ] |
| 5.2 | *„Nimm ihn wieder raus.“* | Marker weg | [ ] |
| 5.3 | *„Setz zwei Marker im Abstand von 100 Beats auf 1 und 2 Sekunden.“* | Fehler (über 999 BPM), nichts ändert sich | [ ] |

## 6. Groove

| # | Prompt / Aktion | Erwartet in Live | OK |
|---|---|---|---|
| 6.1 | Rechtsklick auf den Drums-Clip → Extract Groove(s). *„Welche Grooves gibt es?“* | Name wie im Groove Pool | [ ] |
| 6.2 | MIDI-Clip auf CL Bass anlegen. *„Leg den Groove auf den Clip.“* | Clip-Ansicht zeigt den Groove, das Timing ändert sich hörbar | [ ] |
| 6.3 | Strg+Z | Clip ist wieder ohne Groove | [ ] |

## Danach

- [ ] Zurück zum vorherigen Stand (die Tools aus PR #5 und #6 sind in PR #10 nicht dabei): Live schließen, dann `py "%USERPROFILE%\.dunk-ableton-mcp\install.py" --rollback`

## Befunde

| Schritt | Antwort des Tools | Was Live zeigt |
|---|---|---|
| | | |
