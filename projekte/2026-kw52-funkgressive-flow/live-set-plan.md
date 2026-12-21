# Live-Set-Plan: Funkgressive Flow

**Projekt:** Claudewig van Beathoven vs. dungeonkueper vs. Lyria (Google Flow Music), KW 52/2026
**Genre:** Funky Progressive House mit leichtem Psyprog-Einschlag
**Plattform:** Ableton Live 12 Suite, stabiler Zweig (Stand 21.12.2026: 12.4.17), Windows-Rechner mit dunk-ableton-mcp
**Status:** Entwurf, geschrieben ohne Zugriff auf den Rechner. „MCP“ heißt: Claude kann es später über ableton-mcp bauen. „Manuell“ heißt: in Live von Hand.

## Kurzfassung

- Ein Set, drei Quellen, getrennt durch Präfix und Farbe: `LY` (Lyria/Flow), `CL` (Claude über ableton-mcp), `DK` (dungeonkueper).
- Flow-Material läuft immer durch dieselbe Pipeline: **INBOX** (Import, Analyse, Warp, Stems) → **WERKBANK** (Verwertungsspuren mit fertigen Ketten) → Drucken → **Rollen-Gruppen** (DRUMS, BASS, MUSIC, VOX, FX).
- Utility-Spuren: Ghost-Kick als Sidechain-Quelle, RESAMPLE, PRINT (post Mixer), eine Roundtrip-Spur zurück nach Flow, Referenzspuren und Messgeräte auf dem Master.
- Hausregel für den Bass: Unter 120 Hz spielt nur, was wir selbst bauen (Kick und CL/DK-Bass). Der Flow-Bass liefert Noten (Audio → MIDI), nicht den Sub.
- Stem-Separation, Bounce, Audio → MIDI, Groove-Extraktion, Gruppen und Sidechain-Quellen bleiben manuell. Spuren, Geräte, Routing, Import, Warp-Modus, Locators und MIDI kann das MCP.

```mermaid
flowchart LR
  F["Flow Music / Lyria 4"] -->|"WAV, Stems, Solo-Takes"| I["00 INBOX<br/>Analyse · Warp · Stems"]
  I --> W["10 WERKBANK<br/>Tops · Bass-Ref · Harmony · Vox · Slicer · Texture"]
  W -->|"Ctrl+B · PRINT · RESAMPLE"| R["Rollen-Gruppen<br/>DRUMS · BASS · MUSIC · VOX · FX"]
  W -->|"Audio → MIDI"| C["CL-Spuren<br/>Claude schreibt Noten um"]
  C --> R
  R --> M["Master"]
  R -->|"UT → FLOW"| F
```

## 1. Eckdaten

| | |
|---|---|
| Tempo | 126 BPM, 4/4 (gleicher Wert wie in den Flow-Prompts) |
| Tonart | A-Moll mit dorischer Färbung, Vamp Am9 – D9. Set-Skala: A Dorian. Für Psy-Spannung im Tension-Teil gezielt die phrygische b2 (Bb) |
| Phrasen | 8 und 16 Takte, Abschnitte in 32er-Blöcken |
| Audio | 48 kHz / 24 bit, weil Lyria 4 in 48 kHz rendert (Live: Settings → Audio → Sample Rate 48000) |
| Flow-Downloads | WAV (MP3/M4A nur zum Vorhören). Dazu „Get stems“ (Drums, Bass, Vocals, Other, song-lang und ab Takt 1 deckungsgleich) und Solo-Instrument-Takes (ca. 32 Takte, Start auf der Eins) |
| Länge | ca. 8 Minuten (256 Takte = 8:08 bei 126 BPM) |
| Projektordner | `<Projektordner>\Funkgressive Flow Project\` mit `Samples\Flow\…` (siehe 5.1). Audio kommt nicht ins Repo |

## 2. Set-Architektur auf einen Blick

```
00 INBOX                Gruppe  → Master       Sichtung, im fertigen Mix deaktiviert
   UT Flow RAW          Audio                  Import, Analyse, Warp, Quelle für Stem-Split
   LY <Song> Stems      Gruppe                 Flow-Stems oder Live-Stem-Separation
