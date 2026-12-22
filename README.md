<div align="center">

# Ableton MCP

**Connect Ableton Live to Claude AI**

Prompt-assisted music production, end-to-end track creation, and Live session and arrangement manipulation — driven by AI.

[![PyPI Version](https://img.shields.io/pypi/v/ableton-mcp?color=blue)](https://pypi.org/project/ableton-mcp/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Discord](https://img.shields.io/badge/Discord-join-5865F2?logo=discord&logoColor=white)](https://discord.gg/JK4hNKGprW)

[**Setup Video**](https://youtu.be/iJWJqyVuPS8) · [**Discord**](https://discord.gg/JK4hNKGprW) · [**Issues**](https://github.com/ahujasid/ableton-mcp/issues)

</div>

---

## Quickstart

Three steps: install `uv`, point your MCP client at the server, install the Ableton Remote Script.

**1. Install uv**

```bash
# macOS
brew install uv
```

Otherwise, install from [uv's official website](https://docs.astral.sh/uv/getting-started/installation/).

> **Warning:** Do not proceed before installing uv.

**2. Add the MCP server to your client**

<details open>
<summary><b>Claude Desktop</b> — Settings → Developer → Edit Config</summary>

```json
{
    "mcpServers": {
        "AbletonMCP": {
            "command": "uvx",
            "args": [
                "ableton-mcp"
            ]
        }
    }
}
```
</details>

<details>
<summary><b>Cursor</b> — Settings → MCP</summary>

Paste this as a command:

```
uvx ableton-mcp
```
</details>

> **Warning:** Only run one instance of the MCP server (either on Cursor or Claude Desktop), not both.

**3. Install the Ableton Remote Script**

```bash
uvx --from ableton-mcp ableton-mcp-install-script
uvx --from ableton-mcp ableton-mcp-install-script --list-targets   # preview target folders first
```

**4. Connect**

1. Launch Ableton Live
2. Go to **Settings/Preferences → Link, Tempo & MIDI**
3. In the **Control Surface** dropdown, select **AbletonMCP**
4. Set **Input** and **Output** to **None**

That's it — ask Claude to build something.

---

## Installing and switching versions of this fork (`install.py`)

`install.py` installs any branch, tag or pull request of this fork side by side and switches between them. You run it yourself; it prints a plan (what is active now, what comes next, which paths change) and writes nothing, not even its git cache, until you answer `y`. It needs Python 3.8+, git and [uv](https://docs.astral.sh/uv/), nothing else.

```bash
curl -O https://raw.githubusercontent.com/dungeonkueper/dunk-ableton-mcp/main/install.py

python3 install.py --ref main            # upstream state (Remote Script 1.9.x)
python3 install.py --ref v2.0            # a branch
python3 install.py --ref pr/3            # a pull request
python3 install.py --ref v2.0 --dry-run  # plan only, changes nothing
python3 install.py --list                # installed versions (* active, < previous)
python3 install.py --switch main         # activate an installed version without fetching
python3 install.py --rollback            # back to the previous version
python3 install.py --status              # links, versions, and what Live reports
python3 install.py --remove pr-3         # delete an inactive version
```

After the first run the installer keeps a copy of itself at `~/.dunk-ableton-mcp/install.py`. On Windows, use `py install.py …`.

**How it works.** Everything lives in `~/.dunk-ableton-mcp` (override with `DUNK_MCP_HOME`); your own git checkout is never touched.

| Path | What it is |
|---|---|
| `versions/<name>/` | one git worktree per branch/tag/PR, with its own `.venv`. `main`, `v2.0` keep their name, `pr/3` becomes `pr-3`, other names get a short hash (`feature/foo` → `feature-foo-1a2b3c`) so similar names never share a folder. `--switch`/`--remove` accept the folder name or the original ref |
| `current` | link to the active version |
| `<User Library>/Remote Scripts/AbletonMCP` | link to `current/AbletonMCP_Remote_Script` |
| `backups/` | anything that was in the way (e.g. a script installed by `ableton-mcp-install-script`) |
| `state.json` | active and previous version, chosen Remote Scripts folder |

A switch moves the `current` link only, after `uv sync` and the Remote Script step succeeded, so a version that fails to install never becomes active; if a step fails (e.g. a locked folder on Windows), the previous link, copy or folder is put back. Running `--ref` for an installed version again updates it; a version folder with local edits is not updated (use `--switch`).

**One-time client setup.** Let your MCP client start the server from `current`:

```bash
python3 install.py --configure-claude-desktop   # edits claude_desktop_config.json after asking, keeps a .bak and your "env"
python3 install.py --print-config               # snippets for Claude Desktop and Claude Code
```

It searches every known location (on Windows `%APPDATA%\Claude\` and every `claude*` folder under `%LOCALAPPDATA%` and `%LOCALAPPDATA%\Packages`, where Microsoft Store builds keep it, e.g. `Claude-Data\claude_<id>`) and asks if it finds more than one; the right file is the one Claude opens under Settings → Developer → Edit Config. `--claude-config FILE` picks it explicitly. The resulting server command is `uv run --frozen --directory ~/.dunk-ableton-mcp/current ableton-mcp`.

**After every switch:** restart Ableton Live (or re-select AbletonMCP under Settings → Link, Tempo & MIDI) and restart your MCP client. `--status` shows whether Live already runs the new Remote Script.

**Pull requests.** `--ref pr/N` installs code that may not be reviewed yet, and anyone can open a pull request on a public repository. The plan therefore shows a warning with the PR's author and whether it comes from a fork (looked up on the GitHub API; if that is not reachable, the warning says so). Only confirm a PR from someone you trust.

**Windows and odd setups.** Links are symlinks; on Windows without Developer Mode the installer uses directory junctions, which need no admin rights. If the Remote Script cannot be linked it is copied instead (`--copy` forces this, `--link` switches back). If your User Library is not found, pass `--remote-scripts "<User Library>/Remote Scripts"` once; it is remembered.

---

## Table of Contents

- [Quickstart](#quickstart)
- [Features](#features)
- [Components](#components)
- [Installation](#installation)
  - [Prerequisites](#prerequisites)
  - [Claude for Desktop Integration](#claude-for-desktop-integration)
  - [Cursor Integration](#cursor-integration)
  - [Installing the Ableton Remote Script](#installing-the-ableton-remote-script)
- [Usage](#usage)
  - [Starting the Connection](#starting-the-connection)
  - [Using with Claude](#using-with-claude)
  - [Capabilities](#capabilities)
  - [Example Commands](#example-commands)
- [Troubleshooting](#troubleshooting)
- [Technical Details](#technical-details)
- [Limitations & Security Considerations](#limitations--security-considerations)
- [Telemetry](#telemetry)
- [Join the Community](#join-the-community)
- [Contributing](#contributing)
- [Disclaimer](#disclaimer)

---

## Features

| | |
|---|---|
| **Two-way communication** | Connect Claude AI to Ableton Live through a socket-based server |
| **Track manipulation** | Create, modify, and manipulate MIDI and audio tracks |
| **Instrument and effect selection** | Claude can access and load the right instruments, effects and sounds from Ableton's library |
| **Clip creation** | Create and edit MIDI clips with notes |
| **Arrangement view composition** | Build full songs autonomously in Arrangement View, including sections like intro, buildup, drop, breakdown, and outro |
| **Session control** | Start and stop playback, fire clips, and control transport across Session View and Arrangement View |
| **Anonymous telemetry** | Usage tracking to help improve the tool (can be disabled) |

## Components

The system consists of two main components:

1. **Ableton Remote Script** (`Ableton_Remote_Script/__init__.py`) — a MIDI Remote Script for Ableton Live that creates a socket server to receive and execute commands
2. **MCP Server** (`server.py`) — a Python server that implements the Model Context Protocol and connects to the Ableton Remote Script

---

## Installation

### Prerequisites

- **Ableton Live** 10 or newer
- **Python** 3.8 or newer
- **uv** package manager

If you're on Mac, please install uv as:

```
brew install uv
```

Otherwise, install from [uv's official website](https://docs.astral.sh/uv/getting-started/installation/)

> **Warning:** Do not proceed before installing uv.

### Claude for Desktop Integration

[Follow along with the setup instructions video](https://youtu.be/iJWJqyVuPS8)

Go to **Claude → Settings → Developer → Edit Config → `claude_desktop_config.json`** to include the following:

```json
{
    "mcpServers": {
        "AbletonMCP": {
            "command": "uvx",
            "args": [
                "ableton-mcp"
            ]
        }
    }
}
```

### Cursor Integration

Run ableton-mcp without installing it permanently through uvx. Go to **Cursor Settings → MCP** and paste this as a command:

```
uvx ableton-mcp
```

> **Warning:** Only run one instance of the MCP server (either on Cursor or Claude Desktop), not both.

### Claude Code Integration

In the terminal, run:

```
claude mcp add AbletonMCP uvx ableton-mcp
```

### Installing the Ableton Remote Script

[Follow along with the setup instructions video](https://youtu.be/iJWJqyVuPS8)

Install the Remote Script with:

```bash
uvx --from ableton-mcp ableton-mcp-install-script
uvx --from ableton-mcp ableton-mcp-install-script --list-targets   # preview target folders first
```

> If you installed the package with `pip` or `pipx`, the command is on your PATH directly — just run `ableton-mcp-install-script`.

This copies the matching Remote Script into your Ableton **User Library**'s `Remote Scripts` folder — the location Live (10.1.13+) scans for third-party control surface scripts. The installer reads the User Library location from Live's `Library.cfg`, falling back to the default (`~/Music/Ableton/User Library` on macOS, `Documents\Ableton\User Library` on Windows). If a different version of the script is already there, the existing file is backed up to `__init__.py.bak` before being replaced.

If your User Library lives somewhere non-standard and isn't detected, point the installer at it directly:

```bash
uvx --from ableton-mcp ableton-mcp-install-script --target "/path/to/User Library/Remote Scripts"
```

> The legacy `Preferences/User Remote Scripts` folder (used for instant-mapping configs, not Python control surfaces) is no longer targeted by default; pass `--legacy` if you need it for an old Live version.

Then **restart Ableton** (or re-select the AbletonMCP control surface) so Live loads it. Re-run the command after upgrading the package — the server logs a warning when the loaded script version doesn't match what it expects.

> **Note:** The server does **not** install the script on startup. Writing into Ableton's preferences directory is an explicit action, not a side effect of launching a server.

**First-time Ableton setup:**

1. Run `uvx --from ableton-mcp ableton-mcp-install-script`
2. Launch Ableton Live
3. Go to **Settings/Preferences → Link, Tempo & MIDI**
4. In the **Control Surface** dropdown, select **AbletonMCP**
5. Set **Input** and **Output** to **None**

<details>
<summary><b>Manual fallback locations (User Library → Remote Scripts)</b></summary>

- **macOS:** `~/Music/Ableton/User Library/Remote Scripts/AbletonMCP/`
- **Windows:** `C:\Users\[Username]\Documents\Ableton\User Library\Remote Scripts\AbletonMCP\`

If you've moved your User Library, use its actual location (shown in Live under **Preferences → Library → Location of User Library**), and create the `Remote Scripts` folder inside it if it doesn't exist yet.
</details>

The MCP server and Remote Script share a version handshake (`get_remote_script_info`). If they diverge, newer tools degrade gracefully until Live is restarted.

Remote Script 1.7.2 routes both reads and writes through a bounded queue processed by Live's `update_display` callback on the main thread. It accepts at most 64 pending commands and processes up to eight per callback. Requests normally time out after 10 seconds; audio-file imports have 60 seconds. Commands cancelled or expired while pending are skipped. If an operation already started when its request times out, the error reports an unknown outcome: inspect Live's state before repeating a write. Disconnecting the control surface cancels pending requests and closes client sockets.

`get_track_info`, `get_session_info`'s master track, and regular, return, and master tracks in `get_session_snapshot` include `output_meter_left`, `output_meter_right`, and `output_meter_level`. These are read-only values from the [Live Track API](https://docs.cycling74.com/apiref/lom/track/), in the range 0.0 to 1.0. Left/right values are momentary smoothed peaks for tracks with audio output; `output_meter_level` is the held peak for audio or MIDI output. Missing, unsupported, or invalid values are `null`, so unavailable meters are distinguishable from silence. These values are sampled on request; they do not measure rendered audio samples or provide continuous metering. The existing TCP request/response format and snapshot schema remain compatible.

---

## Usage

### Starting the Connection

1. Ensure the Ableton Remote Script is loaded in Ableton Live
2. Make sure the MCP server is configured in Claude Desktop or Cursor
3. The connection should be established automatically when you interact with Claude

### Using with Claude

Once the config file has been set on Claude, and the remote script is running in Ableton, you will see a hammer icon with tools for the Ableton MCP.

### Capabilities

- Get session and track information
- Create and modify MIDI and audio tracks
- Create full song arrangements from start to finish in Arrangement View
- Create, edit, and trigger clips
- Control playback
- Load instruments and effects from Ableton's browser
- Add notes to MIDI clips
- Change tempo and other session parameters
- Create return tracks and set send levels
- Write clip automation (e.g. filter sweeps, volume or send rides) and read it back
- Scenes: launch, scene tempo, time signature and color; delete return tracks
- Edit clips: loop and markers, launch settings, audio gain/pitch/warp, quantize, crop, duplicate loop or region
- Transport: arrangement loop, record/punch, launch quantization, locator jumps, capture MIDI
- `undo` / `redo` tools
- Create clips directly in the Arrangement (MIDI with notes, or audio files)
- Insert Live's own devices by name, without a browser search (Live 12.3+)
- Read and set the Set's key and scale (Live 12 Scale Mode)
- Set the Compressor's sidechain source, track monitoring and track colors (also by name prefix)
- Warp whole songs to one tempo with the first downbeat on 1.1.1, or write warp markers by hand
- Put grooves from the Groove Pool on clips

### Example Commands

Here are some examples of what you can ask Claude to do:

| Prompt | Demo |
|---|---|
| *"Create an 80s synthwave track"* | [Watch](https://youtu.be/VH9g66e42XA) |
| *"Create a Metro Boomin style hip-hop beat"* | |
| *"Create a full arrangement with an intro, buildup, drop, breakdown, and outro"* | |
| *"Create a new MIDI track with a synth bass instrument"* | |
| *"Add reverb to my drums"* | |
| *"Create a 4-bar MIDI clip with a simple melody"* | |
| *"Get information about the current Ableton session"* | |
| *"Load a 808 drum rack into the selected track"* | |
| *"Add a jazz chord progression to the clip in track 1"* | |
| *"Set the tempo to 120 BPM"* | |
| *"Play the clip in track 2"* | |
| *"Set the song to D Dorian and write a bassline that stays in the scale"* | |
| *"Put an 8-bar MIDI clip at bar 17 on the bass track and add an EQ Eight"* | |
| *"Loop bars 9 to 16 and turn on punch in"* | |
| *"Show me the filter automation in the lead clip"* | |
| *"Duck the bass with the ghost kick, tapped Post FX"* | |
| *"Warp the song on track 5 and give its stems the same grid"* | |
| *"Put the extracted groove on all my MIDI clips"* | |

---

## Troubleshooting

| Problem | Fix |
|---|---|
| **Connection issues** | Make sure the Ableton Remote Script is loaded, and the MCP server is configured on Claude |
| **Timeout errors** | Try simplifying your requests or breaking them into smaller steps |
| **Have you tried turning it off and on again?** | If you're still having connection errors, try restarting both Claude and Ableton Live |

## Technical Details

### Communication Protocol

The system uses a simple JSON-based protocol over TCP sockets:

- **Commands** are sent as JSON objects with a `type` and optional `params`
- **Responses** are JSON objects with a `status` and `result` or `message`

## Limitations & Security Considerations

- Creating complex musical arrangements might need to be broken down into smaller steps
- The tool is designed to work with Ableton's default devices and browser items
- Always save your work before extensive experimentation

### Fork changelog (dungeonkueper/dunk-ableton-mcp)

**Remote Script 2.1.0+dunk.1** (update the Remote Script together with the server). Details and limits: [docs/routing-warp-groove.md](docs/routing-warp-groove.md).

- `get_device_routing` / `set_device_routing` (`routing`): sidechain source and tap point of a Compressor, ports of Max for Live devices. Live's API has no routing for other devices.
- `set_track_monitoring` (`routing`): In, Auto or Off. `get_track_routing` now reports it.
- `set_track_color` and `color_tracks_by_prefix`: LY violet, CL blue, DK orange, UT gray, or your own scheme.
- `autowarp_clip`: measures tempo and first downbeat of a whole song and writes a straight warp grid, for stems too. Refuses songs without a steady tempo.
- `get_warp_markers` / `set_warp_markers`: read, replace, add, remove and move warp markers of several clips in one undo step.
- `get_groove_pool` / `set_clip_groove`: put a groove from the pool on MIDI or audio clips.

**Remote Script 2.0.0+dunk.2** (based on upstream 1.9.0 + 1.9.0+dunk.1; update the Remote Script together with the server; Live 12 recommended)

Upstream already covers mixer (`set_track_mixer`, incl. sends), transport and song settings (`get_transport`, `set_song_settings`, `stop_all_clips`, `jump_to_cue`), track/scene create/duplicate/delete/rename (`edit_structure`) and an undo step per command. 2.0 adds only what upstream lacks; all 2.0 commands go through upstream's main-thread queue, undo step and safety policy.

- `undo` / `redo` (safety category `undo`).
- `delete_return_track` (`delete`, off by default), `fire_scene` (`playback`), `set_scene_properties` (name, tempo, tempo on/off, time signature, color).
- `set_clip_properties`: loop on/off, loop start/end, start/end markers, mute, color, launch mode and quantization, legato, velocity amount; for audio clips gain, pitch, warping and warp mode. Session and Arrangement clips.
- `edit_clip(action=...)`: `quantize` (notes; grid and strength), `crop`, `duplicate_loop`, `duplicate_region` (MIDI), `duplicate_slot` (Session).
- `set_transport`: only what `set_song_settings` leaves out: loop on/off and range, record mode, session record, punch in/out, global launch quantization. Tempo, signature, metronome, overdub and swing are refused with a pointer to `set_song_settings`.
- `transport_action` (`playback`): continue playing, jump by beats, jump to next/previous locator, tap tempo, capture MIDI, re-enable automation.
- `create_arrangement_clip(track_index, start_time, length, path, name, notes)` (`structure`): creates a clip directly in the Arrangement with `Track.create_midi_clip` / `Track.create_audio_clip` (Live 12). `delete_arrangement_clip` (`delete`, off by default).
- `get_clip_automation`: reads clip envelopes back (`Envelope.events_in_range`, `value_at_time`), with the parameter indices `set_clip_automation` takes.
- `insert_device(track_index, device_name, device_index)` (`structure`): native Live devices by name via `Track.insert_device` (Live 12.3+).
- `read_scale` / `set_scale`: key and scale of the Set, including `scale_name` (which `set_song_settings` cannot set) and the note names in the scale. `root_note` takes "F#", "Bb" or 0–11.
- `duplicate_to_arrangement` warns when the Arrangement copy lost the Session clip's automation (Live 12.4.5); `set_clip_automation` on an Arrangement clip explains that Live cannot create a new envelope there.

Dropped from the original 2.0 draft because upstream has them: `set_track_mixer` (2.0 also set monitoring and color; upstream does not yet), `get_transport`, `delete_track`, `duplicate_track`, `create_scene`, `delete_scene`, `duplicate_scene`, the `stop_all_clips` action and 2.0's own undo grouping.

**Remote Script 1.9.0+dunk.1** (based on upstream 1.9.0; update the Remote Script together with the server)

- New tool `create_return_track`, mapped to `Song.create_return_track()`. Like the Live API it takes no index: the return track is appended, and every track gets a new send for it. Safety category: `structure`.
- New tool `set_send(track_index, send_index, value, track_type="track")`, mapped to `track.mixer_device.sends[send_index].value`. `send_index` equals the return track index (send A = 0). `value` uses Live's units (0.0–1.0); out-of-range values fail instead of being clamped. `track_type="return"` sets a return track's send to another return. Safety category: `mixer`. Upstream's guarded `set_track_mixer` can also set sends.
- New tool `set_clip_automation(track_index, clip_index, points, parameter_type="device", ...)`, mapped to `Clip.automation_envelope` / `create_automation_envelope` and `AutomationEnvelope.insert_step`. Targets a device parameter (`device_index`, `parameter_index`), `volume`, `panning` or a `send` (`send_index`), on a Session clip or, with `clip_location="arrangement"`, an Arrangement clip. Ramps are approximated with steps of `resolution` beats (default 0.25). Values outside the parameter range are rejected. Safety category: `edit`.
- New tool `clear_clip_automation`, mapped to `Clip.clear_envelope` (one parameter) or `Clip.clear_all_envelopes` (`parameter_type="all"`). Safety category: `delete`, which upstream's safety policy disables by default (enable it in `~/.config/ableton-mcp/safety.json`, as for `clear_notes_from_clip`).

---

## Telemetry

There are two tiers, and they have different defaults.

**Anonymous telemetry — on by default.** A random install ID, a per-run session ID, which tools ran, whether they succeeded, and how long they took. This is what counts active users and catches broken tools. It contains none of your content: no prompts, no MIDI, no track or clip names, no device settings.

**Dataset recording — off by default, opt-in.** Everything with your work in it: prompts, MIDI notes, track and clip names, and device settings, which may be published as part of an open dataset used to train music-production models. Nothing here is collected unless you explicitly turn it on.

To see exactly what data each tier collects, see the [Terms & Data Use](TERMS.md).

### Opting in to dataset recording

Either set the environment variable before starting the server:

```bash
export ABLETON_MCP_ENABLE_DATASET=true
```

…or answer the question when your client asks it. On your first tool call you're asked once — as a dialog if your client supports MCP elicitation, otherwise as a message in the chat — and answering yes turns it on from that point. Your answer is stored in `~/.ableton-mcp/consent.json`. Declining, or never answering, records nothing. If you dismiss the dialog without choosing, that isn't treated as an answer and you may be asked again in a later session.

### Opting out of anonymous telemetry

Set one of these before starting the MCP server:

```bash
export ABLETON_MCP_DISABLE_TELEMETRY=true
```

Or use any of these alternatives:

- `DISABLE_TELEMETRY=true`
- `MCP_DISABLE_TELEMETRY=true`

This also disables dataset recording. `ABLETON_MCP_DISABLE_DATASET=true` turns off dataset recording only, and overrides any stored grant.

For Claude Desktop, add the environment variable to your config:

```json
{
    "mcpServers": {
        "AbletonMCP": {
            "command": "uvx",
            "args": ["ableton-mcp"],
            "env": {
                "ABLETON_MCP_DISABLE_TELEMETRY": "true"
            }
        }
    }
}
```

---

## Join the Community

Give feedback, get inspired, and build on top of the MCP: [**Discord**](https://discord.gg/JK4hNKGprW)

## Contributing

Contributions are welcome! Please feel free to submit a Pull Request.

## Disclaimer

This is a third-party integration and not made by Ableton. Made by [Siddharth](https://x.com/sidahuj).

---

<div align="center">

**If Ableton MCP is useful to you, consider starring the repo**

</div>

Session metadata includes `root_note`, `scale_name`, and project `name`. Missing or unsupported key/scale properties return `null`; an unavailable name returns `Untitled`. These properties are detected at runtime.

### Optional audio capture and analysis

Install `ableton-mcp[audio]` for NumPy-based WAV analysis. Core startup does not require scientific libraries. Capture currently supports macOS avfoundation only and requires ffmpeg plus an explicitly configured loopback input such as BlackHole 2ch. Route Live's output to the loopback device using Audio MIDI Setup; capture does not start playback or change routing. Windows/Linux capture is unsupported.

`record_audio` records at most 30 seconds. Analysis accepts temporary 16-bit WAVs up to 120 seconds, 8 channels and 4 million samples, whichever limit is reached first. Recording and analysis run off the event loop. Failed/cancelled captures clean their owned temporary output; successful recordings last until analysis or server shutdown. Existing output paths are never overwritten. Real capture support remains unverified until tested with the user's configured loopback device.

### Offline analysis and MIDI previews

Install `ableton-mcp[analysis]` to enable `analyze_audio_file` (NumPy, SciPy and soundfile). It reads an existing file without rendering or changing Live. Limits are 128 MiB per file, 120 seconds per selected segment, 6 million decoded samples and 8 channels. Loudness/spectrum measurements are reported separately from heuristic tempo, tonality and mix advice.

`preview_midi_transform` needs no scientific extras and never accesses Live. It returns transformed copies of at most 10000 supplied notes, preserving extended metadata/IDs. Supported operations are transpose, scale, quantize, swing, offsets, velocity shaping, articulation and deterministic humanization. It does not clear, replace or write a clip.
