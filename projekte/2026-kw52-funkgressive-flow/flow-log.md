# Flow-Log: Funkgressive Flow

Jede Datei aus Google Flow Music, die ins Set kommt, bekommt hier eine Zeile. So bleibt nachvollziehbar, welcher Anteil von Lyria stammt (SynthID-Wasserzeichen, Nutzungsrechte, „vs“-Bilanz), und gute Prompts sind wiederzufinden. Die Prompt-Nummern (A1–A5, B1–B4) kommen aus dem Prompt-Doc der Flow-Recherche, die Abläufe aus dem [Live-Set-Plan](live-set-plan.md).

## Einträge

| Datum | Datei | Prompt | Teil | BPM soll / gemessen | Tonart soll / gemessen | Stems aus | Verwendet in (Spur, Takte) | Notizen |
|---|---|---|---|---|---|---|---|---|
| _Beispiel_ | `FGP_A3_rhodes_126_Am_t1.wav` | A3 | Rhodes-Take | 126 / 125,9 | Am / Am | – | LY Harmony-Mine → MUSIC, T97–128 | Take sauberer als Other-Stem |

Gemessene Werte stammen aus `analyze_audio_file` (heuristisch, bei Stereo 48 kHz höchstens ca. 60 s pro Aufruf). „Stems aus“: `Flow` (Get stems) oder `Live` (Stem Separation, High Quality/High Speed).

## Bilanz (am Ende ausfüllen)

| Quelle | Spuren im Arrangement | Anteil an Takten mit Signal |
|---|---|---|
| LY (Lyria) | | |
| CL (Claude) | | |
| DK (dungeonkueper) | | |