10 WERKBANK             Gruppe  → Master       nur zum Verwerten, danach deaktivieren
   LY Tops-Maker        Audio                  Drums/Perc → Tops ohne Kick, Groove-Spender
   LY Bass-Ref          Audio                  Bass → Noten-Quelle (Audio → MIDI), kein Sub
   LY Harmony-Mine      Audio                  Other, Rhodes, Gitarre, Pads → Stabs, Loops, Akkorde
   LY Vox-Lane          Audio                  Vocals → Phrasen, Hooks, Throws
   LY Vox-Chop          MIDI                   Simpler (Slice) aus Vocal-Phrasen
   LY Slicer            MIDI                   Slice to New MIDI Track → Claude sequenziert neu
   LY Texture-Lab       Audio                  Spectral, Grain, Roar → Atmos, Riser, Psy-FX
   LY Granular          MIDI                   Granulator III mit Flow-Ausschnitten
20 DRUMS                Gruppe                 Kick, Clap, Hats, Perc (CL/DK) + LY Tops
30 BASS                 Gruppe                 CL Rolling Bass, DK Funk Bass, LY Bass-Layer (≥ 120 Hz)
40 MUSIC                Gruppe                 Chords/Stabs, Pad, Acid, Lead + LY Loops
50 VOX                  Gruppe                 LY Vox (Phrasen, Chops), Vox-FX
60 FX                   Gruppe                 Riser, Downer, Impacts, Sweeps
UT SC Kick              MIDI    → Sends Only   Ghost-Kick, nur Sidechain-Quelle
UT RESAMPLE             Audio   In: Resampling, Monitor Off
UT PRINT                Audio   In: <Quelle> · Post Mixer, Monitor Off
UT → FLOW               Audio   In: <Quelle>, Monitor Off (Audio-Referenzen für Lyria 4)
UT REF 1 / UT REF 2     Audio   → Ext. Out 1/2 (an der Master-Kette vorbei)
ZZ ARCHIV               Gruppe  deaktiviert: Originale, verworfene Varianten
Returns                 A ROOM · B HALL · C DLY 3/16 · D PSY-THROW · E PARALLEL
Master                  Glue Compressor → Limiter → Utility (Mono-Check) → Spectrum → MixEars
```

### Präfixe und Farben

| Präfix | Quelle | Farbe |
|---|---|---|
| `LY` | Lyria / Flow Music: Audio, Stems, Takes und alles direkt daraus Gedruckte | Violett |
| `CL` | Claudewig van Beathoven: von Claude über ableton-mcp geschrieben (MIDI, Sound-Design) | Blau |
| `DK` | dungeonkueper: von Hand eingespielt oder gebaut | Orange |
| `UT` | Utility: Analyse, Sidechain, Print, Referenz | Grau |

Das Präfix zeigt, wer eine Spur zuletzt maßgeblich gestaltet hat. Die Herkunft steht im Clip-Namen und im [Flow-Log](flow-log.md), z. B. eine Bassline, die per Audio → MIDI aus einem Flow-Stem kommt und von Claude umgeschrieben wurde: Spur `CL Rolling Bass`, Clip `aus LY B3 bass T33-48`.

## 3. Die Utility-Spuren

| Spur | Typ | Input → Output | Kernaufgabe | Stufe |
|---|---|---|---|---|
| UT Flow RAW | Audio | Import → INBOX | Flow-Songs sichten, analysieren, warpen | Pflicht |
| LY Tops-Maker | Audio | → WERKBANK | Flow-Drums ohne Kick als Tops, Groove-Spender | Pflicht |
| LY Bass-Ref | Audio | → WERKBANK | Bass-Noten gewinnen (Audio → MIDI) | Pflicht |
| LY Harmony-Mine | Audio | → WERKBANK | Stabs, Loops, Akkorde aus Other und Takes | Pflicht |
| LY Vox-Lane | Audio | → WERKBANK | Vocal-Phrasen und Hooks | Pflicht |
| LY Vox-Chop | MIDI | → WERKBANK | Funky Chops aus Vocals | Optional |
| LY Slicer | MIDI | → WERKBANK | Flow-Phrasen neu sequenzieren (Claude remixt Lyria) | Optional |
| LY Texture-Lab | Audio | → WERKBANK | Psy-Atmos, Riser, Impacts | Optional |
| LY Granular | MIDI | → WERKBANK | Flächen und Drones aus Flow-Ausschnitten | Optional |
| UT SC Kick | MIDI | → Sends Only | Sidechain-Quelle für das Pumpen | Pflicht |
| UT RESAMPLE | Audio | Resampling → (Monitor Off) | Jams und FX-Würfe aufnehmen | Pflicht |
| UT PRINT | Audio | Quelle Post Mixer → (Monitor Off) | Drucken mit Fader, Pan, Sends | Pflicht |
| UT → FLOW | Audio | Quelle → (Monitor Off) | Eigenes Material als Audio-Referenz für Flow | Experiment |
| UT REF 1/2 | Audio | Datei → Ext. Out 1/2 | Referenz-A/B, Zielkurve für MixEars | Optional |
| ZZ ARCHIV | Gruppe | deaktiviert | Originale und Varianten aufheben | Optional |

### 3.1 UT Flow RAW (INBOX)

- **Kette:** Utility (Gain −9 dB als Startwert, Flow-Material ist vermutlich laut gemastert) → Spectrum → Tuner.
- **Zweck:** Der komplette Flow-Song als WAV, darunter die vier Stems ab Takt 1. Hier wird gehört, gewarpt (siehe 5.2) und markiert: brauchbare Stellen bekommen Clip-Namen mit Taktangabe.
- **MCP:** `analyze_audio_file` (Tempo, Tonart, Lautheit), `create_arrangement_clip(path=…)` oder `create_audio_clip` (Session-Slot), `set_clip_properties` (warping, warp_mode, gain).

### 3.2 Stems: Flow oder Live

- **Flow „Get stems“** liefert Drums, Bass, Vocals, Other ohne Extra-Credits, song-lang und deckungsgleich. Erste Wahl, weil sie nichts kosten und schon ausgerichtet sind.
- **Live-Stem-Separation** (Suite, ab 12.3: Vocals, Drums, Bass, Others; Modus High Quality oder High Speed). Live legt die Stems in eine neue Gruppe und schaltet den Quell-Clip stumm. Seit 12.4 geht das auch nur für eine Zeitauswahl, und zwei oder drei Stems lassen sich zu einer Spur zusammenführen. Nehmen, wenn in einem Flow-Stem zu viel von anderen Instrumenten mitklingt, wenn nur ein Abschnitt gebraucht wird oder wenn Kombinationen helfen (Drums + Bass als „Groove“, Vocals + Other als „Musik ohne Drums“).
- **Driftendes Tempo:** Erst den Full-Mix warpen, mit Ctrl+J zu einer festen 126-BPM-Datei konsolidieren, dann in Live separieren. Dann liegen die Stems sofort im Raster, und niemand muss fünf Clips einzeln warpen.
- **Artefakte:** Stems, die aus KI-Musik getrennt werden, klingen oft wässrig oder phasig. Verstecken mit Raum, Filter und Sättigung, oder bewusst als Psy-Textur ins Texture-Lab schicken.
- **Solo-Instrument-Takes** aus Flow (Gitarre, Bass, Perc, Rhodes, Acid-Lead, Pads, Vocals) sind sauberer als jeder Stem. Wenn es einen Take gibt, ihn dem Stem vorziehen.

### 3.3 WERKBANK: Verwertungsspuren

| Spur | Quelle | Kette (Live-Geräte) | Ergebnis → Ziel |
|---|---|---|---|
| LY Tops-Maker | Drums-Stem, Perc-Take | Utility (Trim) → EQ Eight (Low Cut 150 Hz, 48 dB/Okt.) → Gate (Separations-Reste) → Drum Buss (Transients +, Crunch aus) → Compressor (Sidechain: UT SC Kick, 1–3 dB) | Tops- und Perc-Loops → DRUMS. Dazu Rechtsklick auf den Clip → Extract Groove(s): Der Flow-Groove landet im Groove Pool und gibt CL/DK-Drums den Funk |
| LY Bass-Ref | Bass-Stem, Bass-Take | Utility → Tuner → EQ Eight | Convert Melody to New MIDI Track → CL-Bass. Audio höchstens als Layer ab 120 Hz (Saturator) in BASS |
| LY Harmony-Mine | Other-Stem, Rhodes-, Gitarren-, Pad-Takes | Utility → EQ Eight (Low Cut 200 Hz) → Auto Filter (DJ-Filter für Builds) → Compressor (Sidechain: UT SC Kick, sichtbares Pumpen) | 1–4-Takt-Stabs und Loops → MUSIC. Convert Harmony to New MIDI Track → CL Chords (Voicings auf Am9/D9) |
| LY Vox-Lane | Vocals-Stem, Vocal-Takes | Utility → EQ Eight (Low Cut 120 Hz) → Auto Shift (Tonhöhe, Harmonien) → Compressor → Sends C/D | Phrasen und Hooks → VOX |
| LY Vox-Chop | Vocal-Phrasen | Simpler im Slice-Modus (nach Transienten) → Auto Filter | Funky Chops → VOX |
| LY Slicer | beliebige 4–8-Takt-Phrase | Drum Rack aus „Slice to New MIDI Track“ (1/16 oder Transienten) | Claude schreibt neue Slice-Pattern (`add_notes_to_clip`): Lyria-Phrasen neu zusammengesetzt |
| LY Texture-Lab | beliebiges LY-Material, gern Artefakte und der Acid-Lead-Take | Spectral Time (Freeze) → Grain Delay → Spectral Resonator (A Dorian) → Roar → Auto Filter (Comb/Vowel) → Hybrid Reverb | Atmos, Riser, Downer, Impacts → FX |
| LY Granular | Flow-Ausschnitte | Granulator III (Max for Live) → Auto Filter → Hybrid Reverb | Flächen, Drones, Swells → MUSIC oder FX |

**Ablauf je Lane:** Clip hineinziehen, Loop oder Region wählen, Kette justieren, bei Bedarf automatisieren, dann drucken: Ctrl+B (Bounce to New Track) für das reine Signal, UT PRINT, wenn Fader, Pan oder Sends mit sollen, UT RESAMPLE für gespielte Jams. Ergebnisspur in die Rollen-Gruppe ziehen, den Lane-Clip ins ARCHIV. Bounce läuft in Live vor dem Mixer: Fader, Pan und Sends fehlen im Ergebnis.

**Zuordnung der Flow-Prompts** (Nummern aus dem Prompt-Doc der Flow-Recherche):

| Prompt | Inhalt | Lane | Ziel |
|---|---|---|---|
| A1 | Gitarre (Solo-Take) | LY Harmony-Mine | MUSIC: Funk-Licks, Stabs |
| A2 | Perc ohne Kick | LY Tops-Maker (Low Cut 100 Hz reicht) | DRUMS, Groove Pool |
| A3 | Rhodes | LY Harmony-Mine | MUSIC, Akkorde → CL Chords |
| A4 | Acid-Line mit Bb (b2) | LY Texture-Lab oder direkt MUSIC | Tension und Peak |
| A5 | Wortlose Vocals | LY Vox-Lane, LY Vox-Chop | VOX |
| B1 | Referenz-Jam mit Stems | UT Flow RAW und Stem-Gruppe | alle Lanes, Groove-Vorlage |
| B2 | Funk-Bass | LY Bass-Ref | Noten → DK/CL Funk Bass |
| B3 | Rolling-Psy-Bass | LY Bass-Ref | Noten → CL Rolling Bass |
| B4 | Pads | LY Harmony-Mine, LY Granular | MUSIC, Breakdown |

**MIDI-Ableger:** Convert Melody/Harmony/Drums to New MIDI Track bleibt manuell. Danach liest Claude die Noten (`get_notes`), testet Änderungen ohne Schreibzugriff (`preview_midi_transform`: Skala, Quantisierung, Swing, Humanize) und schreibt sie zurück (`modify_notes`). Die Spur bekommt das Präfix `CL`.

### 3.4 UT SC Kick (Ghost-Kick)

- **Aufbau:** MIDI-Spur mit Operator (Sinus, Decay ca. 60 ms) oder einem kurzen Kick in Simpler. Session-Clips „4/4“, „Halbe“ und „aus“. Output **Sends Only**, alle Sends auf −inf: Die Spur ist unhörbar.
- **Sidechain-Ziele** (Abgriff Post FX): Compressor auf LY Harmony-Mine, LY Tops-Maker (leicht), Pads in MUSIC, VOX und Return B HALL. Auf Flow-Loops mit eigenem Low End stattdessen Multiband Dynamics mit externem Sidechain: Nur das untere Band duckt, die Mitten des Flow-Materials bleiben stehen, unsere Kick kommt durch.
- **Warum nicht die echte Kick:** Das Pumpen läuft im Breakdown weiter, und Kick-Sound oder Layer können sich ändern, ohne das Sidechain-Verhalten zu verschieben.
- **MCP-taugliche Alternative ohne Sidechain-Routing:** Auto Pan-Tremolo (ab 12.3) im Tremolo-Modus, synchron auf 1/4. Claude kann sie per `insert_device` und Parametern komplett setzen.
- **MCP:** Spur anlegen, Operator per `insert_device`, Noten per `add_notes_to_clip`, Output per `set_track_routing` („Sends Only“). **Manuell:** die Sidechain-Quelle in jedem Kompressor.

### 3.5 UT RESAMPLE

- Audio, Input **Resampling** (die Master-Summe), Monitor **Off** (sonst Rückkopplung), bei Bedarf scharf.
- Für Session-Jams, Filterfahrten über Flow-Loops und FX-Würfe. Die Aufnahme geht zurück in die WERKBANK oder nach FX.
- Auf Windows entfällt `record_audio` des MCP (nur macOS mit BlackHole). Aufnahmen landen über diese Spur im Projektordner unter `Samples\Recorded` und können mit `analyze_audio_file` geprüft werden.
- **MCP:** `set_track_routing` (input_type „Resampling“), Scharfschalten per `set_track_mixer` (arm). **Manuell:** Monitor Off.

### 3.6 UT PRINT

- Audio, Input: die Quellspur oder -gruppe, Abgriff **Post Mixer**, Monitor Off.
- Für alles, was mit Fader-, Pan- oder Send-Automation gedruckt werden soll (Bounce kann das nicht). Der Name zeigt die Quelle, z. B. `UT PRINT ← LY Harmony`.
- **MCP:** `set_track_routing` in zwei Schritten: erst input_type (Spurname), Routing neu lesen, dann input_channel „Post Mixer“. Das Tool verlangt diese Reihenfolge.

### 3.7 UT → FLOW (Roundtrip)

- Audio, Input: DRUMS und BASS (Groove), ein Lead oder der Master. Monitor Off.
- 8–16 Takte eigenes Material drucken und in Flow als Audio-Referenz hochladen. Lyria 4 nimmt Drum-Loops, Riffs und gesummte Melodien als Referenz. Flow generiert dann auf unserem Groove in 126 BPM und A-Moll, das Ergebnis geht zurück in die INBOX. Das ist der eigentliche „vs“-Loop zwischen Claude, dungeonkueper und Lyria.
- Export: Spur als Clip konsolidieren oder File → Export Audio/Video nur mit dieser Spur, WAV 48 kHz/24 bit. Dateiname `CL-DK_<inhalt>_126_Am_<takte>.wav`.
- Eine gesummte Melodie nimmt Flow direkt per Mikrofon auf („Hum to instrument“), dafür braucht es keine Live-Spur.

### 3.8 UT REF 1 / UT REF 2

- Audio, Output **Ext. Out 1/2**, also dieselben Ausgänge wie der Master, aber an der Master-Kette vorbei. Utility zum Angleichen der Lautheit, Spectrum. Abhören per Solo.
- Je eine Referenz für Funky Prog und für Psyprog (Auswahl: dungeonkueper).
- **MCP:** `set_track_routing` (output „Ext. Out“). Aus der Referenzdatei per `save_reference_profile` eine Zielkurve bauen, dann `compare_to_reference` oder `get_mix_analysis(target=…)` gegen unseren Mix (Mix-Ears-Tools aus dem Branch `mix-ears`, siehe 8).

### 3.9 Master: Schutz und Messen

Glue Compressor (2:1, Attack 10–30 ms, Release Auto, höchstens 2 dB Gain Reduction) → Limiter (nur Schutz, Ceiling −1 dB) → Utility „MONO-CHECK“ (Width 0 %, normalerweise aus) → Spectrum → MixEars (Max for Live, misst nur). Optional ein externes LUFS-Meter.

### 3.10 ZZ ARCHIV

Deaktivierte Gruppe für RAW-Originale nach dem Verwerten, alternative Stems und Takes, verworfene Varianten. Deaktivierte Spuren kosten keine CPU, das Material bleibt im Set auffindbar.

## 4. Returns

| Return | Kette | Einsatz |
|---|---|---|
| A ROOM | Reverb (0,8–1,2 s, Hi Cut 8 kHz) | Gemeinsamer Raum: Alle LY-Spuren bekommen etwas Send, das verklebt Flow-Material mit unserem. Dazu Perc |
| B HALL | Hybrid Reverb (3–6 s, Predelay 30 ms) → EQ Eight (Low Cut 250 Hz) → Compressor (Sidechain: UT SC Kick) | Pads, Vox, Breakdown, pumpende Hallfahne |
| C DLY 3/16 | Delay (Ping-Pong 3/16, Feedback ca. 35 %, Filter 300 Hz – 5 kHz, LFO leicht) | Psy-typische punktierte Echos auf Stabs, Acid, Vox |
| D PSY-THROW | Echo (1/8 punktiert, hohes Feedback) → Phaser-Flanger → Auto Filter (LFO) → Roar (dezent) | Automatisierte Send-Würfe auf Vox-Chops, Acid, LY-Phrasen |
| E PARALLEL | Drum Buss → Glue Compressor (hart) | Parallelkompression für DRUMS |

## 5. Flow-Pipeline: vom Download in den Mix

### 5.1 Ablage und Namen

```
<Projektordner>\Funkgressive Flow Project\
  Funkgressive Flow.als
  Samples\Flow\
    FGP_A3_rhodes_126_Am_t1.wav
    FGP_B1_full_126_Am_t2.wav
    FGP_B1_drums_126_Am_t2.wav        (ebenso bass, vocals, other)
