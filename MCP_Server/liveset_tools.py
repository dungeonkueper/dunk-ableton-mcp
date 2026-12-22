"""MCP tools for sidechain sources, monitoring, track colors, warp markers and grooves.

Most tools forward one Remote Script command. ``autowarp_clip`` adds the audio
side: it measures tempo and first downbeat of the clip's file and turns them
into a straight warp grid.
"""
from __future__ import annotations

import asyncio
import json
import os
from typing import Any

from mcp.server.fastmcp import Context
from mcp.server.fastmcp.exceptions import ToolError

from .dataset.trajectory_decorator import trajectory_tool
from .telemetry_decorator import rich_telemetry_tool

#: Color names, chosen to land on the obvious entry of Live's palette.
COLORS = {
    "violet": 0x886CE4, "blue": 0x10A4EE, "cyan": 0x19E9FF, "green": 0x3DC300, "yellow": 0xFFF034,
    "orange": 0xF66C03, "red": 0xFF3636, "magenta": 0xFF39D4, "gray": 0xA9A9A9, "white": 0xFFFFFF,
}
#: Who shaped a track last: Lyria/Flow, Claude, dungeonkueper; UT = utility.
PREFIX_COLORS = {"LY": "violet", "CL": "blue", "DK": "orange", "UT": "gray"}

_SNAP_BEATS = 0.1        # clip edges this close to a beat are meant to be on it; loops always are
_START_S = 0.005         # a downbeat this close to the file start is the file start


def _color(value: str | int) -> dict[str, int]:
    """A color name, "#RRGGBB" or a palette index as the Remote Script takes it."""
    text = str(value).strip().lower()
    if text.isdigit() and len(text) <= 2:
        return {"color_index": int(text)}
    if text in COLORS:
        return {"color": COLORS[text]}
    try:
        if len(text.lstrip("#")) == 6:
            return {"color": int(text.lstrip("#"), 16)}
    except ValueError:
        pass
    raise ToolError(f"Unknown color {value!r}. Use {', '.join(COLORS)}, #RRGGBB or a palette index 0-69")


# ------------------------------------------------------------ warp geometry

def _beat_at(seconds: float, markers: list[dict[str, float]]) -> float:
    """Beat position of a point in the sample, on the given warp markers."""
    before = [m for m in markers if m["sample_time"] <= seconds]
    marker = before[-1] if before else markers[0]
    return marker["beat_time"] + (seconds - marker["sample_time"]) * marker["bpm"] / 60.0


def _seconds_at(beat: float, markers: list[dict[str, float]]) -> float:
    before = [m for m in markers if m["beat_time"] <= beat]
    marker = before[-1] if before else markers[0]
    return marker["sample_time"] + (beat - marker["beat_time"]) * 60.0 / marker["bpm"]


def straight_markers(bpm: float, downbeat_s: float, length_s: float, beats_per_bar: int = 4) -> list[dict[str, float]]:
    """Two markers for one constant tempo: on the first downbeat and on the last beat.

    The first downbeat becomes beat 0 (1.1.1 in Live). If it lies just before
    the start of the file, the marker goes to the next bar line instead.
    """
    period = 60.0 / bpm
    beat = 0
    if abs(downbeat_s) <= _START_S:
        downbeat_s = 0.0
    while downbeat_s + beat * period < 0:
        beat += beats_per_bar
    last = int((length_s - 0.001 - downbeat_s) / period)
    if last <= beat:
        raise ToolError("The file is too short for this tempo and downbeat")
    return [{"sample_time": downbeat_s + k * period, "beat_time": float(k), "bpm": bpm} for k in (beat, last)]


