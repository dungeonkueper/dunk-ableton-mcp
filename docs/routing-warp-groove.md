# Routing, monitoring, colors, warp markers and grooves

Added with Remote Script 2.1.0+dunk.1. Every write is one undo step in Live and follows the
[safety policy](integration-safety.md).

| Tool | What it does | Safety category |
|---|---|---|
| `get_device_routing`, `set_device_routing` | Sidechain source and tap point of a Compressor, ports of Max for Live devices | `routing` |
| `set_track_monitoring` | Monitor switch In / Auto / Off (`get_track_routing` reads it) | `routing` |
| `set_track_color`, `color_tracks_by_prefix` | Color one track, or all tracks by the first word of their name | `edit` |
| `autowarp_clip` | Measure tempo and first downbeat of a song, write a straight warp grid | `edit` |
| `get_warp_markers`, `set_warp_markers` | Read and write warp markers by hand | `edit` |
| `get_groove_pool`, `set_clip_groove` | List the Groove Pool, put a groove on clips | `edit` |

## Sidechain

> "Duck the bass with UT SC Kick, tapped Post FX."

`set_device_routing(track_index=4, device_index=2, source="UT SC Kick", channel="Post FX")` sets source and tap point
and switches the sidechain on. `source` takes the track name, the name from Live's list, or `source_track_index` when
two tracks share a name. If Live refuses one step, the old source comes back.

**Live's API offers this for the Compressor and for Max for Live devices only.** Glue Compressor, Multiband Dynamics,
Gate, Auto Filter and the others have a sidechain in Live, but no routing in the API
([CompressorDevice](https://docs.cycling74.com/apiref/lom/compressordevice/),
[DeviceIO](https://docs.cycling74.com/apiref/lom/deviceio/)). Their source has to be picked by hand, and the tool says so.

## Track colors

`color_tracks_by_prefix()` uses `LY` violet, `CL` blue, `DK` orange, `UT` gray; `scheme` replaces that. The prefix is the
first word of the track name in upper or lower case. Returns are included, tracks without a known prefix are listed and
left alone. Live only knows the colors of its palette and takes the closest one. Existing clips keep their color.

## Autowarp

> "Warp the Flow song on track 5 and its stems on tracks 6 to 9."

`autowarp_clip(track_index=4, clip_index=0, same_grid_clips=[{"track_index": 5}, ...])` does what "Warp From Here
(Straight)" does by hand:

1. **Tempo** over the whole file, not from a short excerpt. `analyze_audio_file` rounds to 0.1 BPM, which adds up to a
   quarter of a second over five minutes. Here the last bar still fits.
2. **First downbeat** from kick, backbeat, chord changes and section starts. The start of the file counts too, because
   songs usually start on the one.
3. **Two markers**: the first downbeat becomes 1.1.1, the second one sits on the last beat of the file. All clips in
   `same_grid_clips` get the same grid. Clip start, end and loop move along so that the clip keeps playing the same part.

It needs the analysis extras (`ableton-mcp[analysis]`) and the audio file on the same computer.

**When it does not write.** If the tempo wobbles by more than 15 ms, changes, or there is no clear beat, nothing is
changed and `reason` says why. Then set a marker every few bars with `set_warp_markers`, or warp by hand.

**When to listen.** `downbeat_confidence` is "high" when the music and the start of the file agree. Otherwise check the
start by ear; `autowarp_clip(..., downbeat_s=0.95)` moves the grid, and `other_downbeats_s` lists the next best places.
Pads, vocals and single bass or hi-hat stems rarely tell where the one is, so measure the full mix or the drums and list
the stems in `same_grid_clips`. `bar_jumps_s` shows where a song has a few beats too many or too few.

`bpm` and `downbeat_s` together skip the analysis. `dry_run=True` only shows the plan.

## Warp markers by hand

`set_warp_markers(clips=[...])` takes the full list (`markers`) or single changes (`add`, `remove`, `move`).
`sample_time` is in seconds, `beat_time` in beats. Live refuses markers that do not fit between their neighbours or mean
less than 5 or more than 999 BPM; this is checked before anything is written. If Live still refuses one, all clips get
their old markers back.

## Grooves

`set_clip_groove(groove="Funk 04", clips=[{"track_index": 2, "clip_index": 0}])` works for MIDI and audio clips in Session
and Arrangement. Live's API cannot extract, load or delete grooves and cannot take a groove off a clip, only replace it
([Groove](https://docs.cycling74.com/apiref/lom/groove/), [GroovePool](https://docs.cycling74.com/apiref/lom/groovepool/)).
So: right-click the clip in Live, "Extract Groove(s)", then let Claude assign it.