```

- Dateien: `FGP_<Nr>_<part>_126_Am_t<take>.wav`, wie im Prompt-Doc der Flow-Recherche. `<Nr>` ist die Prompt-Nummer (A1–A5 Solo-Takes, B1–B4 Jam, Bässe, Pads), `t<take>` die Generierung.
- Clips in Live: `LY <Nr> <part> T<von>-<bis>`, z. B. `LY A3 rhodes T1-32`
- Jede Datei, die ins Set kommt, bekommt eine Zeile im [Flow-Log](flow-log.md).
- Weil die Dateien im Projektordner liegen, bleibt das Set ohne „Collect All and Save“ vollständig.

### 5.2 Import, Analyse, Warp

1. **Analysieren vor dem Import:** `analyze_audio_file` auf zwei bis drei Ausschnitte des Full-Mix (Anfang, Mitte, Ende). Das Tool erlaubt höchstens 6 Mio. Samples über alle Kanäle, bei Stereo und 48 kHz also ca. 60 s pro Aufruf. Unterscheidet sich das Tempo zwischen den Ausschnitten, driftet der Song.
2. **Importieren:** Full-Mix auf UT Flow RAW, Stems und Takes auf eigene Spuren darunter, alles ab Takt 1.
3. **Warpen** (manuell, das MCP kann Warp-Marker nur lesen):
   - Konstantes Tempo: Marker auf die erste Eins, Rechtsklick → Warp From Here (Straight), Seg. BPM auf den gemessenen Wert. Bei allen Stems identisch einstellen.
   - Driftendes Tempo: Full-Mix mit Markern alle 8–16 Takte warpen, mit Ctrl+J konsolidieren, dann in Live separieren (siehe 3.2).
   - Kontrolle: Metronom an und bei Takt 1, 33, 65 … hören, ob die Eins sitzt. `check_arrangement_sync` prüft Raster, Lücken und Überlappungen der Clips.
4. **Warp-Modus** (`set_clip_properties(warp_mode=…)`):

   | Material | Modus | Einstellungen |
   |---|---|---|
   | Full-Mix | Complex Pro | Formants 100, Envelope 128 |
   | Drums, Perc | Beats | Preserve Transients, Loop Off |
   | Bass | Tones | kleine Grain Size (ca. 30) |
   | Vocals | Complex Pro | Formants 100, wichtig beim Transponieren |
   | Other, Pads, Rhodes | Complex oder Texture | Texture für Flächen |
   | FX, Riser | Re-Pitch | bewusst: Tonhöhe folgt dem Tempo |

5. **Tonart:** Abweichungen von ein bis zwei Halbtönen per Clip-Transpose angleichen (Complex Pro). Bei mehr lieber neu prompten.
6. **Gain:** Clip-Gain oder Utility −6 bis −12 dB, Spitzen pro Spur um −6 dBFS.
7. **CPU:** Complex Pro auf vielen Spuren ist teuer. Nach dem Verwerten Bounce Track in Place oder deaktivieren.

### 5.3 Hausregeln für Flow-Material

1. Originale nie destruktiv bearbeiten, immer WAV.
2. Warpen ist Pflicht, weil Flow die BPM nicht garantiert.
3. Unter 120 Hz nur Kick und CL/DK-Bass. LY-Spuren bekommen Low Cut ab 100–150 Hz und Utility Bass Mono (120 Hz).
4. LY-Pads, -Stabs und -Vox pumpen über UT SC Kick mit.
5. Alle LY-Spuren schicken etwas auf A ROOM, damit alles in einem Raum steht.
6. Separations-Artefakte verstecken oder bewusst als Psy-Textur nutzen.
7. Früh drucken, Lanes danach deaktivieren.
8. Jede verwendete Datei steht im Flow-Log.
9. A/B „mit und ohne Lyria“: Claude kann alle Spuren mit Präfix `LY` per `set_track_mixer` muten und wieder einschalten.

## 6. Session und Arrangement

**Session:** Szenen INTRO · GROOVE A · TENSION · BREAK · BUILD · PEAK · GROOVE B · OUTRO, ohne Szenen-Tempo. Die Slots der WERKBANK- und Rollen-Spuren sind der Kandidaten-Pool: pro Slot eine Flow-Variante, benannt nach Prompt-Nummer und Takten. Jams werden per Arrangement-Record oder über UT RESAMPLE festgehalten.

**Arrangement** (Locators, Vorschlag zum Anpassen nach den ersten Flow-Ergebnissen):

| Takt | Abschnitt | Länge | Rolle des Flow-Materials |
|---|---|---|---|
| 1 | Intro (DJ-freundlich) | 32 | LY Tops und Perc auf unserer Kick |
| 33 | Groove A | 32 | Bass kommt, LY Harmony-Loop gefiltert |
| 65 | Tension | 32 | CL Rolling Bass (Psy, 16tel), Acid, LY Texture, b2-Spannung |
| 97 | Breakdown | 32 | LY Vox-Phrase, Pads, HALL |
| 129 | Build | 16 | Riser aus dem Texture-Lab, Snare-Roll, Auto-Filter-Fahrt |
| 145 | Peak | 64 | alles, LY Vox-Chops, PSY-THROW-Würfe |
| 209 | Groove B / Outro | 48 | Abbau, DJ-Outro |
| 257 | Ende | | |

**MCP:** `create_locator` pro Zeile (Zeit in Beats: Takt n = (n − 1) × 4), Szenennamen per `set_scene_properties`.

## 7. Umsetzung mit ableton-mcp, wenn der Rechner dazukommt

1. **Manuell vorab:** Live 12.4.x Suite, 48 kHz, neues Set im Projektordner speichern, AbletonMCP als Control Surface wählen, `get_remote_script_info` prüfen. Löschen bleibt in der Safety-Konfiguration aus, der Aufbau braucht es nicht.
2. **MCP, Grundgerüst:** `set_song_settings` (Tempo 126, 4/4), `set_scale` (A, Dorian), Spuren in der Reihenfolge aus Abschnitt 2 mit `edit_structure` (create_track mit kind und name) oder `create_audio_track`/`create_midi_track` und `set_track_name`, fünf Returns mit `create_return_track`, Locators, Szenen.
3. **Manuell:** Gruppen bilden (Spuren markieren, Ctrl+G), Farben nach Präfix, Monitor Off für RESAMPLE, PRINT und → FLOW.
4. **MCP, Geräte:** native Geräte per `insert_device` (ab Live 12.3) nach den Ketten oben, Werte per `set_device_parameters_by_name` mit echten Einheiten („-9 dB“, „150 Hz“). Max-for-Live-Geräte (Granulator III, MixEars) über `search_browser` und `load_instrument_or_effect`.
5. **MCP, Routing:** `get_track_routing` und `set_track_routing` für RESAMPLE, PRINT, UT SC Kick und REF (Typ und Kanal in getrennten Aufrufen).
6. **Manuell:** Sidechain-Quellen in Compressor, Glue Compressor und Multiband Dynamics auf UT SC Kick (Post FX).
7. **Manuell:** als Vorlage sichern (File → Save Live Set As Template), dann der erste Flow-Durchlauf nach Abschnitt 5.

Spurindizes verschieben sich durch Gruppen. Claude löst die Namen deshalb vor jedem Schreibzugriff frisch über `get_tracks_overview` oder `get_structure` auf. Die Namen aus Abschnitt 2 sind die stabile Referenz.

### Was das MCP abdeckt

| Aufgabe | MCP | Manuell |
|---|---|---|
| Tempo, Takt, Skala | `set_song_settings`, `set_scale` | |
| Spuren, Returns, Namen | `edit_structure`, `create_*_track`, `create_return_track`, `set_track_name` | Gruppen, Farben |
| Geräte und Werte | `insert_device`, `set_device_parameters_by_name`, `get_device_chain` | |
| Routing | `set_track_routing` (Input, Output, Kanäle) | Monitoring, Sidechain-Quellen |
| Flow-Import | `analyze_audio_file`, `create_audio_clip`, `create_arrangement_clip` | Warp-Marker |
| Clip-Einstellungen | `set_clip_properties` (Warp-Modus, Gain, Pitch, Loop) | |
| Stems, Bounce, Audio → MIDI, Groove-Extraktion, Slicing | | alles manuell |
| MIDI-Nacharbeit | `get_notes`, `preview_midi_transform`, `modify_notes`, `add_notes_to_clip` | |
| Mischen und Messen | `set_track_mixer`, `set_send`, Mix-Ears-Tools | |
| Struktur | `create_locator`, `set_scene_properties` | |

### Lücken im MCP (Kandidaten für den Fork)

1. **Sidechain-Quelle setzen:** Die Live-API hat `CompressorDevice.input_routing_type` und `input_routing_channel`, für andere Geräte `DeviceIO`. Die Safety-Kategorie `routing` nennt `set_device_routing` schon, implementiert ist es noch nicht.
2. **Monitoring setzen:** `set_track_monitoring` steht ebenfalls schon in der Safety-Liste, die Konstanten (`MONITORING_STATES`) sind im Remote Script vorhanden.
3. **Spurfarben** für das Präfix-Schema.
4. **Warp-Marker schreiben:** Die Live-API hat `Clip.add_warp_marker`, `move_warp_marker` und `remove_warp_marker`. Damit ginge ein „Flow-Autowarp“: Tempo aus `analyze_audio_file`, erste Eins finden, Marker straight setzen.
5. **Groove zuweisen:** `Clip.groove` (ab Live 11) und `GroovePool`, um einen extrahierten Flow-Groove auf Claudes MIDI-Clips zu legen.

In der Live-API-Dokumentation nicht zu finden: Stem-Separation, Bounce, Audio → MIDI, Groove-Extraktion und das Anlegen von Gruppen. Das bleibt Handarbeit.

## 8. Rechner und Werkzeuge

- **Windows:** Tastenkürzel mit Ctrl. `record_audio` (macOS) entfällt, dafür UT RESAMPLE.
- **Flow-Spaces-Plugins** (VST3/AU als .fmx) laufen nur auf macOS, auf diesem Rechner also nicht.
- **Mix-Ears** (`get_mix_analysis`, `get_masking_report`, `compare_to_reference`, `save_reference_profile`) stammt aus dem Branch `mix-ears` und braucht das Max-for-Live-Gerät MixEars. Noch experimentell. Beim ersten Verbinden mit `get_mix_feed_status` prüfen, ob es läuft. Für Maskierungs-Checks MixEars zusätzlich auf Kick, CL-Bass, LY Bass-Layer und LY Harmony legen.
- **Weitere Helfer aus Live 12.x:** Device A/B-Vergleich (Taste P, ab 12.3) für Kettenvarianten, Paste Bounced Audio (ab 12.3) in Take-Lanes, Splice-Suche „Search with Sound“ (ab 12.3) mit einem Flow-Loop als Anfrage.

## 9. Offen

- Referenztracks auswählen (dungeonkueper).
- Arrangement-Längen nach den ersten Flow-Ergebnissen anpassen.
- Feature-Kandidaten aus Abschnitt 7 bei Bedarf als eigene PRs angehen.
- Nutzungsrechte und Kennzeichnung: Alle Flow-Ausgaben tragen ein SynthID-Wasserzeichen. Die Bedingungen klärt die Flow-Recherche.

## Quellen

- [Ableton Live 12 Release Notes](https://www.ableton.com/en/release-notes/live-12/): 12.2 (Bounce to New Track, Auto Filter), 12.3 (Stem Separation, Bounce Group, Paste Bounced Audio, Auto Pan-Tremolo, Device A/B, Splice), 12.4 (Stem Separation für Zeitauswahl und zusammengeführte Stems), 12.4.17 vom 10.12.2026
- [Live 12.1 ist da](https://www.ableton.com/en/blog/live-121-is-out-now/): Auto Shift, Drum Sampler
- [Introducing Lyria 4 in Google Flow Music](https://blog.google/innovation-and-ai/models-and-research/google-labs/introducing-lyria-4/) (15.12.2026): Audio-Referenzen, Stems, Songs bis 5 Minuten, SynthID
- [Google Flow Music Hilfe: Songs erstellen und verwalten](https://support.google.com/flow/answer/17084348?hl=en)
- Live Object Model: [CompressorDevice](https://docs.cycling74.com/apiref/lom/compressordevice/), [DeviceIO](https://docs.cycling74.com/apiref/lom/deviceio/), [Clip](https://docs.cycling74.com/apiref/lom/clip/)
- Flow-Eckdaten (Get stems, Solo-Takes, 48 kHz, Spaces nur macOS): Flow-Recherche dieses Projekts