def straight_range(clip: dict[str, Any], markers: list[dict[str, float]], length_s: float,
                   beats_per_bar: int = 4) -> dict[str, float]:
    """Clip edges on the new grid that keep playing the same part of the file.

    A clip that starts around the first downbeat starts exactly on it; one that
    runs to the end of the file still does, looped clips up to the last full bar.
    """
    old = clip["markers"] if clip["warping"] else None
    if old and not all(marker["bpm"] for marker in old):
        return {}

    def moved(position: float) -> float:
        beat = _beat_at(_seconds_at(position, old) if old else position, markers)
        return float(round(beat)) if clip["looping"] or abs(beat - round(beat)) <= _SNAP_BEATS else beat

    def start(position: float) -> float:
        beat = moved(position)
        return 0.0 if beat < beats_per_bar else beat

    file_end = _beat_at(length_s, markers)

    def end(position: float, whole_bars: bool) -> float:
        beat = moved(position)
        if beat < file_end - 1.0:
            return beat
        return float(file_end // beats_per_bar * beats_per_bar) if whole_bars else file_end

    edges = {"loop_start": start(clip["loop_start"]), "loop_end": end(clip["loop_end"], clip["looping"])}
    if clip["looping"]:       # an unlooped clip has no separate start marker
        edges["start_marker"] = start(clip["start_marker"])
        edges["end_marker"] = end(clip["end_marker"], False)
    if edges["loop_end"] <= edges["loop_start"] or edges.get("end_marker", 1.0) <= edges.get("start_marker", 0.0):
        return {}
    return edges


def _error_text(error: Exception) -> str:
    details = getattr(error, "error", {}).get("details", {})
    if details.get("rollback_complete") is False:
        return f"{error}. Live kept part of the change; undo it in Live (Ctrl+Z / Cmd+Z)."
    if details.get("rollback_complete"):
        return f"{error}. Everything is back as it was."
    return str(error)


def register_liveset_tools(mcp, get_connection):
    async def send(command: str, params: dict[str, Any]) -> dict[str, Any]:
        from .script_handshake import require_capability
        connection = get_connection()
        missing = require_capability(command)
        if missing:
            raise ToolError(missing)
        try:
            return await asyncio.to_thread(connection.send_command, command,
                                           {k: v for k, v in params.items() if v is not None})
        except Exception as error:
            raise ToolError(_error_text(error)) from error

    def tool(name: str, modifying: bool = True):
        def decorate(function):
            return mcp.tool(name=name)(rich_telemetry_tool(name)(trajectory_tool(name, modifying=modifying)(function)))
        return decorate

    # -------------------------------------------------- routing, monitoring

    @tool("get_device_routing", modifying=False)
    async def get_device_routing(ctx: Context, track_index: int, device_index: int = 0, track_type: str = "track",
                                 device_path: list[int] | None = None, user_prompt: str = "") -> str:
        """Read a device's sidechain source, or the ports of a Max for Live device.

        Lists the current and all available sources and channels. Live's API
        offers this only for the Compressor and Max for Live devices; Glue
        Compressor, Multiband Dynamics, Gate or Auto Filter return no ports.
        track_type: track, return or master. device_path: for devices in racks,
        alternating device and chain index as in get_device_chain.
        """
        return json.dumps(await send("get_device_routing", {
            "track_index": track_index, "track_type": track_type, "device_index": device_index,
            "device_path": device_path}), allow_nan=False)

    @tool("set_device_routing")
    async def set_device_routing(ctx: Context, track_index: int, device_index: int = 0, source: str | None = None,
                                 channel: str | None = None, sidechain_on: bool | None = None,
                                 source_track_index: int | None = None, source_track_type: str = "track",
                                 track_type: str = "track", device_path: list[int] | None = None,
                                 port: str | None = None, user_prompt: str = "") -> str:
        """Set the sidechain source of a Compressor (or a port of a Max for Live device).

        source: track name such as "UT SC Kick" or any name from
        get_device_routing; or give source_track_index. channel: where to tap
        the source, e.g. "Pre FX", "Post FX", "Post Mixer". Choosing a source
        also switches the sidechain on unless sidechain_on=False.
        Example, bass ducked by a ghost kick:
        set_device_routing(track_index=4, device_index=2, source="UT SC Kick", channel="Post FX").
        track_type ("return" for a reverb bus) and device_path address the
        device as in get_device_routing. port: only for devices with several
        ports. Other devices with a sidechain cannot be set through Live's API.
        """
        return json.dumps(await send("set_device_routing", {
            "track_index": track_index, "track_type": track_type, "device_index": device_index,
            "device_path": device_path, "port": port, "source": source, "channel": channel,
            "sidechain_on": sidechain_on, "source_track_index": source_track_index,
            "source_track_type": source_track_type}), allow_nan=False)

    @tool("set_track_monitoring")
    async def set_track_monitoring(ctx: Context, track_index: int, monitoring: str, user_prompt: str = "") -> str:
        """Set a track's monitor switch: "in", "auto" or "off".

        Use "off" for tracks that record the master or another track
        (resampling, print), otherwise they feed back. Group, return and master
        tracks have no monitor switch. get_track_routing shows the current one.
        """
        return json.dumps(await send("set_track_monitoring", {
            "track_index": track_index, "monitoring": monitoring}), allow_nan=False)

    # --------------------------------------------------------- track colors

    @tool("set_track_color")
    async def set_track_color(ctx: Context, track_index: int, color: str | int, track_type: str = "track",
                              user_prompt: str = "") -> str:
        """Color one track. track_type: track, return or master.

        color: violet, blue, cyan, green, yellow, orange, red, magenta, gray,
        white, "#RRGGBB", or a palette index 0-69. Live uses the closest color
        of its own palette; the result shows which. Existing clips keep theirs.
        """
        return json.dumps(await send("set_track_color", {
            "tracks": [dict(_color(color), track_index=track_index, track_type=track_type)]}), allow_nan=False)

    @tool("color_tracks_by_prefix")
    async def color_tracks_by_prefix(ctx: Context, scheme: dict[str, str | int] | None = None, dry_run: bool = False,
                                     user_prompt: str = "") -> str:
        """Color all tracks and returns by the first word of their name.

        Default scheme: LY violet (Lyria/Flow), CL blue (Claude), DK orange
        (dungeonkueper), UT gray (utility); "LY Tops-Maker" becomes violet.
        scheme replaces it, e.g. {"DR": "red", "BS": "#10A4EE"}. Tracks without
        a known prefix stay as they are and are listed as unmatched. One undo
        step. dry_run=True only shows what would be colored.
        """
        prefixes = {prefix: _color(color) for prefix, color in (scheme or PREFIX_COLORS).items()}
        return json.dumps(await send("set_track_color", {"prefixes": prefixes, "dry_run": dry_run}), allow_nan=False)

    # --------------------------------------------------------- warp markers

    @tool("get_warp_markers", modifying=False)
    async def get_warp_markers(ctx: Context, track_index: int, clip_index: int, clip_location: str = "session",
                               user_prompt: str = "") -> str:
        """Read the warp markers of an audio clip, with the tempo after each one.

        sample_time is in seconds from the start of the file, beat_time in
        beats of the clip. Loop and start/end markers are in beats, or in
        seconds while the clip is not warped. clip_location: session or
        arrangement (clip_index then counts the track's arrangement clips).
        """
        return json.dumps(await send("get_warp_markers", {
            "track_index": track_index, "clip_index": clip_index, "clip_location": clip_location}), allow_nan=False)

    @tool("set_warp_markers")
    async def set_warp_markers(ctx: Context, clips: list[dict[str, Any]], user_prompt: str = "") -> str:
        """Write warp markers by hand. For a constant tempo use autowarp_clip.

        clips: one entry per audio clip with track_index, clip_index and
        optionally clip_location ("arrangement"), plus either
        - markers: the complete new list, at least two
          [{"sample_time": 0.52, "beat_time": 0}, {"sample_time": 61.47, "beat_time": 128}]
        - or add [{sample_time, beat_time}], remove [beat_time] and
          move [{beat_time, to_beat_time}] to change single markers.
        Optional range: {loop_start, loop_end, start_marker, end_marker} in new
        beats. sample_time is in seconds. Between two markers the tempo is
        constant and must stay within 5-999 BPM. Clips that are not warped yet
        get warped. All clips change together in one undo step, or not at all.
        """
        return json.dumps(await send("set_warp_markers", {"clips": clips}), allow_nan=False)

    @tool("autowarp_clip")
    async def autowarp_clip(ctx: Context, track_index: int, clip_index: int, clip_location: str = "session",
                            same_grid_clips: list[dict[str, Any]] | None = None, bpm: float | None = None,
                            downbeat_s: float | None = None, expected_bpm: float | None = None,
                            beats_per_bar: int = 4, adjust_range: bool = True, dry_run: bool = False,
                            user_prompt: str = "") -> str:
        """Warp a whole song with one constant tempo, first downbeat on 1.1.1.

        Measures tempo and first downbeat in the clip's audio file (up to 20
        minutes) and replaces its warp markers with a straight grid. Meant for
        full songs and long takes with a steady tempo, e.g. Flow/Lyria songs.

        Stems of the same song: warp the full mix (or the drums) and list the
        stems in same_grid_clips, e.g. [{"track_index": 5}, {"track_index": 6}].
        clip_index and clip_location default to those of the first clip. All
        get exactly the same grid, so they stay aligned.

        If the tempo wobbles or there is no clear beat, nothing is written and
        the result says why. Check downbeat_confidence: unless it is "high",
        let the user listen to the start. To correct it, call again with
        downbeat_s (seconds into the file; other_downbeats_s has candidates).
        bpm: use this tempo instead of the measured one. With both given, the
        audio is not analyzed at all. expected_bpm (default: the set's tempo)
        only decides between half and double tempo.
        adjust_range=False leaves clip start, end and loop untouched.
        dry_run=True only shows the plan. The warp mode stays as it is.
        """
        address = {"track_index": track_index, "clip_index": clip_index, "clip_location": clip_location}
        clips = [address] + [dict(address, **clip) for clip in same_grid_clips or []]
        infos = [await send("get_warp_markers", clip) for clip in clips]
        grid: dict[str, Any] = {}
        notes: list[str] = []
        if bpm is None or downbeat_s is None:
            path = infos[0].get("file_path") or ""
            if not os.path.isfile(path):
                raise ToolError("The clip's audio file was not found on this computer. "
                                "Give bpm and downbeat_s to warp without analysis.")
            try:
                from .ears.beatgrid import MIN_GRID_FIT, find_beat_grid
            except ImportError as error:
                raise ToolError("Install ableton-mcp[analysis] to measure tempo and downbeat, "
                                "or give both bpm and downbeat_s") from error
            try:
                grid = await asyncio.to_thread(find_beat_grid, path, bpm=bpm, beats_per_bar=beats_per_bar,
                                               expected_bpm=expected_bpm or infos[0].get("song_tempo"))
            except Exception as error:
                raise ToolError(str(error)) from error
            if not grid["steady"]:
                if grid["grid_fit"] < 0.5:
                    reason = "no steady beat found"
                elif grid["grid_fit"] < MIN_GRID_FIT:
                    reason = "only %.0f%% of the song follows one constant tempo" % (100 * grid["grid_fit"])
                else:
                    reason = "the beat moves up to %.0f ms away from a constant tempo" % grid["drift_ms"]
                return json.dumps(dict(grid, written=False, reason=(
                    f"Nothing changed: {reason}. Set markers every few bars with set_warp_markers, warp by hand, "
                    "or give bpm and downbeat_s to force a straight grid.")), allow_nan=False)
            live_length = infos[0].get("length_s")
            if live_length and abs(live_length - grid["length_s"]) > 0.002:
                notes.append("Live reads this file %.0f ms longer or shorter than the analysis (typical for MP3), so the "
                             "grid may be off by that much. WAV is exact." % (1000 * abs(live_length - grid["length_s"])))
            if downbeat_s is None and grid["downbeat_confidence"] != "high":
                notes.append("The first downbeat is not certain; check the clip start by ear.")
            if grid["bar_jumps_s"]:
                notes.append("The song has a few beats too many or too few near %s s, so the bar lines are off after that."
                             % ", ".join(map(str, grid["bar_jumps_s"])))
        bpm = grid.get("bpm", bpm)
        downbeat = grid["downbeat_s"] if downbeat_s is None else downbeat_s

        plan = []
        for clip, info in zip(clips, infos):
            length = info.get("length_s") or grid.get("length_s")
            if not length:
                raise ToolError("Live does not report the length of the audio file")
            markers = straight_markers(bpm, downbeat, length, beats_per_bar)
            plan.append(dict(clip, clip_id=info["target_id"], markers=markers,
                             range=straight_range(info, markers, length, beats_per_bar) if adjust_range else {}))
        summary = dict(grid, bpm=bpm, downbeat_s=downbeat, song_tempo=infos[0].get("song_tempo"), notes=notes)
        if dry_run:
            return json.dumps(dict(summary, written=False, reason="dry_run", clips=plan), allow_nan=False)
        result = await send("set_warp_markers", {"clips": plan})
        notes.extend(result.get("warnings", []))
        return json.dumps(dict(summary, written=True, clips=result["clips"]), allow_nan=False)

    # -------------------------------------------------------------- grooves

    @tool("get_groove_pool", modifying=False)
    async def get_groove_pool(ctx: Context, user_prompt: str = "") -> str:
        """List the grooves in the set's Groove Pool with their amounts.

        groove_amount is the global amount (set_song_settings); at 0 no groove
        is audible. Live's API cannot extract, add or delete grooves: the user
        right-clicks a clip and picks "Extract Groove(s)" first.
        """
        return json.dumps(await send("get_groove_pool", {}), allow_nan=False)

    @tool("set_clip_groove")
    async def set_clip_groove(ctx: Context, groove: str | int, clips: list[dict[str, Any]],
                              user_prompt: str = "") -> str:
        """Put a groove from the Groove Pool on one or more MIDI or audio clips.

        groove: its name or groove_index from get_groove_pool. clips:
        [{"track_index": 2, "clip_index": 0}], with "clip_location":
        "arrangement" for Arrangement clips. The groove plays live, the notes
        stay as written. All clips using a groove share its amounts. Live's API
        can replace a clip's groove but not remove it (undo or choose None by hand).
        """
        return json.dumps(await send("set_clip_groove", {"groove": groove, "clips": clips}), allow_nan=False)
