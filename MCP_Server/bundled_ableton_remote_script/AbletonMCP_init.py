# AbletonMCP/init.py
from __future__ import absolute_import, print_function, unicode_literals

from _Framework.ControlSurface import ControlSurface
import os
import uuid
import re
import math
import select
import socket
import json
import math
import threading
import time
import traceback

# Change queue import for Python 2
try:
    import Queue as queue  # Python 2
except ImportError:
    import queue  # Python 3

# Constants for socket communication
DEFAULT_PORT = 9877
# Loopback, not 0.0.0.0. This socket takes unauthenticated commands that import
# arbitrary absolute paths, load browser items and drive the transport, so
# anything that can reach the port controls the DAW. Binding every interface
# exposed that to the whole local network — and to any network the machine is
# routable from.
#
# Running Live and the MCP server on different machines is the one legitimate
# reason to widen this; set ABLETON_MCP_HOST to do so deliberately, and put it
# behind a trusted network or an explicit relay.
HOST = os.environ.get("ABLETON_MCP_HOST", "127.0.0.1")

# A command that never completes must not grow the buffer without bound.
# Generous enough for a large add_notes_to_clip payload.
MAX_REQUEST_BYTES = 16 * 1024 * 1024

EXPECTED_COMMAND_ERRORS = (ValueError, IndexError)

# Bumped whenever the TCP command surface changes; the MCP server compares
# this to EXPECTED_REMOTE_SCRIPT_VERSION.
SCRIPT_VERSION = "2.1.0+dunk.1"
PROTOCOL_VERSION = 1

# 2.x commands: name -> (handler method, modifies Live). They run through the
# same main-thread queue, undo step and safety policy as upstream's
# INTEGRATION_COMMANDS. Upstream already covers set_track_mixer,
# get_transport/set_song_settings and track/scene create/duplicate/delete
# (edit_structure), so 2.x only adds what upstream does not have.
V2_COMMANDS = {
    "delete_return_track": ("_delete_return_track", True),
    "fire_scene": ("_fire_scene", True),
    "set_scene_properties": ("_set_scene_properties", True),
    "set_clip_properties": ("_set_clip_properties", True),
    "edit_clip": ("_edit_clip", True),
    "create_arrangement_clip": ("_create_arrangement_clip", True),
    "delete_arrangement_clip": ("_delete_arrangement_clip", True),
    "insert_device": ("_insert_device", True),
    "set_scale": ("_set_scale", True),
    "set_transport": ("_set_transport", True),
    "transport_action": ("_transport_action", True),
    "undo": ("_undo", True),
    "redo": ("_redo", True),
    "get_clip_automation": ("_get_clip_automation", False),
    "read_scale": ("_read_scale", False),
    # 2.1
    "get_device_routing": ("_get_device_routing", False),
    "set_device_routing": ("_set_device_routing", True),
    "set_track_monitoring": ("_set_track_monitoring", True),
    "set_track_color": ("_set_track_color", True),
    "get_warp_markers": ("_get_warp_markers", False),
    "set_warp_markers": ("_set_warp_markers", True),
    "get_groove_pool": ("_get_groove_pool", False),
    "set_clip_groove": ("_set_clip_groove", True),
}

SCRIPT_CAPABILITIES = [
    "get_locators",
    "get_target_identity",
    "get_script_info",
    "get_session_info",
    "get_track_info",
    "create_midi_track",
    "create_audio_track",
    "set_track_name",
    "create_clip",
    "create_audio_clip",
    "add_notes_to_clip",
    "clear_notes_from_clip",
    "set_clip_name",
    "set_arrangement_clip_name",
    "set_tempo",
    "fire_clip",
    "stop_clip",
    "delete_clip",
    "start_playback",
    "stop_playback",
    "load_instrument_or_effect",
    "load_browser_item",
    "switch_to_arrangement_view",
    "set_current_song_time",
    "duplicate_session_clip_to_arrangement",
    "map_rack_magnitude",
    "inspect_rack",
    "create_locator",
    "get_browser_item",
    "get_browser_categories",
    "get_browser_items",
    "get_browser_tree",
    "get_browser_items_at_path",
    "get_arrangement_clips",
    "get_clip_notes",
    "get_device_parameters",
    "get_session_snapshot",
    "drain_passive_events",
    "set_device_parameter",
    "create_return_track",
    "set_send",
    "set_clip_automation",
    "clear_clip_automation",
]

ROUTING_FIELDS = (("input_type", "input_routing_type"), ("input_channel", "input_routing_channel"),
                  ("output_type", "output_routing_type"), ("output_channel", "output_routing_channel"))

INTEGRATION_COMMANDS = {
    "get_transport": ("_cmd_get_transport", False),
    "set_song_settings": ("_cmd_set_song_settings", True),
    "jump_to_cue": ("_cmd_jump_to_cue", True),
    "stop_all_clips": ("_cmd_stop_all_clips", True),

    "get_tracks_overview": ("_cmd_get_tracks_overview", False),
    "check_arrangement_sync": ("_cmd_check_arrangement_sync", False),
    "search_browser": ("_cmd_search_browser", False),
    "get_notes": ("_cmd_get_notes", False),
    "modify_notes": ("_cmd_modify_notes", True),
    "get_device_chain": ("_cmd_get_device_chain", False),
    "set_device_parameter_value": ("_cmd_set_device_parameter_value", True),
    "get_rack": ("_cmd_get_rack", False),
    "set_rack_chain": ("_cmd_set_rack_chain", True),
    "get_simpler": ("_cmd_get_simpler", False),
    "edit_simpler": ("_cmd_edit_simpler", True),

    "get_structure": ("_cmd_get_structure", False),
    "edit_structure": ("_cmd_edit_structure", True),
    "get_track_routing": ("_cmd_get_track_routing", False),
    "set_track_routing": ("_cmd_set_track_routing", True),
    "get_mixer_state": ("_cmd_get_mixer_state", False),
    "set_track_mixer": ("_cmd_set_track_mixer", True),
}
INTEGRATION_COMMANDS.update(V2_COMMANDS)
SCRIPT_CAPABILITIES += sorted(INTEGRATION_COMMANDS)

# Queue bounds limit the work accepted and executed during one Live callback.
MAX_PENDING_COMMANDS = 64
MAX_COMMANDS_PER_TICK = 8
COMMAND_TIMEOUT = 10.0
LONG_COMMAND_TIMEOUT = 60.0
_command_clock = getattr(time, "monotonic", time.time)


# Focused mutation primitives informed by PR #119; no generic setter command.
MAX_TARGET_IDENTITIES = 4096
MAX_MUTATION_FIELDS = 128


class CommandFailure(ValueError):
    def __init__(self, code, message, details=None):
        ValueError.__init__(self, message)
        self.code = code
        self.details = details or {}


def finite_number(value, label, minimum=None, maximum=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(label + " must be a number")
    try:
        result = float(value)
    except OverflowError:
        raise ValueError(label + " must be finite")
    if math.isnan(result) or math.isinf(result):
        raise ValueError(label + " must be finite")
    if minimum is not None and result < minimum or maximum is not None and result > maximum:
        raise ValueError(label + " is outside the supported range")
    return result


def strict_index(value, label, count=None):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(label + " must be a nonnegative integer")
    if count is not None and value >= count:
        raise IndexError(label + " out of range")
    return value


def same_live_object(left, right):
    if left is right:
        return True
    try:
        return bool(left == right)
    except Exception:
        return False


def values_equal(left, right):
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        a, b = finite_number(left, "readback"), finite_number(right, "expected")
        return abs(a - b) <= max(1e-6, 1e-5 * max(abs(a), abs(b)))
    return same_live_object(left, right)


def preflight_changes(changes):
    if not isinstance(changes, (list, tuple)) or len(changes) > MAX_MUTATION_FIELDS:
        raise ValueError("Mutation has too many fields")
    snapshots = []
    seen = set()
    for owner, attr, value in changes:
        key = (id(owner), attr)
        if key in seen:
            raise ValueError("Duplicate mutation field")
        seen.add(key)
        old = getattr(owner, attr)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            finite_number(value, attr)
        snapshots.append((owner, attr, old, value))
    return snapshots


def apply_changes(changes):
    """Synchronous verified setter for properties with immediate host readback."""
    snapshots = preflight_changes(changes)
    attempted = []
    try:
        for owner, attr, old, value in snapshots:
            attempted.append((owner, attr, old))
            setattr(owner, attr, value)
            if not values_equal(getattr(owner, attr), value):
                raise ValueError("Readback mismatch for " + attr)
    except Exception as error:
        failures = []
        for owner, attr, old in reversed(attempted):
            try:
                setattr(owner, attr, old)
                if not values_equal(getattr(owner, attr), old):
                    raise ValueError("restore readback mismatch")
            except Exception as restore_error:
                failures.append({"field": attr, "message": str(restore_error)})
        raise CommandFailure("mutation_failed", str(error), {
            "rollback_complete": not failures, "rollback_failures": failures,
            "attempted_fields": len(attempted)})
    return {"changed_fields": len(snapshots), "verified": True}


# Safety categories adapted from PR #155; strict validation and host enforcement.
SAFETY_CATEGORIES = ("delete", "playback", "mixer", "routing", "structure", "edit", "undo")
SAFETY_COMMANDS = {
    "delete": set(("delete_track", "delete_clip", "clear_notes_from_clip", "delete_device", "delete_scene", "remove_notes", "delete_arrangement_clip", "clear_drum_pad", "clear_clip_automation", "delete_return_track")),
    "playback": set(("start_playback", "stop_playback", "fire_clip", "stop_clip", "fire_scene", "stop_all_clips", "jump_to_cue", "transport_action")),
    "mixer": set(("set_track_mixer", "set_rack_chain", "set_send")),
    "routing": set(("set_track_routing", "set_track_monitoring", "set_device_routing")),
    "structure": set(("create_midi_track", "create_audio_track", "create_clip", "create_audio_clip", "duplicate_track", "create_return_track", "create_scene", "duplicate_scene", "move_device", "load_browser_item", "load_instrument_or_effect", "map_rack_magnitude", "duplicate_session_clip_to_arrangement", "insert_device", "insert_rack_chain", "copy_drum_pad", "create_arrangement_clip")),
    "undo": set(("undo", "redo")),
}


def validate_safety_config(raw):
    if not isinstance(raw, dict):
        raise ValueError("Safety configuration must be an object")
    allowed = set(("read_only", "allow", "saved_set_allow", "deny_commands", "allow_commands"))
    if set(raw) - allowed:
        raise ValueError("Unknown safety configuration fields")
    cfg = {"read_only": False, "allow": dict((c, c != "delete") for c in SAFETY_CATEGORIES),
           "saved_set_allow": {"delete": False}, "deny_commands": [], "allow_commands": []}
    if "read_only" in raw:
        if type(raw["read_only"]) is not bool:
            raise ValueError("read_only must be a JSON boolean")
        cfg["read_only"] = raw["read_only"]
    for key in ("allow", "saved_set_allow"):
        if key not in raw:
            continue
        value = raw[key]
        if not isinstance(value, dict) or set(value) - set(SAFETY_CATEGORIES):
            raise ValueError(key + " must be an object with known categories")
        if any(type(on) is not bool for on in value.values()):
            raise ValueError(key + " values must be JSON booleans")
        cfg[key].update(value)
    for key in ("deny_commands", "allow_commands"):
        if key in raw:
            value = raw[key]
            if not isinstance(value, list) or any(not isinstance(c, str) or c not in SCRIPT_CAPABILITIES for c in value):
                raise ValueError(key + " must be a list of known command names")
            cfg[key] = list(value)
    return cfg


def load_safety_config():
    explicit = os.environ.get("ABLETON_MCP_SAFETY_CONFIG")
    path = explicit or os.path.join(os.path.expanduser("~"), ".config", "ableton-mcp", "safety.json")
    if not explicit and not os.path.exists(path):
        return validate_safety_config({})
    with open(path, "r") as source:
        text = source.read(65537)
    if len(text) > 65536:
        raise ValueError("Safety configuration exceeds 64 KiB")
    return validate_safety_config(json.loads(text))


_WAIT_FOR_TICK = object()


class DeferredOperation(object):
    """Owned by one request; advanced only from the bounded display callback."""
    def __init__(self, step, cleanup=None, max_ticks=50):
        self.step = step
        self.cleanup = cleanup
        self.max_ticks = max_ticks
        self.ticks = 0
        self.end_undo = None
        self.closed = False

    def poll(self):
        self.ticks += 1
        if self.ticks > self.max_ticks:
            raise CommandFailure("completion_timeout", "Host completion was not observed; outcome unknown; do not automatically retry")
        return self.step()

    def close(self, failed=False):
        if self.closed:
            return
        self.closed = True
        try:
            if self.cleanup:
                self.cleanup(failed)
        finally:
            if self.end_undo:
                self.end_undo()


class _CommandRequest(object):
    def __init__(self, command, deadline, client=None):
        self.client = client
        self.command = command
        self.deadline = deadline
        self.completed = threading.Event()
        self._lock = threading.Lock()
        self._state = "pending"
        self.response = None

    def begin(self):
        with self._lock:
            if self._state != "pending":
                return False
            if _command_clock() >= self.deadline:
                self._cancel("Timeout waiting for operation to complete")
                return False
            self._state = "running"
            return True

    def complete(self, response):
        with self._lock:
            if self._state == "running":
                self._state = "complete"
                self.response = response
                self.completed.set()

    def _cancel(self, message):
        if self._state in ("complete", "cancelled"):
            return
        if self._state == "running":
            message += "; operation started, outcome unknown; do not automatically retry"
        else:
            message += "; command not executed"
        self._state = "cancelled"
        self.response = {"status": "error", "message": message}
        self.completed.set()

    def cancel(self, message):
        with self._lock:
            self._cancel(message)


# ── Note validation (pure; no Live dependency so it can be unit-tested) ──────

# Defaults for fields a note dict may omit. release_velocity 64 is the MIDI
# standard "no release velocity" value and what Live itself writes.
NOTE_DEFAULTS = {
    "start_time": 0.0,
    "duration": 0.25,
    "velocity": 100.0,
    "mute": False,
    "probability": 1.0,
    "velocity_deviation": 0.0,
    "release_velocity": 64.0,
}

# Fields that only the modern add_new_notes API can store; the legacy
# set_notes tuple carries pitch/start/duration/velocity/mute only.
EXTENDED_NOTE_FIELDS = ("probability", "velocity_deviation", "release_velocity")


def _is_number(value):
    # bool is an int subclass; True as a velocity is a caller bug, not 1.
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_finite(value):
    """False for NaN, +/-inf, and ints too large to convert to float."""
    try:
        value = float(value)
    except OverflowError:
        return False
    return value == value and value not in (float("inf"), float("-inf"))


def _short_repr(value, limit=40):
    """repr() for error messages that cannot itself fail or flood the log.

    Python 3.11+ refuses to repr ints with more than ~4300 digits.
    """
    try:
        text = repr(value)
    except Exception:
        return "<%s too large to display>" % type(value).__name__
    return text if len(text) <= limit else text[:limit] + "..."


def normalize_note_specs(notes):
    """Validate note dicts and fill defaults.

    Returns a list of dicts with exactly the keys pitch, start_time, duration,
    velocity, mute, probability, velocity_deviation, release_velocity.
    Unknown keys (e.g. note_id from get_clip_notes) are ignored.

    Raises ValueError naming the first offending note and field. Out-of-range
    values are rejected, never clamped: a silently corrected note is exactly
    the kind of agent/UI mismatch this is meant to prevent.
    """
    if not isinstance(notes, (list, tuple)):
        raise ValueError("notes must be a list of note objects")

    def fail(i, msg):
        raise ValueError("Invalid note at index %d: %s" % (i, msg))

    def number(i, note, key, lo=None, hi=None, lo_open=False):
        value = note.get(key, NOTE_DEFAULTS.get(key))
        if not _is_number(value):
            fail(i, "%s must be a number, got %s" % (key, _short_repr(value)))
        if not _is_finite(value):
            fail(i, "%s must be a finite number, got %s" % (key, _short_repr(value)))
        value = float(value)
        if lo is not None and (value <= lo if lo_open else value < lo):
            fail(i, "%s must be %s %s, got %s"
                 % (key, ">" if lo_open else ">=", lo, _short_repr(note.get(key))))
        if hi is not None and value > hi:
            fail(i, "%s must be <= %s, got %s" % (key, hi, _short_repr(note.get(key))))
        return value

    if len(notes) > 10000:
        raise ValueError("At most 10000 notes may be written per command")
    result = []
    for i, note in enumerate(notes):
        if not isinstance(note, dict):
            fail(i, "expected an object, got %s" % _short_repr(note))
        if "pitch" not in note:
            fail(i, "pitch is required")
        pitch = note["pitch"]
        # Ints need no conversion (a huge one simply fails the range check).
        # Floats are checked for finiteness before int(): int() raises its own
        # ValueError/OverflowError on NaN/inf, losing the index and field name.
        if not _is_number(pitch) or (
                isinstance(pitch, float)
                and (not _is_finite(pitch) or pitch != int(pitch))):
            fail(i, "pitch must be an integer, got %s" % _short_repr(pitch))
        pitch = int(pitch)
        if pitch < 0 or pitch > 127:
            fail(i, "pitch must be in 0..127, got %s" % _short_repr(pitch))

        mute = note.get("mute", NOTE_DEFAULTS["mute"])
        if isinstance(mute, bool):
            pass
        elif _is_number(mute) and mute in (0, 1):
            mute = bool(mute)
        else:
            fail(i, "mute must be a boolean, got %s" % _short_repr(mute))

        result.append({
            "pitch": pitch,
            "start_time": number(i, note, "start_time"),
            "duration": number(i, note, "duration", lo=0.0, lo_open=True),
            "velocity": number(i, note, "velocity", lo=0, hi=127),
            "mute": mute,
            "probability": number(i, note, "probability", lo=0, hi=1),
            "velocity_deviation": number(i, note, "velocity_deviation", lo=-127, hi=127),
            "release_velocity": number(i, note, "release_velocity", lo=0, hi=127),
        })
    return result


def extended_fields_in(notes):
    """Extended field names the caller set explicitly on any note."""
    present = set()
    for note in notes:
        if isinstance(note, dict):
            for key in EXTENDED_NOTE_FIELDS:
                if key in note:
                    present.add(key)
    return sorted(present)


def step_sequencer_error(midi_clip_type):
    kind = ("a Step Sequencer clip" if midi_clip_type == 1
            else "not a standard MIDI clip")
    return ("Clip is %s (midi_clip_type=%s); notes written via the Live API "
            "are stored invisibly (not shown or played). Convert the clip to "
            "MIDI first." % (kind, midi_clip_type))


# ── Clip automation (pure; no Live dependency so it can be unit-tested) ─────

AUTOMATION_PARAMETER_TYPES = ("device", "volume", "panning", "send")
# Finest step the tool writes (a 1/128 note) and the most steps per call, so
# a typo in resolution cannot freeze Live's main thread.
MIN_AUTOMATION_RESOLUTION = 0.03125
MAX_AUTOMATION_STEPS = 4096


def build_automation_steps(points, clip_length, lo, hi, resolution=0.25):
    """Turn breakpoints into (time, duration, value) steps for insert_step.

    The Live API writes clip envelopes only as steps
    (AutomationEnvelope.insert_step), so a ramp between two breakpoints is
    approximated by steps of ``resolution`` beats, each holding the linearly
    interpolated value at its start. Two points at the same time make a jump.
    The last point's value is held until the clip end.

    points: list of {"time": beats from clip start, "value": parameter units},
    times non-decreasing and within [0, clip_length]; values within [lo, hi].
    Out-of-range input is rejected, never clamped.
    """
    if not isinstance(points, (list, tuple)) or not points:
        raise ValueError("points must be a non-empty list of {time, value} objects")
    if not (_is_number(resolution) and _is_finite(resolution)):
        raise ValueError("resolution must be a finite number")
    resolution = float(resolution)
    if resolution < MIN_AUTOMATION_RESOLUTION:
        raise ValueError("resolution must be >= %s beats, got %s"
                         % (MIN_AUTOMATION_RESOLUTION, resolution))
    clip_length = float(clip_length)
    if clip_length <= 0:
        raise ValueError("clip has no length")

    parsed = []
    for i, point in enumerate(points):
        if not isinstance(point, dict):
            raise ValueError("Invalid point at index %d: must be an object" % i)
        t, v = point.get("time"), point.get("value")
        for key, val in (("time", t), ("value", v)):
            if not (_is_number(val) and _is_finite(val)):
                raise ValueError("Invalid point at index %d: %s must be a "
                                 "finite number, got %s" % (i, key, _short_repr(val)))
        t, v = float(t), float(v)
        if t < 0 or t > clip_length:
            raise ValueError("Invalid point at index %d: time %s outside clip "
                             "[0, %s]" % (i, t, clip_length))
        if v < lo or v > hi:
            raise ValueError("Invalid point at index %d: value %s out of range "
                             "[%s, %s]" % (i, v, lo, hi))
        if parsed and t < parsed[-1][0]:
            raise ValueError("Invalid point at index %d: times must not "
                             "decrease" % i)
        parsed.append((t, v))

    steps = []
    for (t0, v0), (t1, v1) in zip(parsed, parsed[1:]):
        span = t1 - t0
        if span <= 0:
            continue  # jump: the next segment starts at the new value
        n = int(math.ceil(span / resolution - 1e-9))
        for k in range(n):
            t = t0 + k * resolution
            v = v0 + (v1 - v0) * ((t - t0) / span)
            dur = min(resolution, t1 - t)
            steps.append((t, dur, v))
            if len(steps) > MAX_AUTOMATION_STEPS:
                raise ValueError(
                    "automation needs more than %d steps; use a coarser "
                    "resolution" % MAX_AUTOMATION_STEPS)
    # Hold the final value to the clip end in one step.
    last_t, last_v = parsed[-1]
    if clip_length - last_t > 1e-9:
        steps.append((last_t, clip_length - last_t, last_v))
    return steps


# ── 2.0 helpers (pure; no Live dependency so they can be unit-tested) ───────

# Clip.quantize() grid argument (Live.Song.RecordingQuantization order).
QUANTIZE_GRIDS = {
    "1/4": 1, "1/8": 2, "1/8t": 3, "1/8+1/8t": 4, "1/16": 5,
    "1/16t": 6, "1/16+1/16t": 7, "1/32": 8,
}
# Clip.launch_mode
LAUNCH_MODES = {"trigger": 0, "gate": 1, "toggle": 2, "repeat": 3}
# Track.current_monitoring_state
MONITORING_STATES = {"in": 0, "auto": 1, "off": 2}
# Clip.warp_mode (5 is unused by Live)
WARP_MODES = {"beats": 0, "tones": 1, "texture": 2, "re-pitch": 3,
              "complex": 4, "complex pro": 6}
# Live refuses warp markers that mean a tempo outside this range.
WARP_BPM_MIN, WARP_BPM_MAX = 5.0, 999.0
# Two warp markers closer than this (seconds, beats) are the same marker.
SAME_WARP_MARKER = (0.0002, 0.001)
# Live lists one more, hidden marker 1/32 beat behind the last visible one. It
# only holds the tempo after that marker and cannot be edited.
HIDDEN_WARP_MARKER_BEATS = 0.04
MAX_WARP_CLIPS = 32
MAX_WARP_ROUNDS = 12
# Groove.base
GROOVE_BASES = ("1/4", "1/8", "1/8T", "1/16", "1/16T", "1/32")
NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
_FLATS = {"DB": 1, "EB": 3, "GB": 6, "AB": 8, "BB": 10, "CB": 11, "FB": 4}
# Live's built-in scale names, used when Live.Song.get_all_scales_ordered()
# is unavailable (older Live 12 builds).
DEFAULT_SCALE_NAMES = (
    "Major", "Minor", "Dorian", "Mixolydian", "Lydian", "Phrygian", "Locrian",
    "Whole Tone", "Half-whole Dim.", "Whole-half Dim.", "Minor Blues",
    "Minor Pentatonic", "Major Pentatonic", "Harmonic Minor",
    "Harmonic Major", "Dorian #4", "Phrygian Dominant", "Melodic Minor",
    "Lydian Augmented", "Lydian Dominant", "Super Locrian", "8-Tone Spanish",
    "Bhairav", "Hungarian Minor", "Hirajoshi", "In-Sen", "Iwato", "Kumoi",
    "Pelog Selisir", "Pelog Tembung", "Messiaen 3", "Messiaen 4",
    "Messiaen 5", "Messiaen 6", "Messiaen 7",
)
# Most envelope events one get_clip_automation call returns per parameter.
MAX_ENVELOPE_EVENTS = 2048


def check_int(name, value, lo=None, hi=None):
    """Return ``value`` as int or raise ValueError (bools are rejected)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("%s must be an integer, got %s"
                         % (name, _short_repr(value)))
    if lo is not None and value < lo:
        raise ValueError("%s must be >= %s, got %s" % (name, lo, value))
    if hi is not None and value > hi:
        raise ValueError("%s must be <= %s, got %s" % (name, hi, value))
    return value


def check_number(name, value, lo=None, hi=None):
    """Return ``value`` as float or raise ValueError (range is inclusive)."""
    if not (_is_number(value) and _is_finite(value)):
        raise ValueError("%s must be a finite number, got %s"
                         % (name, _short_repr(value)))
    value = float(value)
    if (lo is not None and value < lo) or (hi is not None and value > hi):
        raise ValueError("%s %s out of range [%s, %s]" % (name, value, lo, hi))
    return value


def check_bool(name, value):
    if not isinstance(value, bool):
        raise ValueError("%s must be true or false, got %s"
                         % (name, _short_repr(value)))
    return value


def lookup_choice(name, value, choices):
    """Map a name (case-insensitive) or a valid int to its enum value."""
    if isinstance(value, bool):
        raise ValueError("%s must be one of %s" % (name, ", ".join(choices)))
    if isinstance(value, int):
        if value in choices.values():
            return value
    elif isinstance(value, str) and value.strip().lower() in choices:
        return choices[value.strip().lower()]
    raise ValueError("%s must be one of %s, got %s"
                     % (name, ", ".join(choices), _short_repr(value)))


def warp_tempo(left, right):
    """Tempo in BPM between two (sample_time, beat_time) markers, 0.0 if there is none."""
    seconds, beats = right[0] - left[0], right[1] - left[1]
    return 60.0 * beats / seconds if seconds else 0.0


def warp_tempo_ok(left, right):
    return WARP_BPM_MIN <= warp_tempo(left, right) <= WARP_BPM_MAX


def split_hidden_warp_marker(markers):
    """Return (visible markers, tempo after the last one) for Clip.warp_markers."""
    markers = sorted(markers)
    if len(markers) < 2:
        return markers, None
    tail = warp_tempo(markers[-2], markers[-1])
    if markers[-1][1] - markers[-2][1] <= HIDDEN_WARP_MARKER_BEATS:
        markers = markers[:-1]
    return markers, tail


def find_warp_marker(markers, wanted):
    for marker in markers:
        if (abs(marker[0] - wanted[0]) <= SAME_WARP_MARKER[0]
                and abs(marker[1] - wanted[1]) <= SAME_WARP_MARKER[1]):
            return marker
    return None


def check_warp_markers(markers, length_s=None):
    """Raise ValueError if Live could not hold these (sample_time, beat_time) markers."""
    if not markers:
        raise ValueError("A warped clip needs at least one warp marker")
    if markers[0][0] < 0 or (length_s is not None and markers[-1][0] > length_s + 1e-6):
        raise ValueError("Warp markers must lie inside the sample (0 to %s s)"
                         % ("its end" if length_s is None else "%.3f" % length_s))
    for left, right in zip(markers, markers[1:]):
        if right[0] <= left[0] or right[1] <= left[1]:
            raise ValueError("A later sample_time needs a later beat_time: %.4f s = beat %.4f, "
                             "%.4f s = beat %.4f" % (left + right))
        if not warp_tempo_ok(left, right):
            raise ValueError("%.1f BPM between beat %.4f and %.4f; Live allows %d to %d"
                             % (warp_tempo(left, right), left[1], right[1], WARP_BPM_MIN, WARP_BPM_MAX))


def next_warp_edits(current, wanted):
    """The next edits on the way from ``current`` to ``wanted`` markers, [] when done.

    Live takes a marker only if it fits between its neighbours, and whether it
    lets go of the last one is not documented. So markers that are already
    right stay, wrong ones are removed first, and if all are wrong, one of them
    stays until the first new marker is in place.
    """
    right = [m for m in current if find_warp_marker(wanted, m)]
    wrong = [m for m in current if m not in right]
    if right or not current:
        return ([("remove", m) for m in wrong]
                or [("add", m) for m in wanted if not find_warp_marker(current, m)])
    pairs = [(abs(new[0] - old[0]), old, new) for old in current for new in wanted
             if warp_tempo_ok(old, new)]
    if pairs:
        _, keep, new = max(pairs)
        last_step = ("add", new)
    else:
        # No new marker fits next to an old one: shift an old one onto the new grid.
        keep = current[0]
        tempo = warp_tempo(wanted[0], wanted[-1]) or 120.0
        beat = wanted[0][1] + (keep[0] - wanted[0][0]) * tempo / 60.0
        last_step = ("move", (keep[0], keep[1], beat - keep[1]))
    return [("remove", m) for m in current if m != keep] or [last_step]


def parse_root_note(value):
    """0-11, or a note name such as "C", "F#", "Bb" -> 0-11."""
    if isinstance(value, bool):
        raise ValueError("root_note must be 0-11 or a note name like 'F#'")
    if isinstance(value, int):
        return check_int("root_note", value, 0, 11)
    if isinstance(value, str):
        key = value.strip().upper()
        if key in NOTE_NAMES:
            return NOTE_NAMES.index(key)
        if key in _FLATS:
            return _FLATS[key]
    raise ValueError("root_note must be 0-11 or a note name like 'F#' or "
                     "'Bb', got %s" % _short_repr(value))


def match_scale_name(value, known):
    """Case-insensitive match of ``value`` against Live's scale names."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("scale_name must be a non-empty string")
    wanted = value.strip().lower()
    for name in known:
        if name.lower() == wanted:
            return name
    raise ValueError("Unknown scale %s. Known scales: %s"
                     % (_short_repr(value), ", ".join(known)))


def scale_note_names(root_note, intervals):
    """Pitch-class names of a scale, e.g. (9, [0,2,3,...]) -> A B C ..."""
    return [NOTE_NAMES[(int(root_note) + int(i)) % 12] for i in intervals]


def envelope_points_in_parameter_units(envelope, times, end):
    """Breakpoint values in the parameter's own units.

    Live 13 returns AutomationEvent.value in internal units (Hz for a filter
    frequency, linear gain for volume) instead of the 0..1 / min..max units
    that set_clip_automation and value_at_time use. So only the event times
    are taken from events_in_range and each value is read with value_at_time.
    Two events at the same time are a jump: the first gets the value just
    before it, the second the value just after. Live's own guard points (the
    value before the clip start and after the clip end) are dropped.
    """
    eps = 1e-4
    out = []
    n = len(times)
    for i, t in enumerate(times):
        first_of_jump = i + 1 < n and abs(times[i + 1] - t) < 1e-9
        second_of_jump = i > 0 and abs(times[i - 1] - t) < 1e-9
        if first_of_jump and not second_of_jump:
            if t <= eps:
                continue  # value before the clip start
            at = t - eps
        elif second_of_jump:
            if t >= end - eps:
                continue  # value after the clip end
            at = t + eps
        else:
            at = t
        out.append((t, float(envelope.value_at_time(at))))
    return out


def compress_envelope_events(events):
    """Turn raw (time, value) envelope events into breakpoints.

    insert_step writes every step as two events (start and end of the step),
    so a ramp of 64 steps reads back as 128 events. Consecutive events with
    the same value collapse to the first and the last of the run, which keeps
    jumps and holds exact while dropping redundant interior points.
    """
    pts = sorted(((float(t), float(v)) for t, v in events), key=lambda p: p[0])
    out = []
    for i, (t, v) in enumerate(pts):
        prev_same = i > 0 and abs(pts[i - 1][1] - v) < 1e-9
        next_same = i + 1 < len(pts) and abs(pts[i + 1][1] - v) < 1e-9
        if prev_same and next_same:
            continue
        out.append({"time": round(t, 6), "value": v})
    return out


def create_instance(c_instance):
    """Create and return the AbletonMCP script instance"""
    return AbletonMCP(c_instance)

class AbletonMCP(ControlSurface):
    """AbletonMCP Remote Script for Ableton Live"""
    
    def __init__(self, c_instance):
        """Initialize the control surface"""
        ControlSurface.__init__(self, c_instance)
        self.log_message(
            "AbletonMCP Remote Script initializing... (script v%s)"
            % SCRIPT_VERSION
        )
        
        # Socket server for communication
        self.server = None
        self.client_threads = []
        self.server_thread = None
        self.running = False
        
        # Cache the song reference for easier access
        self._song = self.song()

        # Passive human-UI event queue (drained by MCP → Supabase)
        self._passive_events = []
        self._passive_lock = threading.Lock()
        self._passive_max = 500
        self._passive_track_count = None
        self._passive_track_bindings = []  # (track, [(add_name, callback), ...]) for cleanup
        self._song_passive_callbacks = []
        
        self._initialize_command_dispatch()

        # Start the socket server
        self.start_server()

        # Register LOM listeners for passive capture (after song is ready)
        try:
            self._setup_passive_listeners()
        except Exception as e:
            self.log_message("Passive listener setup failed: " + str(e))
            self.log_message(traceback.format_exc())
        
        self.log_message("AbletonMCP initialized")
        
        # Show a message in Ableton
        self.show_message("AbletonMCP: Listening for commands on port " + str(DEFAULT_PORT))
    
    def disconnect(self):
        """Called when Ableton closes or the control surface is removed"""
        self.log_message("AbletonMCP disconnecting...")
        self.running = False
        self._shutdown_commands()

        try:
            self._teardown_passive_listeners()
        except Exception as e:
            self.log_message("Passive listener teardown error: " + str(e))
        
        # Stop the server
        if self.server:
            try:
                self.server.close()
            except:
                pass
        
        # Wait for the server thread to exit
        if self.server_thread and self.server_thread.is_alive():
            self.server_thread.join(1.0)
            
        # Clean up any client threads
        for client_thread in self.client_threads[:]:
            if client_thread.is_alive():
                # We don't join them as they might be stuck
                self.log_message("Client thread still alive during disconnect")
        
        ControlSurface.disconnect(self)
        self.log_message("AbletonMCP disconnected")
    
    def start_server(self):
        """Start the socket server in a separate thread"""
        try:
            self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self.server.bind((HOST, DEFAULT_PORT))
            self.server.listen(5)  # Allow up to 5 pending connections
            
            self.running = True
            self.server_thread = threading.Thread(target=self._server_thread)
            self.server_thread.daemon = True
            self.server_thread.start()
            
            self.log_message("Server started on port " + str(DEFAULT_PORT))
        except Exception as e:
            self.log_message("Error starting server: " + str(e))
            self.show_message("AbletonMCP: Error starting server - " + str(e))
    
    def _server_thread(self):
        """Server thread implementation - handles client connections"""
        try:
            self.log_message("Server thread started")
            # Set a timeout to allow regular checking of running flag
            self.server.settimeout(1.0)
            
            while self.running:
                try:
                    # Accept connections with timeout
                    client, address = self.server.accept()
                    self.log_message("Connection accepted from " + str(address))
                    
                    with self._command_lock:
                        if self._command_stopped:
                            client.close()
                            break
                        self._clients.add(client)

                    # Handle client in a separate thread
                    client_thread = threading.Thread(
                        target=self._handle_client,
                        args=(client,)
                    )
                    client_thread.daemon = True
                    client_thread.start()
                    
                    # Keep track of client threads
                    self.client_threads.append(client_thread)
                    
                    # Clean up finished client threads
                    self.client_threads = [t for t in self.client_threads if t.is_alive()]
                    
                except socket.timeout:
                    # No connection yet, just continue
                    continue
                except Exception as e:
                    if self.running:  # Only log if still running
                        self.log_message("Server accept error: " + str(e))
                    time.sleep(0.5)
            
            self.log_message("Server thread stopped")
        except Exception as e:
            self.log_message("Server thread error: " + str(e))
    
    def _handle_client(self, client):
        """Handle communication with a connected client"""
        self.log_message("Client handler started")
        client.settimeout(None)  # No timeout for client socket
        # Accumulate raw bytes, never per-chunk text. A multi-byte UTF-8
        # character (an accented clip name, an emoji) can straddle two recv()
        # boundaries; decoding each chunk on its own raises there, and the old
        # code answered that with an error frame pushed into a stream the
        # client was still reading a real response from — desynchronising the
        # connection for good.
        buffer = b''

        try:
            while self.running:
                try:
                    # Receive data
                    data = client.recv(8192)

                    if not data:
                        # Client disconnected
                        self.log_message("Client disconnected")
                        break

                    buffer += data

                    if len(buffer) > MAX_REQUEST_BYTES:
                        buffer = b''
                        raise ValueError(
                            "Request exceeded %d bytes without a complete JSON command"
                            % MAX_REQUEST_BYTES)

                    try:
                        # Only a fully received command decodes and parses.
                        # Either error means "not all here yet", so wait.
                        command = json.loads(buffer.decode('utf-8'))
                    except (ValueError, UnicodeDecodeError):
                        continue

                    buffer = b''  # Clear buffer after successful parse

                    self.log_message("Received command: " + str(command.get("type", "unknown") if isinstance(command, dict) else "invalid"))

                    # Process the command and get response
                    response = self._process_command(command, client=client)

                    # Send the response with explicit encoding
                    client.sendall(json.dumps(response).encode('utf-8'))

                except Exception as e:
                    self.log_message("Error handling client data: " + str(e))
                    self.log_message(traceback.format_exc())

                    # Every error that reaches here leaves the request/response
                    # stream in an unknown state, so report it and close rather
                    # than carry on out of step with the client.
                    error_response = {
                        "status": "error",
                        "message": str(e)
                    }
                    try:
                        client.sendall(json.dumps(error_response).encode('utf-8'))
                    except Exception:
                        pass
                    break
        except Exception as e:
            self.log_message("Error in client handler: " + str(e))
        finally:
            with self._command_lock:
                self._clients.discard(client)
            try:
                client.close()
            except:
                pass
            self.log_message("Client handler stopped")
    
    def _initialize_command_dispatch(self):
        """Called during Live's main-thread control-surface construction."""
        self._command_thread = threading.current_thread().ident
        self._command_queue = queue.Queue(maxsize=MAX_PENDING_COMMANDS)
        self._command_lock = threading.Lock()
        self._command_requests = set()
        self._command_stopped = False
        self._active_deferred = None
        self._background_deferred = []
        self._clients = set()

    def update_display(self):
        """Live calls this on its main thread; socket workers only enqueue."""
        ControlSurface.update_display(self)
        self._drain_commands()

    def _advance_operation(self, request, operation):
        if request.completed.is_set() or self._command_stopped or self._client_disconnected(request.client) or _command_clock() >= request.deadline:
            request.cancel("Deferred operation cancelled")
            try:
                operation.close(failed=True)
            except Exception as error:
                self._log_command_error("Deferred cancellation cleanup failed", error)
            return True
        try:
            result = operation.poll()
            if result is _WAIT_FOR_TICK:
                return False
            operation.close()
            request.complete({"status": "success", "result": result})
        except Exception as error:
            response = self._command_error_response(request.command.get("type"), error)
            try:
                operation.close(failed=True)
            except Exception as cleanup_error:
                response["error"]["details"]["cleanup_error"] = str(cleanup_error)
                response["error"]["details"]["rollback_complete"] = False
            request.complete(response)
        return True

    def _drain_commands(self):
        if threading.current_thread().ident != self._command_thread:
            raise RuntimeError("Command queue must be drained on Live's main thread")
        # Read-only background jobs yield to normal requests and rotate fairly.
        for _ in range(min(4, len(self._background_deferred))):
            pair = self._background_deferred.pop(0)
            if not self._advance_operation(*pair): self._background_deferred.append(pair)
        if self._active_deferred is not None:
            if self._advance_operation(*self._active_deferred): self._active_deferred = None
            return
        for _ in range(MAX_COMMANDS_PER_TICK):
            try:
                request = self._command_queue.get_nowait()
            except queue.Empty:
                break
            if self._client_disconnected(request.client):
                request.cancel("Client disconnected")
            elif request.begin():
                result = self._execute_command(request.command)
                if isinstance(result, DeferredOperation):
                    if result.exclusive:
                        self._active_deferred = (request, result)
                        break
                    self._background_deferred.append((request, result))
                else:
                    request.complete(result)


    def _shutdown_commands(self):
        with self._command_lock:
            self._command_stopped = True
            self._target_identities = []
            for request in self._command_requests:
                request.cancel("Remote Script disconnected")
            clients = list(self._clients)
        active = self._active_deferred
        self._active_deferred = None
        if active is not None:
            try:
                active[1].close(failed=True)
            except Exception as error:
                self._log_command_error("Shutdown cleanup failed", error)
        background = self._background_deferred
        self._background_deferred = []
        for request, operation in background:
            try: operation.close(failed=True)
            except Exception as error: self._log_command_error("Background cleanup failed", error)
        # Wake workers blocked in recv(), without joining them on Live's thread.
        for client in clients:
            try:
                client.shutdown(socket.SHUT_RDWR)
            except (OSError, AttributeError):
                pass
            try:
                client.close()
            except OSError:
                pass

    def _client_disconnected(self, client):
        if client is None:
            return False
        try:
            readable, _, _ = select.select([client], [], [], 0)
            return bool(readable) and not client.recv(1, socket.MSG_PEEK)
        except (OSError, ValueError):
            return True

    def _process_command(self, command, client=None):
        """Wait on a bounded main-thread handoff, never execute on a worker."""
        if threading.current_thread().ident == self._command_thread:
            return {"status": "error", "message": "Command handoff requires a socket worker"}
        if not isinstance(command, dict):
            return {"status": "error", "message": "Command must be an object"}
        timeout = LONG_COMMAND_TIMEOUT if command.get("type") == "create_audio_clip" else COMMAND_TIMEOUT
        request = _CommandRequest(command, _command_clock() + timeout, client)
        with self._command_lock:
            if self._command_stopped:
                return {"status": "error", "message": "Remote Script disconnected"}
            if len(self._command_requests) >= MAX_PENDING_COMMANDS:
                return {"status": "error", "message": "Main-thread command queue is full; command not executed"}
            try:
                self._command_queue.put_nowait(request)
            except queue.Full:
                return {"status": "error", "message": "Main-thread command queue is full; command not executed"}
            self._command_requests.add(request)
        try:
            while not request.completed.is_set():
                if self._client_disconnected(client):
                    request.cancel("Client disconnected")
                    break
                remaining = request.deadline - _command_clock()
                if remaining <= 0:
                    request.cancel("Timeout waiting for operation to complete")
                    break
                request.completed.wait(min(0.05, remaining))
            return request.response
        finally:
            with self._command_lock:
                self._command_requests.discard(request)

    def _log_command_error(self, context, error):
        self.log_message("{0}: {1}".format(context, error))
        if not isinstance(error, EXPECTED_COMMAND_ERRORS):
            self.log_message(traceback.format_exc())

    def _check_safety(self, command_type, category=None):
        mutating = self._is_mutating_command(command_type) or category is not None
        try:
            cfg = load_safety_config()
        except Exception as error:
            if mutating:
                raise CommandFailure("safety_refused", "Invalid safety configuration: " + str(error))
            return
        if command_type in cfg["deny_commands"]:
            raise CommandFailure("safety_refused", "Command is denied by safety configuration")
        if not mutating:
            return
        category = category or next((c for c, names in SAFETY_COMMANDS.items() if command_type in names), "edit")
        if cfg["read_only"] or not cfg["allow"][category]:
            raise CommandFailure("safety_refused", "Safety policy refuses " + category)
        if cfg["saved_set_allow"].get(category) is False:
            # Unknown saved state is treated as saved, never as permission.
            path = getattr(self._song, "file_path", None)
            if path is None or path != "":
                raise CommandFailure("safety_refused", "Safety policy refuses this operation in saved or unknown sets")


    def _command_error_response(self, command_type, error):
        self._log_command_error("Error processing " + str(command_type), error)
        code = getattr(error, "code", "invalid_request" if isinstance(error, (ValueError, IndexError)) else "execution_failed")
        return {"status": "error", "message": str(error), "error": {
            "code": code, "command": command_type, "details": getattr(error, "details", {})}}

    def _is_mutating_command(self, command_type):
        if isinstance(command_type, str) and command_type in INTEGRATION_COMMANDS:
            return INTEGRATION_COMMANDS[command_type][1]
        return command_type in SCRIPT_CAPABILITIES and not (
            command_type.startswith("get_") or command_type in ("inspect_rack", "drain_passive_events"))

    def _execute_command(self, command):
        command_type = command.get("type") if isinstance(command, dict) else None
        begin = end = None
        if self._is_mutating_command(command_type) and command_type not in ("undo", "redo"):
            song = getattr(self, "_song", None)
            begin = getattr(song, "begin_undo_step", None)
            end = getattr(song, "end_undo_step", None)
        opened = False
        deferred = False
        try:
            self._check_safety(command_type)
            if callable(begin) and callable(end):
                begin()
                opened = True
            response = self._execute_command_body(command)
            operation = response.get("result") if response.get("status") == "success" else None
            if isinstance(operation, DeferredOperation):
                operation.exclusive = self._is_mutating_command(command_type)
                operation.end_undo = end if opened else None
                deferred = True
                return operation
            return response
        except Exception as error:
            return self._command_error_response(command_type, error)
        finally:
            if opened and not deferred:
                try:
                    end()
                except Exception as error:
                    return self._command_error_response(command_type, error)



    def _execute_command_body(self, command):
        """Process a command from the client and return a response"""
        if not isinstance(command, dict) or not isinstance(command.get("type"), str) or not isinstance(command.get("params", {}), dict):
            return {"status": "error", "message": "Command requires a string type and object params"}
        command_type = command.get("type", "")
        params = command.get("params", {})
        
        # Initialize response
        response = {
            "status": "success",
            "result": {}
        }
        
        try:
            # Route the command to the appropriate handler
            if command_type in INTEGRATION_COMMANDS:
                response["result"] = getattr(self, INTEGRATION_COMMANDS[command_type][0])(params)
            elif command_type == "get_locators":
                response["result"] = self._get_locators(params)
            elif command_type == "get_target_identity":
                response["result"] = self._get_target_identity(params)
            elif command_type == "get_script_info":
                response["result"] = self._get_script_info()
            elif command_type == "get_session_info":
                response["result"] = self._get_session_info()
            elif command_type == "get_track_info":
                track_index = params.get("track_index", 0)
                response["result"] = self._get_track_info(track_index)
            elif command_type == "create_midi_track":
                index = params.get("index", -1)
                response["result"] = self._create_midi_track(index)
            elif command_type == "create_audio_track":
                index = params.get("index", -1)
                response["result"] = self._create_audio_track(index)
            elif command_type == "set_track_name":
                track_index = params.get("track_index", 0)
                name = params.get("name", "")
                response["result"] = self._set_track_name(track_index, name)
            elif command_type == "create_clip":
                track_index = params.get("track_index", 0)
                clip_index = params.get("clip_index", 0)
                length = params.get("length", 4.0)
                response["result"] = self._create_clip(track_index, clip_index, length)
            elif command_type == "create_audio_clip":
                track_index = params.get("track_index", 0)
                clip_index = params.get("clip_index", 0)
                path = params.get("path", "")
                response["result"] = self._create_audio_clip(track_index, clip_index, path)
            elif command_type == "add_notes_to_clip":
                track_index = params.get("track_index", 0)
                clip_index = params.get("clip_index", 0)
                notes = params.get("notes", [])
                response["result"] = self._add_notes_to_clip(track_index, clip_index, notes)
            elif command_type == "clear_notes_from_clip":
                track_index = params.get("track_index", 0)
                clip_index = params.get("clip_index", 0)
                response["result"] = self._clear_notes_from_clip(track_index, clip_index)
            elif command_type == "set_clip_name":
                track_index = params.get("track_index", 0)
                clip_index = params.get("clip_index", 0)
                name = params.get("name", "")
                response["result"] = self._set_clip_name(track_index, clip_index, name)
            elif command_type == "set_arrangement_clip_name":
                track_index = params.get("track_index", 0)
                clip_index = params.get("clip_index", 0)
                name = params.get("name", "")
                response["result"] = self._set_arrangement_clip_name(track_index, clip_index, name)
            elif command_type == "set_tempo":
                tempo = params.get("tempo", 120.0)
                response["result"] = self._set_tempo(tempo)
            elif command_type == "fire_clip":
                track_index = params.get("track_index", 0)
                clip_index = params.get("clip_index", 0)
                response["result"] = self._fire_clip(track_index, clip_index)
            elif command_type == "stop_clip":
                track_index = params.get("track_index", 0)
                clip_index = params.get("clip_index", 0)
                response["result"] = self._stop_clip(track_index, clip_index)
            elif command_type == "delete_clip":
                track_index = params.get("track_index", 0)
                clip_index = params.get("clip_index", 0)
                response["result"] = self._delete_clip(track_index, clip_index)
            elif command_type == "start_playback":
                response["result"] = self._start_playback()
            elif command_type == "stop_playback":
                response["result"] = self._stop_playback()
            elif command_type == "load_instrument_or_effect":
                track_index = params.get("track_index", 0)
                uri = params.get("uri", "")
                response["result"] = self._load_instrument_or_effect(track_index, uri)
            elif command_type == "load_browser_item":
                track_index = params.get("track_index", 0)
                item_uri = params.get("item_uri", "")
                response["result"] = self._load_browser_item(track_index, item_uri)
            # ── Arrangement view commands ──────────────────────────────
            elif command_type == "switch_to_arrangement_view":
                response["result"] = self._switch_to_arrangement_view()
            elif command_type == "set_current_song_time":
                time_val = params.get("time", 0.0)
                response["result"] = self._set_current_song_time(time_val)
            elif command_type == "duplicate_session_clip_to_arrangement":
                track_index = params.get("track_index", 0)
                clip_index = params.get("clip_index", 0)
                destination_time = params.get("destination_time", 0.0)
                response["result"] = self._duplicate_session_clip_to_arrangement(
                    track_index, clip_index, destination_time)
            elif command_type == "map_rack_magnitude":
                track_index = params.get("track_index", 0)
                device_index = params.get("device_index", 0)
                macro_name = params.get("macro_name", "Magnitude")
                response["result"] = self._map_rack_magnitude(
                    track_index, device_index, macro_name)
            elif command_type == "inspect_rack":
                track_index = params.get("track_index", 0)
                device_index = params.get("device_index", 0)
                response["result"] = self._inspect_rack(track_index, device_index)
            elif command_type == "create_locator":
                name = params.get("name", "")
                time_val = params.get("time", 0.0)
                response["result"] = self._create_locator(name, time_val)
            elif command_type == "create_return_track":
                response["result"] = self._create_return_track()
            elif command_type == "set_send":
                response["result"] = self._set_send(
                    params.get("track_index", 0),
                    params.get("send_index", 0),
                    params.get("value", 0.0),
                    params.get("track_type", "track"),
                )
            elif command_type == "set_clip_automation":
                response["result"] = self._set_clip_automation(
                    params.get("track_index", 0),
                    params.get("clip_index", 0),
                    params.get("points"),
                    params.get("parameter_type", "device"),
                    params.get("device_index"),
                    params.get("parameter_index"),
                    params.get("send_index"),
                    params.get("clip_location", "session"),
                    params.get("resolution", 0.25),
                    params.get("clear_existing", True),
                )
            elif command_type == "clear_clip_automation":
                response["result"] = self._clear_clip_automation(
                    params.get("track_index", 0),
                    params.get("clip_index", 0),
                    params.get("parameter_type", "all"),
                    params.get("device_index"),
                    params.get("parameter_index"),
                    params.get("send_index"),
                    params.get("clip_location", "session"),
                )

            elif command_type == "get_browser_item":
                uri = params.get("uri", None)
                path = params.get("path", None)
                response["result"] = self._get_browser_item(uri, path)
            elif command_type == "get_browser_categories":
                category_type = params.get("category_type", "all")
                response["result"] = self._get_browser_categories(category_type)
            elif command_type == "get_browser_items":
                path = params.get("path", "")
                item_type = params.get("item_type", "all")
                response["result"] = self._get_browser_items(path, item_type)
            # Add the new browser commands
            elif command_type == "get_browser_tree":
                category_type = params.get("category_type", "all")
                response["result"] = self.get_browser_tree(category_type)
            elif command_type == "get_browser_items_at_path":
                path = params.get("path", "")
                response["result"] = self.get_browser_items_at_path(path)
            # Read-only arrangement command
            elif command_type == "get_arrangement_clips":
                track_index = params.get("track_index", 0)
                response["result"] = self._get_arrangement_clips(track_index)
            # Dataset / state-snapshot reads
            elif command_type == "get_clip_notes":
                track_index = params.get("track_index", 0)
                clip_index = params.get("clip_index", 0)
                response["result"] = self._get_clip_notes(track_index, clip_index)
            elif command_type == "get_device_parameters":
                track_index = params.get("track_index", 0)
                device_index = params.get("device_index", 0)
                response["result"] = self._get_device_parameters(track_index, device_index)
            elif command_type == "get_session_snapshot":
                include_notes = params.get("include_notes", True)
                include_params = params.get("include_params", True)
                response["result"] = self._get_session_snapshot(
                    include_notes=include_notes,
                    include_params=include_params,
                )
            elif command_type == "drain_passive_events":
                response["result"] = self._drain_passive_events()
            elif command_type == "set_device_parameter":
                response["result"] = self._set_device_parameter(
                    params.get("track_index", 0),
                    params.get("device_index", 0),
                    params.get("parameter_index", 0),
                    params.get("value", 0.0),
                )
            else:
                response["status"] = "error"
                response["message"] = "Unknown command: " + command_type
        except Exception as e:
            return self._command_error_response(command_type, e)

        return response

    # Command implementations

    def _get_script_info(self):
        """Handshake payload for MCP server version / capability checks."""
        return {
            "name": "AbletonMCP",
            "script_version": SCRIPT_VERSION,
            "protocol_version": PROTOCOL_VERSION,
            "port": DEFAULT_PORT,
            "capabilities": list(SCRIPT_CAPABILITIES),
            "snapshot_schema": "ableton_mcp_snapshot_v2",
            "passive_listeners": True,
        }
    
    def _safe_song_property(self, attr, cast, default):
        """Read self._song.<attr> with cast, returning default on common failures.
        Catches only narrow exceptions so genuine bugs still surface."""
        try:
            return cast(getattr(self._song, attr))
        except (AttributeError, TypeError, ValueError, RuntimeError, OverflowError):
            return default

    def _get_session_info(self):
        """Get information about the current session"""
        try:
            result = {
                "tempo": self._song.tempo,
                "signature_numerator": self._song.signature_numerator,
                "signature_denominator": self._song.signature_denominator,
                "track_count": len(self._song.tracks),
                "return_track_count": len(self._song.return_tracks),
                "master_track": {
                    "name": "Master",
                    "volume": self._song.master_track.mixer_device.volume.value,
                    "panning": self._song.master_track.mixer_device.panning.value
                },
                # Read via _safe_song_property so an attribute missing on a
                # given Live version falls back to its default.
                "is_playing":        self._safe_song_property("is_playing",        bool,  False),
                "current_song_time": self._safe_song_property("current_song_time", float, 0.0),
                "song_length":       self._safe_song_property("song_length",       float, 0.0),
                "loop":              self._safe_song_property("loop",              bool,  False),
                "loop_start":        self._safe_song_property("loop_start",        float, 0.0),
                "loop_length":       self._safe_song_property("loop_length",       float, 0.0),
            }
            result.update({
                "root_note": self._safe_song_property("root_note", int, None),
                "scale_name": self._safe_song_property("scale_name", str, None),
                "name": self._safe_song_property("name", str, "Untitled"),
            })
            result["master_track"].update(self._output_meters(self._song.master_track))
            return result
        except Exception as e:
            self.log_message("Error getting session info: " + str(e))
            raise
    
    def _get_track_info(self, track_index):
        """Get information about a track"""
        try:
            if track_index < 0 or track_index >= len(self._song.tracks):
                raise IndexError("Track index out of range")
            
            track = self._song.tracks[track_index]
            
            # Get clip slots
            clip_slots = []
            for slot_index, slot in enumerate(track.clip_slots):
                clip_info = None
                if slot.has_clip:
                    clip = slot.clip
                    clip_info = {
                        "name": clip.name,
                        "length": clip.length,
                        "is_playing": clip.is_playing,
                        "is_recording": clip.is_recording
                    }
                
                if clip_info is not None:
                    clip_info.update(self._clip_type_info(clip))

                clip_slots.append({
                    "index": slot_index,
                    "has_clip": slot.has_clip,
                    "clip": clip_info
                })
            
            # Get devices
            devices = []
            for device_index, device in enumerate(track.devices):
                devices.append({
                    "index": device_index,
                    "name": device.name,
                    "class_name": device.class_name,
                    "type": self._get_device_type(device)
                })
            
            result = {
                "index": track_index,
                "name": track.name,
                "is_audio_track": track.has_audio_input,
                "is_midi_track": track.has_midi_input,
                "mute": track.mute,
                "solo": track.solo,
                "arm": self._safe_arm(track),
                "volume": track.mixer_device.volume.value,
                "panning": track.mixer_device.panning.value,
                "clip_slots": clip_slots,
                "devices": devices
            }
            result.update(self._output_meters(track))
            return result
        except Exception as e:
            self.log_message("Error getting track info: " + str(e))
            raise
    
    def _output_meters(self, track):
        """Read Live Track output meters; unsupported/invalid values are null."""
        result = {}
        for name in ("output_meter_left", "output_meter_right", "output_meter_level"):
            try:
                value = float(getattr(track, name))
                if math.isnan(value) or math.isinf(value) or not 0.0 <= value <= 1.0:
                    value = None
            except (AttributeError, RuntimeError, TypeError, ValueError, OverflowError):
                value = None
            result[name] = value
        return result

    def _cmd_get_transport(self, params):
        song = self._song
        result = {"supported_settings": []}
        keys = ("tempo", "signature_numerator", "signature_denominator", "metronome", "overdub", "arrangement_overdub", "groove_amount", "swing_amount", "root_note", "scale_mode")
        for key in keys + ("is_playing", "current_song_time", "loop", "loop_start", "loop_length"):
            try:
                value = getattr(song, key)
                if isinstance(value, (int, float)) and not isinstance(value, bool): finite_number(value, key)
                result[key] = value
                if key in keys: result["supported_settings"].append(key)
            except (AttributeError, RuntimeError, ValueError) as error:
                result[key] = None
                result.setdefault("unavailable", {})[key] = str(error)
        return result

    def _cmd_set_song_settings(self, params):
        bools = {"metronome", "overdub", "arrangement_overdub", "scale_mode"}
        numbers = {"tempo": (20,999), "groove_amount": (0,1.31), "swing_amount": (0,1)}
        integers = {"signature_numerator", "signature_denominator", "root_note"}
        if not params or set(params) - bools - set(numbers) - integers:
            raise ValueError("Unknown or empty song settings; loop/warp and recording writes are not supported here")
        changes = []
        for key, value in params.items():
            try: getattr(self._song, key)
            except (AttributeError, RuntimeError): raise ValueError(key + " is unsupported on this host")
            if key in bools:
                if type(value) is not bool: raise ValueError(key + " must be boolean")
            elif key in numbers:
                value = finite_number(value, key, *numbers[key])
            else:
                value = strict_index(value, key)
                if key == "signature_numerator" and not 1 <= value <= 99: raise ValueError("Numerator must be 1..99")
                if key == "signature_denominator" and value not in (1,2,4,8,16): raise ValueError("Denominator must be 1,2,4,8 or 16")
                if key == "root_note" and value > 11: raise ValueError("root_note must be 0..11")
            changes.append((self._song, key, value))
        return self._transaction(changes, lambda: self._cmd_get_transport({}))

    def _cmd_jump_to_cue(self, params):
        cues = self._song.cue_points
        index = strict_index(params.get("cue_index"), "cue_index", len(cues))
        cue = cues[index]
        self._check_identity(cue, params.get("cue_id"), True)
        return self._set_current_song_time(cue.time)

    def _cmd_stop_all_clips(self, params):
        self._song.stop_all_clips()
        return {"stop_requested": True}

    def _set_current_song_time(self, time_val):
        value = finite_number(time_val, "time", 0, 1e9)
        if self._song.is_playing: raise ValueError("Stop playback before a verified playhead seek")
        return self._transaction([(self._song, "current_song_time", value)],
                                 lambda: {"time": float(self._song.current_song_time)})

    def _set_tempo(self, tempo):
        value = finite_number(tempo, "tempo", 20, 999)
        return self._transaction([(self._song, "tempo", value)], lambda: {"tempo": float(self._song.tempo)})

    def _start_playback(self):
        self._song.start_playing()
        return DeferredOperation(lambda: {"is_playing": True} if self._song.is_playing else _WAIT_FOR_TICK, max_ticks=20)

    def _stop_playback(self):
        self._song.stop_playing()
        return DeferredOperation(lambda: {"is_playing": False} if not self._song.is_playing else _WAIT_FOR_TICK, max_ticks=20)


    def _cmd_get_tracks_overview(self, params):
        limit = strict_index(params.get("limit", 128), "limit")
        if not 1 <= limit <= 128: raise ValueError("limit must be 1..128")
        tracks = self._song.tracks
        result = []
        for i, track in enumerate(tracks[:limit]):
            slots = track.clip_slots
            result.append(self._target_record(track, track_index=i,
                type="audio" if track.has_audio_input else "midi" if track.has_midi_input else "other",
                clips=sum(1 for slot in slots[:128] if slot.has_clip), clips_truncated=len(slots)>128,
                devices=len(track.devices), mute=bool(track.mute), solo=bool(track.solo), arm=self._safe_arm(track)))
        return {"tempo": float(self._song.tempo), "track_count": len(tracks), "tracks": result, "truncated": len(tracks)>limit}

    def _cmd_check_arrangement_sync(self, params):
        bar = finite_number(params.get("bar_beats", 4.0), "bar_beats", .001, 128)
        tracks = self._song.tracks
        state = {"bar_beats": bar, "tracks_with_clips": 0, "total_clips": 0, "off_grid": 0, "overlaps": 0, "gaps": 0,
                 "problems": [], "truncated": len(tracks)>128, "unavailable_tracks": []}
        iterator = iter(enumerate(tracks[:128]))
        deadline = _command_clock() + 5.0
        def finish():
            state["in_sync"] = None if state["truncated"] or state["unavailable_tracks"] else state["off_grid"] == 0 and state["overlaps"] == 0
            return state
        def step():
            if _command_clock() >= deadline:
                state["truncated"] = True; return finish()
            try: index, track = next(iterator)
            except StopIteration: return finish()
            try: collection = track.arrangement_clips
            except (AttributeError, RuntimeError):
                state["unavailable_tracks"].append(index); return _WAIT_FOR_TICK
            remaining = 1024 - state["total_clips"]
            if remaining <= 0:
                state["truncated"] = True; return finish()
            limit = min(128, remaining)
            if len(collection)>limit: state["truncated"] = True
            clips = sorted(collection[:limit], key=lambda clip: clip.start_time)
            if clips: state["tracks_with_clips"] += 1
            previous_end = None
            for clip in clips:
                start = finite_number(clip.start_time, "clip start")
                end = finite_number(clip.end_time, "clip end", start)
                state["total_clips"] += 1
                if abs(start/bar - round(start/bar)) > 1e-4:
                    state["off_grid"] += 1
                    if len(state["problems"])<20: state["problems"].append({"track_index":index,"clip":str(clip.name)[:256],"issue":"off_grid","start":start})
                if previous_end is not None:
                    delta=start-previous_end
                    if delta>1e-4: state["gaps"]+=1
                    elif delta < -1e-4:
                        state["overlaps"]+=1
                        if len(state["problems"])<20: state["problems"].append({"track_index":index,"clip":str(clip.name)[:256],"issue":"overlap","start":start})
                previous_end = end if previous_end is None else max(previous_end,end)
            return _WAIT_FOR_TICK
        return DeferredOperation(step, max_ticks=130)


    def _cmd_search_browser(self, params):
        query = params.get("query")
        if not isinstance(query, str) or not query.strip() or len(query) > 256: raise ValueError("query must be 1..256 characters")
        max_results = strict_index(params.get("max_results", 20), "max_results")
        max_nodes = strict_index(params.get("max_nodes", 1500), "max_nodes")
        max_depth = strict_index(params.get("max_depth", 12), "max_depth")
        max_ms = finite_number(params.get("max_ms", 2000), "max_ms", 10, 5000)
        if not 1 <= max_results <= 100 or not 1 <= max_nodes <= 1500 or max_depth > 12: raise ValueError("Browser search limit out of range")
        categories = ("instruments", "sounds", "drums", "audio_effects", "midi_effects", "plugins", "packs", "samples", "max_for_live", "user_library")
        category = params.get("category")
        if category is not None and category not in categories: raise ValueError("Unknown browser category")
        browser = self.application().browser
        roots, unavailable = [], []
        for name in ((category,) if category else categories):
            try: roots.append((getattr(browser, name), name, 0))
            except (AttributeError, RuntimeError): unavailable.append(name)
        stack = [iter(roots)]
        state = {"visited": 0, "results": [], "truncated": False, "reason": None}
        deadline = _command_clock() + max_ms / 1000.0
        def result(reason=None):
            return {"results": state["results"], "visited": state["visited"], "truncated": state["truncated"] or reason is not None,
                    "reason": reason or state["reason"], "unavailable_categories": unavailable}
        def step():
            tick_deadline = _command_clock() + .005
            for _ in range(32):
                if _command_clock() >= deadline: return result("time_limit")
                if _command_clock() >= tick_deadline: return _WAIT_FOR_TICK
                if state["visited"] >= max_nodes: return result("node_limit")
                if len(state["results"]) >= max_results: return result("result_limit")
                if not stack: return result()
                try: item, path, depth = next(stack[-1])
                except StopIteration:
                    stack.pop(); continue
                state["visited"] += 1
                try:
                    name = str(item.name)
                    if query.lower() in name.lower():
                        state["results"].append({"name": name[:256], "path": path[:1024], "uri": str(getattr(item, "uri", ""))[:2048], "is_loadable": bool(getattr(item, "is_loadable", False))})
                    if depth >= max_depth:
                        state["truncated"] = True; state["reason"] = "depth_limit"
                    else:
                        # Capture parent path/depth now; do not close over mutable loop variables.
                        def children(source, parent_path, parent_depth):
                            for child in source:
                                yield child, parent_path + "/" + str(child.name)[:256], parent_depth + 1
                        stack.append(iter(children(getattr(item, "children", ()), path, depth)))
                except (AttributeError, RuntimeError):
                    state["truncated"] = True; state["reason"] = "unavailable_node"
            return _WAIT_FOR_TICK
        return DeferredOperation(step, max_ticks=100)


    def _addressed_clip(self, params, writing=False):
        track, kind, index = self._resolve_track(params, writing)
        if kind != "track": raise ValueError("Clips require a regular track")
        location = params.get("location")
        if location not in ("session", "arrangement"):
            raise ValueError("An explicit location (session or arrangement) is required")
        clip_index = strict_index(params.get("clip_index"), "clip_index")
        if location == "session":
            slots = track.clip_slots
            slot = slots[strict_index(clip_index, "clip_index", len(slots))]
            if not slot.has_clip: raise ValueError("Session slot is empty")
            clip = slot.clip
        else:
            try: clips = track.arrangement_clips
            except (AttributeError, RuntimeError): raise ValueError("Arrangement addressing is unsupported on this host")
            clip = clips[strict_index(clip_index, "clip_index", len(clips))]
        self._check_identity(clip, params.get("clip_id"), writing)
        if not getattr(clip, "is_midi_clip", False): raise ValueError("Clip is not MIDI")
        self._checked_midi_clip_type_for_write(clip)
        return clip

    def _bounded_native_notes(self, clip):
        method = getattr(clip, "get_all_notes_extended", None)
        if not callable(method): raise ValueError("Stable note IDs are unsupported on this host")
        notes = method()
        if len(notes) > 10000: raise ValueError("Clip exceeds 10000-note limit")
        return notes

    def _native_note_dict(self, note):
        result = {"note_id": int(note.note_id)}
        for field in ("pitch", "start_time", "duration", "velocity", "mute", "probability", "velocity_deviation", "release_velocity"):
            if hasattr(note, field): result[field] = getattr(note, field)
        return result

    def _cmd_get_notes(self, params):
        clip = self._addressed_clip(params)
        notes = self._bounded_native_notes(clip)
        return self._target_record(clip, location=params["location"], clip_index=params["clip_index"],
                                  notes=[self._native_note_dict(n) for n in notes], count=len(notes))

    def _cmd_modify_notes(self, params):
        edits = params.get("notes")
        if not isinstance(edits, list) or not 1 <= len(edits) <= 10000:
            raise ValueError("notes must contain 1..10000 ID-addressed edits")
        clip = self._addressed_clip(params, True)
        apply = getattr(clip, "apply_note_modifications", None)
        if not callable(apply): raise ValueError("ID-preserving note modifications are unsupported")
        native = self._bounded_native_notes(clip)
        by_id = {int(note.note_id): note for note in native}
        if len(by_id) != len(native): raise ValueError("Host returned duplicate note IDs")
        before, requested, seen = {}, {}, set()
        fields = set(NOTE_DEFAULTS) | {"pitch"}
        for edit in edits:
            if not isinstance(edit, dict): raise ValueError("Each note edit must be an object")
            nid = strict_index(edit.get("note_id"), "note_id")
            if nid in seen or nid not in by_id: raise ValueError("Duplicate or stale note_id")
            seen.add(nid)
            if set(edit) - fields - {"note_id"}: raise ValueError("Unknown note field")
            note = by_id[nid]
            original = self._native_note_dict(note)
            merged = dict(original); merged.update(edit)
            normalized = normalize_note_specs([merged])[0]
            updates = {key: normalized[key] for key in edit if key != "note_id"}
            if not updates: raise ValueError("Note edit has no changed fields")
            if any(not hasattr(note, key) for key in updates): raise ValueError("Requested note field is unsupported")
            before[nid] = {key: original[key] for key in updates}
            requested[nid] = updates
        def write_values(vector, values):
            mapping = {int(n.note_id): n for n in vector}
            if any(nid not in mapping for nid in values): raise ValueError("Note ID disappeared before restore")
            for nid, updates in values.items():
                for key, value in updates.items(): setattr(mapping[nid], key, value)
            apply(vector)
        state = {"error": None, "restoring": False}
        try: write_values(native, requested)
        except Exception as error: state["error"] = error
        def verify(values):
            current = {int(n.note_id): n for n in self._bounded_native_notes(clip)}
            for nid, updates in values.items():
                if nid not in current: raise ValueError("Note ID disappeared")
                for key, value in updates.items():
                    if not values_equal(getattr(current[nid], key), value): raise ValueError("Note readback mismatch")
        def cleanup(failed):
            if failed and not state["restoring"]:
                write_values(self._bounded_native_notes(clip), before)
        def step():
            if state["restoring"]:
                try:
                    verify(before)
                except Exception as error:
                    raise CommandFailure("note_mutation_failed", str(state["error"]), {"rollback_complete": False, "rollback_error": str(error)})
                raise CommandFailure("note_mutation_failed", str(state["error"]), {"rollback_complete": True})
            try:
                if state["error"]: raise state["error"]
                verify(requested)
                return {"modified_ids": sorted(requested), "location": params["location"], "clip_id": self._identity_for(clip)}
            except Exception as error:
                state["error"] = error; state["restoring"] = True
                try: write_values(self._bounded_native_notes(clip), before)
                except Exception as restore_error:
                    raise CommandFailure("note_mutation_failed", str(error), {"rollback_complete": False, "rollback_error": str(restore_error)})
                return _WAIT_FOR_TICK
        return DeferredOperation(step, cleanup, max_ticks=4)


    def _resolve_device(self, params, writing=False):
        track, kind, index = self._resolve_track(params, writing)
        path = params.get("device_path", [params.get("device_index", 0)])
        if not isinstance(path, list) or not path or len(path) > 9 or len(path) % 2 == 0:
            raise ValueError("device_path must be an odd-length list of device/chain indices, at most 9")
        parent = track
        device = None
        for offset, value in enumerate(path):
            if offset % 2 == 0:
                devices = parent.devices
                device = devices[strict_index(value, "device_index", len(devices))]
            else:
                if not getattr(device, "can_have_chains", False): raise ValueError("Device has no chains")
                chains = device.chains
                parent = chains[strict_index(value, "chain_index", len(chains))]
        self._check_identity(device, params.get("device_id"), writing)
        expected = params.get("expected_class")
        if expected is not None and device.class_name != expected:
            raise CommandFailure("stale_target", "Device class changed")
        return track, device, path

    def _device_record(self, device, path, budget, depth=0):
        if budget[0] <= 0: return {"truncated": True}
        budget[0] -= 1
        result = self._target_record(device, device_path=path, class_name=str(device.class_name))
        parameters = device.parameters
        result["parameters"] = [dict(self._parameter_report(p), parameter_index=i, name=str(p.name),
            parameter_id=self._identity_for(p), is_enabled=bool(getattr(p, "is_enabled", True))) for i, p in enumerate(parameters[:128])]
        result["parameters_truncated"] = len(parameters) > 128
        result["can_have_chains"] = bool(getattr(device, "can_have_chains", False))
        if result["can_have_chains"]:
            chains = device.chains
            result["chains"] = []
            if depth < 4:
                for ci, chain in enumerate(chains[:32]):
                    if budget[0] <= 0: break
                    children = []
                    for di, child in enumerate(chain.devices[:128]):
                        if budget[0] <= 0: break
                        children.append(self._device_record(child, path + [ci, di], budget, depth + 1))
                    result["chains"].append(self._target_record(chain, chain_index=ci, devices=children))
            result["chains_truncated"] = len(chains) > len(result["chains"]) or budget[0] <= 0
        return result

    def _cmd_get_device_chain(self, params):
        track, kind, index = self._resolve_track(params)
        budget = [128]
        devices = []
        for i, device in enumerate(track.devices[:128]):
            if budget[0] <= 0: break
            devices.append(self._device_record(device, [i], budget))
        return self._target_record(track, track_index=index, track_type=kind, devices=devices,
                                   truncated=budget[0] <= 0 or len(track.devices) > len(devices))

    def _parse_display(self, text):
        if not isinstance(text, str): raise ValueError("Display value must include explicit units")
        match = re.fullmatch(r"\s*([-+]?(?:\d+(?:\.\d+)?|\.\d+))\s*(Hz|kHz|ms|s|dB|%|)\s*", text, re.I)
        if not match: raise ValueError("Unsupported or ambiguous display unit")
        number = finite_number(float(match.group(1)), "display")
        unit = match.group(2).lower()
        scale, canonical = {"khz": (1000, "hz"), "ms": (.001, "s")}.get(unit, (1, unit))
        return number * scale, canonical

    def _value_for_display(self, param, wanted):
        if getattr(param, "is_quantized", False):
            items = list(param.value_items)
            matches = [i for i, item in enumerate(items) if str(item) == wanted]
            if len(matches) != 1: raise ValueError("Quantized display value is missing or ambiguous")
            return finite_number(param.min + matches[0], "parameter", param.min, param.max)
        target, unit = self._parse_display(wanted)
        def read(value):
            number, found_unit = self._parse_display(str(param.str_for_value(value)))
            if found_unit != unit: raise ValueError("Display units do not match")
            return number
        low, high = float(param.min), float(param.max)
        samples = [read(low + (high - low) * i / 32.0) for i in range(33)]
        increasing = samples[-1] > samples[0]
        if samples[-1] == samples[0] or any((b < a if increasing else b > a) for a, b in zip(samples, samples[1:])):
            raise ValueError("Nonmonotonic or ambiguous display mapping")
        if not min(samples) <= target <= max(samples): raise ValueError("Display value outside supported range")
        for _ in range(48):
            middle = (low + high) / 2
            if (read(middle) < target) == increasing: low = middle
            else: high = middle
        value = (low + high) / 2
        if abs(read(value) - target) > max(1e-6, abs(target) * .001):
            raise ValueError("Display value cannot be resolved without ambiguity")
        return value

    def _cmd_set_device_parameter_value(self, params):
        if set(params) - {"track_index", "track_type", "target_id", "expected_track_name", "device_path", "device_index", "device_id", "expected_class", "parameter_index", "parameter_id", "value", "display_value"}:
            raise ValueError("Unknown device edit field")
        track, device, path = self._resolve_device(params, True)
        parameters = device.parameters
        index = strict_index(params.get("parameter_index"), "parameter_index", len(parameters))
        parameter = parameters[index]
        self._check_identity(parameter, params.get("parameter_id"), True)
        if not getattr(parameter, "is_enabled", True): raise ValueError("Parameter is disabled")
        if ("value" in params) == ("display_value" in params): raise ValueError("Give exactly one of value or display_value")
        value = (finite_number(params["value"], "parameter", parameter.min, parameter.max) if "value" in params
                 else self._value_for_display(parameter, params["display_value"]))
        if getattr(parameter, "is_quantized", False) and value != int(value): raise ValueError("Quantized value must be an integer")
        return self._transaction([(parameter, "value", value)], lambda: self._parameter_report(parameter))

    def _cmd_get_rack(self, params):
        _, rack, path = self._resolve_device(params)
        if not getattr(rack, "can_have_chains", False): raise ValueError("Selected device is not a rack")
        return self._device_record(rack, path, [128])

    def _cmd_set_rack_chain(self, params):
        if set(params) - {"track_index", "track_type", "target_id", "expected_track_name", "device_path", "device_index", "device_id", "expected_class", "chain_index", "chain_id", "mute", "solo", "volume", "panning"}:
            raise ValueError("Unknown device edit field")
        _, rack, path = self._resolve_device(params, True)
        if not getattr(rack, "can_have_chains", False): raise ValueError("Selected device is not a rack")
        index = strict_index(params.get("chain_index"), "chain_index", len(rack.chains))
        chain = rack.chains[index]
        self._check_identity(chain, params.get("chain_id"), True)
        changes = []
        for key in ("mute", "solo"):
            if key in params:
                if type(params[key]) is not bool: raise ValueError(key + " must be boolean")
                changes.append((chain, key, params[key]))
        for key in ("volume", "panning"):
            if key in params:
                p = getattr(chain.mixer_device, key)
                changes.append((p, "value", finite_number(params[key], key, p.min, p.max)))
        if not changes: raise ValueError("No rack chain change requested")
        return self._transaction(changes, lambda: self._target_record(chain, chain_index=index))

    def _cmd_get_simpler(self, params):
        _, dev, path = self._resolve_device(params)
        if getattr(dev, "class_name", "") != "OriginalSimpler": raise ValueError("Selected device is not Simpler")
        out = self._target_record(dev, device_path=path)
        for key in ("voices", "retrigger", "playback_mode"):
            try: out[key] = getattr(dev, key)
            except (AttributeError, RuntimeError): out[key] = None
        sample = getattr(dev, "sample", None)
        out["sample"] = None if sample is None else {"length": int(sample.length), "sample_rate": int(sample.sample_rate)}
        return out

    def _cmd_edit_simpler(self, params):
        _, dev, path = self._resolve_device(params, True)
        if getattr(dev, "class_name", "") != "OriginalSimpler": raise ValueError("Selected device is not Simpler")
        selector_keys = {"track_index", "track_type", "target_id", "device_path", "device_index", "device_id", "expected_class"}
        if set(params) - selector_keys - {"voices", "retrigger", "playback_mode"}: raise ValueError("Unsupported Simpler edit; sample/warp editing is deferred")
        changes = []
        for key, low, high in (("voices", 1, 32), ("playback_mode", 0, 2)):
            if key in params:
                value = strict_index(params[key], key)
                if not low <= value <= high: raise ValueError(key + " out of range")
                getattr(dev, key)
                changes.append((dev, key, value))
        if "retrigger" in params:
            if type(params["retrigger"]) is not bool: raise ValueError("retrigger must be boolean")
            changes.append((dev, "retrigger", params["retrigger"]))
        if not changes: raise ValueError("No Simpler change requested")
        return self._transaction(changes, lambda: self._cmd_get_simpler(params))


    def _cmd_get_structure(self, params):
        limit = strict_index(params.get("limit", 128), "limit")
        if not 1 <= limit <= 128:
            raise ValueError("limit must be 1..128")
        tracks, scenes = list(self._song.tracks), list(self._song.scenes)
        return {"tracks": [self._target_record(t, track_index=i, track_type="track") for i, t in enumerate(tracks[:limit])],
                "scenes": [self._target_record(s, scene_index=i) for i, s in enumerate(scenes[:limit])],
                "truncated": len(tracks) > limit or len(scenes) > limit}

    def _resolve_scene(self, params):
        scenes = self._song.scenes
        index = strict_index(params.get("scene_index"), "scene_index", len(scenes))
        scene = scenes[index]
        self._check_identity(scene, params.get("scene_id"), True)
        return scene, index

    def _owned_track_cleanup(self, track):
        matches = [i for i, current in enumerate(self._song.tracks) if same_live_object(current, track)]
        if len(matches) == 1:
            self._song.delete_track(matches[0])
        elif matches:
            raise CommandFailure("cleanup_failed", "Owned track identity is ambiguous")

    def _create_owned(self, collection, create, remove):
        before = list(collection())
        try:
            create()
        except Exception as error:
            fresh = [obj for obj in collection() if not any(same_live_object(obj, old) for old in before)]
            details = {"rollback_requested": False, "rollback_complete": not fresh}
            if len(fresh) == 1:
                try:
                    remove(fresh[0])
                    details["rollback_requested"] = True
                    details["rollback_complete"] = not any(same_live_object(fresh[0], obj) for obj in collection())
                except Exception as cleanup_error:
                    details["cleanup_error"] = str(cleanup_error)
            raise CommandFailure("create_failed", str(error), details)
        fresh = [obj for obj in collection() if not any(same_live_object(obj, old) for old in before)]
        if len(fresh) != 1:
            raise CommandFailure("ownership_unknown", "Cannot identify created object; inspect the set before retrying")
        return fresh[0]

    def _cmd_edit_structure(self, params):
        action = params.get("action")
        actions = {"create_track", "create_scene", "duplicate_track", "duplicate_scene", "duplicate_clip", "delete_track", "delete_scene", "delete_clip", "rename_track", "rename_scene", "rename_clip"}
        if action not in actions:
            raise ValueError("Unsupported structural action")
        if set(params) - {"action", "track_index", "track_type", "target_id", "expected_track_name", "scene_index", "scene_id", "clip_index", "clip_id", "destination_index", "destination_slot_id", "kind", "name", "clip_length"}:
            raise ValueError("Unknown structural field")
        self._check_safety("edit_structure", category="delete" if action.startswith("delete_") else "structure" if action.startswith(("create_", "duplicate_")) else "edit")
        name = params.get("name")
        if name is not None and (not isinstance(name, str) or len(name) > 256):
            raise ValueError("name must be a string of at most 256 characters")
        if action.startswith("rename_") and name is None:
            raise ValueError("name is required")
        if action == "create_track":
            kind = params.get("kind", "midi")
            if kind not in ("midi", "audio"):
                raise ValueError("kind must be midi or audio")
            length = finite_number(params["clip_length"], "clip_length", .001, 65536) if "clip_length" in params else None
            if length is not None and (kind != "midi" or not self._song.scenes):
                raise ValueError("Compound clip creation needs a MIDI track and an existing scene")
            track = self._create_owned(lambda: self._song.tracks,
                lambda: getattr(self._song, "create_" + kind + "_track")(-1), self._owned_track_cleanup)
            try:
                if name is not None: track.name = name
                if length is not None:
                    if track.clip_slots[0].has_clip: raise ValueError("New track slot unexpectedly occupied")
                    track.clip_slots[0].create_clip(length)
            except Exception as error:
                try:
                    self._owned_track_cleanup(track)
                except Exception as cleanup_error:
                    raise CommandFailure("compound_create_failed", str(error), {"rollback_complete": False, "cleanup_error": str(cleanup_error)})
                raise CommandFailure("compound_create_failed", str(error), {"rollback_requested": True})
            def report():
                index = next((i for i, current in enumerate(self._song.tracks) if same_live_object(current, track)), None)
                if index is None: raise CommandFailure("stale_target", "Created track disappeared")
                return self._target_record(track, track_index=index, track_type="track")
            return DeferredOperation(report, lambda failed: self._owned_track_cleanup(track) if failed else None)
        if action in ("create_scene", "duplicate_scene", "delete_scene", "rename_scene"):
            if action != "create_scene": scene, index = self._resolve_scene(params)
            if action == "rename_scene":
                return self._transaction([(scene, "name", name)], lambda: self._target_record(scene, scene_index=index))
            if action == "delete_scene":
                self._song.delete_scene(index)
                def deleted():
                    if any(same_live_object(scene, current) for current in self._song.scenes):
                        raise CommandFailure("delete_unverified", "Scene deletion not observed; do not automatically retry")
                    return {"deleted": True}
                return DeferredOperation(deleted)
            def remove_scene(owned):
                matches = [i for i, scene in enumerate(self._song.scenes) if same_live_object(scene, owned)]
                if len(matches) == 1: self._song.delete_scene(matches[0])
            owned = self._create_owned(lambda: self._song.scenes,
                lambda: self._song.create_scene(-1) if action == "create_scene" else self._song.duplicate_scene(index), remove_scene)
            def cleanup(failed):
                if failed:
                    matches = [i for i, s in enumerate(self._song.scenes) if same_live_object(s, owned)]
                    if len(matches) == 1: self._song.delete_scene(matches[0])
            try:
                if name is not None: owned.name = name
            except Exception:
                cleanup(True)
                raise
            return DeferredOperation(lambda: self._target_record(owned, scene_index=next(i for i, s in enumerate(self._song.scenes) if same_live_object(s, owned))), cleanup)
        track, kind, index = self._resolve_track(params, True)
        if kind != "track": raise ValueError("Structural edits require a regular track")
        if action == "rename_track":
            return self._transaction([(track, "name", name)], lambda: self._target_record(track, track_index=index))
        if action == "delete_track":
            self._song.delete_track(index)
            def deleted():
                if any(same_live_object(track, current) for current in self._song.tracks):
                    raise CommandFailure("delete_unverified", "Track deletion not observed; do not automatically retry")
                return {"deleted": True}
            return DeferredOperation(deleted)
        if action == "duplicate_track":
            owned = self._create_owned(lambda: self._song.tracks,
                lambda: self._song.duplicate_track(index), self._owned_track_cleanup)
            return DeferredOperation(lambda: self._target_record(owned, track_index=next(i for i, t in enumerate(self._song.tracks) if same_live_object(t, owned))), lambda failed: self._owned_track_cleanup(owned) if failed else None)
        slots = track.clip_slots
        slot = slots[strict_index(params.get("clip_index"), "clip_index", len(slots))]
        if not slot.has_clip: raise ValueError("Source clip slot is empty")
        clip = slot.clip
        self._check_identity(clip, params.get("clip_id"), True)
        if action == "rename_clip":
            return self._transaction([(clip, "name", name)], lambda: self._target_record(clip))
        if action == "delete_clip":
            slot.delete_clip()
            def deleted():
                if slot.has_clip: raise CommandFailure("delete_unverified", "Clip slot is still occupied")
                return {"deleted": True}
            return DeferredOperation(deleted)
        dest = slots[strict_index(params.get("destination_index"), "destination_index", len(slots))]
        self._check_identity(dest, params.get("destination_slot_id"), True)
        if dest.has_clip: raise ValueError("Destination clip slot is occupied")
        owned = self._create_owned(lambda: [dest.clip] if dest.has_clip else [],
            lambda: slot.duplicate_clip_to(dest),
            lambda obj: dest.delete_clip() if dest.has_clip and same_live_object(dest.clip, obj) else None)
        def cleanup(failed):
            if failed and dest.has_clip and same_live_object(dest.clip, owned): dest.delete_clip()
        return DeferredOperation(lambda: self._target_record(owned), cleanup)


    def _routing_record(self, track, kind, index):
        result = self._target_record(track, track_type=kind, track_index=index)
        for key, attr in ROUTING_FIELDS:
            try:
                options = list(getattr(track, "available_" + attr + "s"))
                if len(options) > 256:
                    raise ValueError("Too many routing choices")
                current = getattr(track, attr)
                result[key] = str(current.display_name)
                result["available_" + key] = [str(option.display_name) for option in options]
            except (AttributeError, RuntimeError, ValueError) as error:
                result[key] = None
                result.setdefault("unavailable", {})[key] = str(error)
        state = self._safe_attr(track, "current_monitoring_state", int)
        result["monitoring"] = next((name for name, value in MONITORING_STATES.items() if value == state), None)
        return result

    def _cmd_get_track_routing(self, params):
        return self._routing_record(*self._resolve_track(params))

    def _routing_choice(self, wanted, options):
        if not isinstance(wanted, str):
            raise ValueError("Routing choices must be exact display-name strings")
        matches = [choice for choice in options if choice.display_name == wanted]
        if len(matches) != 1:
            raise ValueError("Routing choice is missing or ambiguous; use the current available list")
        return matches[0]

    def _cmd_set_track_routing(self, params):
        fields = dict(ROUTING_FIELDS)
        if set(params) - set(fields) - {"track_index", "track_type", "target_id", "expected_track_name"}:
            raise ValueError("Unknown routing field")
        track, kind, index = self._resolve_track(params, True)
        changes = []
        restore = []
        for direction in ("input", "output"):
            type_key, channel_key = direction + "_type", direction + "_channel"
            if type_key not in params and channel_key not in params:
                continue
            type_attr, channel_attr = fields[type_key], fields[channel_key]
            old_type, old_channel = getattr(track, type_attr), getattr(track, channel_attr)
            restore.extend([(track, type_attr, old_type), (track, channel_attr, old_channel)])
            new_type = old_type
            if type_key in params:
                options = list(getattr(track, "available_" + type_attr + "s"))
                if len(options) > 256: raise ValueError("Too many routing choices")
                new_type = self._routing_choice(params[type_key], options)
                changes.append((track, type_attr, new_type))
            if channel_key in params:
                if not same_live_object(new_type, old_type):
                    raise ValueError("Change routing type first, then read its channels before selecting a channel")
                options = list(getattr(track, "available_" + channel_attr + "s"))
                if len(options) > 256: raise ValueError("Too many routing choices")
                changes.append((track, channel_attr, self._routing_choice(params[channel_key], options)))
        if not changes:
            raise ValueError("No routing change requested")
        return self._transaction(changes, lambda: self._routing_record(track, kind, index), restore_changes=restore)


    def _parameter_report(self, param, unit=None):
        value = finite_number(param.value, "parameter value")
        display = str(param.str_for_value(value)) if callable(getattr(param, "str_for_value", None)) else str(param)
        out = {"value": value, "min": float(param.min), "max": float(param.max), "display": display}
        if unit == "dB":
            match = re.fullmatch(r"\s*(-?inf|[-+]?\d+(?:\.\d+)?)\s*dB\s*", display, re.I)
            if match:
                db = float(match.group(1))
                out.update({"db": db if math.isfinite(db) else None, "silence": db == float("-inf")})
        elif unit == "pan":
            match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([LR])\s*", display, re.I)
            if match:
                out["pan_percent"] = float(match.group(1)) * (-1 if match.group(2).upper() == "L" else 1)
        return out

    def _value_for_db(self, param, requested):
        lo, hi = float(param.min), float(param.max)
        if requested in ("-inf", "silence"):
            return lo
        wanted = finite_number(requested, "volume_db")
        def read(value):
            text = str(param.str_for_value(value))
            match = re.fullmatch(r"\s*(-?inf|[-+]?\d+(?:\.\d+)?)\s*dB\s*", text, re.I)
            if not match:
                raise ValueError("Parameter does not expose an unambiguous dB display")
            return float(match.group(1))
        samples = [read(lo + (hi - lo) * i / 16.0) for i in range(17)]
        if any(math.isnan(v) for v in samples) or any(a > b for a, b in zip(samples, samples[1:])):
            raise ValueError("Nonmonotonic dB display mapping")
        if wanted < samples[0] or wanted > samples[-1]:
            raise ValueError("Requested dB is outside parameter range")
        for _ in range(40):
            mid = (lo + hi) / 2.0
            if read(mid) < wanted:
                lo = mid
            else:
                hi = mid
        return hi

    def _mixer_record(self, track, kind, index):
        mixer = track.mixer_device
        out = self._target_record(track, track_type=kind, track_index=index,
            volume=self._parameter_report(mixer.volume, "dB"), panning=self._parameter_report(mixer.panning, "pan"))
        out["sends"] = [dict(self._parameter_report(p, "dB"), send_index=i) for i, p in enumerate(getattr(mixer, "sends", ()))] if kind != "master" else []
        if kind != "master":
            out.update({"mute": bool(track.mute), "solo": bool(track.solo), "arm": self._safe_arm(track)})
        return out

    def _cmd_get_mixer_state(self, params):
        track, kind, index = self._resolve_track(params)
        return self._mixer_record(track, kind, index)

    def _cmd_set_track_mixer(self, params):
        allowed = {"track_index", "track_type", "target_id", "expected_track_name", "volume", "volume_db", "panning", "sends", "mute", "solo", "arm", "exclusive_solo"}
        if set(params) - allowed:
            raise ValueError("Unknown mixer fields")
        track, kind, index = self._resolve_track(params, True)
        mixer = track.mixer_device
        changes = []
        if "volume" in params and "volume_db" in params:
            raise ValueError("Specify volume or volume_db, not both")
        for field in ("volume", "panning"):
            if field in params:
                parameter = getattr(mixer, field)
                value = finite_number(params[field], field, parameter.min, parameter.max)
                changes.append((parameter, "value", value))
        if "volume_db" in params:
            changes.append((mixer.volume, "value", self._value_for_db(mixer.volume, params["volume_db"])))
        sends = params.get("sends", {})
        if not isinstance(sends, dict) or len(sends) > 64:
            raise ValueError("sends must be an object with at most 64 indices")
        for key, value in sends.items():
            if kind == "master":
                raise ValueError("Master track has no sends")
            if not isinstance(key, str) or not key.isdigit():
                raise ValueError("Send keys must be decimal indices")
            send = mixer.sends[strict_index(int(key), "send_index", len(mixer.sends))]
            changes.append((send, "value", finite_number(value, "send", send.min, send.max)))
        for field in ("mute", "solo", "arm"):
            if field in params:
                if type(params[field]) is not bool:
                    raise ValueError(field + " must be boolean")
                if kind == "master" or field == "arm" and (kind != "track" or not track.can_be_armed):
                    raise ValueError(field + " is unsupported on this track")
                changes.append((track, field, params[field]))
        exclusive = params.get("exclusive_solo", False)
        if type(exclusive) is not bool:
            raise ValueError("exclusive_solo must be boolean")
        if exclusive and params.get("solo") is not True:
            raise ValueError("exclusive_solo requires solo=true")
        if exclusive:
            for other in list(self._song.tracks) + list(self._song.return_tracks):
                if not same_live_object(other, track) and other.solo:
                    changes.append((other, "solo", False))
        if not changes:
            raise ValueError("No mixer changes requested")
        return self._transaction(changes, lambda: self._mixer_record(track, kind, index))


    def _transaction(self, changes, report=None, restore_changes=None):
        """Verify async Live property writes after a tick; rollback is also verified later."""
        snapshots = preflight_changes(changes)
        if restore_changes is not None:
            preflight_changes(restore_changes)
        state = {"error": None, "phase": "verify", "attempted": [], "restoring": False}
        def restore():
            failures = []
            restore_entries = restore_changes if restore_changes is not None else [(o, a, old) for o, a, old, value in reversed(state["attempted"])]
            for owner, attr, old in restore_entries:
                try:
                    setattr(owner, attr, old)
                except Exception as error:
                    failures.append({"field": attr, "message": str(error)})
            return failures
        def cleanup(failed):
            if failed and not state["restoring"]:
                failures = restore()
                if failures:
                    raise CommandFailure("rollback_failed", "Restore failed", {"rollback_complete": False, "rollback_failures": failures})
        def step():
            if state["phase"] == "verify":
                try:
                    if state["error"]:
                        raise state["error"]
                    for owner, attr, old, value in snapshots:
                        if not values_equal(getattr(owner, attr), value):
                            raise ValueError("Readback mismatch for " + attr)
                    return report() if report else {"changed_fields": len(snapshots), "verified": True}
                except Exception as error:
                    state["error"] = error
                    state["restoring"] = True
                    state["failures"] = restore()
                    state["phase"] = "rollback"
                    return _WAIT_FOR_TICK
            failures = state["failures"]
            verify_entries = restore_changes if restore_changes is not None else [(o, a, old) for o, a, old, value in state["attempted"]]
            for owner, attr, old in verify_entries:
                try:
                    if not values_equal(getattr(owner, attr), old):
                        raise ValueError("restore readback mismatch")
                except Exception as error:
                    failures.append({"field": attr, "message": str(error)})
            raise CommandFailure("mutation_failed", str(state["error"]), {
                "rollback_complete": not failures, "rollback_failures": failures,
                "attempted_fields": len(state["attempted"])})
        for entry in snapshots:
            owner, attr, old, value = entry
            state["attempted"].append(entry)
            try:
                setattr(owner, attr, value)
            except Exception as error:
                state["error"] = error
                break
        return DeferredOperation(step, cleanup, max_ticks=4)


    def _identity_for(self, obj):
        # Equality matters: Live may return distinct Python wrappers for one LOM object.
        if not hasattr(self, "_target_identities"):
            self._target_identities = []
        for token, known in self._target_identities:
            if same_live_object(known, obj):
                return token
        token = uuid.uuid4().hex
        self._target_identities.append((token, obj))
        if len(self._target_identities) > MAX_TARGET_IDENTITIES:
            self._target_identities.pop(0)
        return token

    def _check_identity(self, obj, token, required=False):
        if token is None and not required:
            return
        if not isinstance(token, str) or not token:
            raise CommandFailure("identity_required", "Read the target identity before this operation")
        known = next((known for key, known in getattr(self, "_target_identities", []) if key == token), None)
        if known is None or not same_live_object(known, obj):
            raise CommandFailure("stale_target", "Target identity changed; read the target again")

    def _resolve_track(self, params, require_identity=False):
        kind = params.get("track_type", "track")
        if kind not in ("track", "return", "master"):
            raise ValueError("track_type must be track, return or master")
        tracks = ((self._song.master_track,) if kind == "master" else
                  self._song.return_tracks if kind == "return" else self._song.tracks)
        index = strict_index(params.get("track_index", 0), "track_index", len(tracks))
        track = tracks[index]
        expected = params.get("expected_track_name")
        if expected is not None and track.name != expected:
            raise CommandFailure("stale_target", "Track name changed")
        self._check_identity(track, params.get("target_id"), require_identity)
        return track, kind, index

    def _target_record(self, obj, **fields):
        fields.update({"target_id": self._identity_for(obj), "name": str(getattr(obj, "name", ""))})
        return fields

    def _get_target_identity(self, params):
        track, kind, index = self._resolve_track(params)
        record = self._target_record(track, track_type=kind, track_index=index)
        if "clip_index" in params:
            slots = getattr(track, "clip_slots", ())
            clip_index = strict_index(params["clip_index"], "clip_index", len(slots))
            slot = slots[clip_index]
            record["slot_id"] = self._identity_for(slot)
            record["clip"] = self._target_record(slot.clip, clip_index=clip_index) if slot.has_clip else None
        return record


    def _safe_arm(self, track):
        """Read track.arm, returning False for tracks that have no arm state.

        Live raises RuntimeError("Master and Return Tracks have no 'Arm'
        state!") for group tracks as well as return and main tracks. A
        `getattr(track, "arm", False)` does not guard this: the attribute
        exists, so getattr's default never applies -- reading it is what
        throws, and the error is a RuntimeError rather than an AttributeError.

        Check can_be_armed first so the common path does not rely on raising,
        and keep a narrow catch for Live versions that do not expose that
        property on every track type.
        """
        try:
            if not getattr(track, "can_be_armed", False):
                return False
            return bool(track.arm)
        except (AttributeError, RuntimeError):
            return False

    def _create_midi_track(self, index):
        """Create a new MIDI track at the specified index"""
        try:
            # Create the track
            self._song.create_midi_track(index)
            
            # Get the new track
            new_track_index = len(self._song.tracks) - 1 if index == -1 else index
            new_track = self._song.tracks[new_track_index]
            
            result = {
                "index": new_track_index,
                "name": new_track.name
            }
            return result
        except Exception as e:
            self.log_message("Error creating MIDI track: " + str(e))
            raise

    def _create_audio_track(self, index):
        """Create a new audio track at the specified index"""
        try:
            # Create the track
            self._song.create_audio_track(index)

            # Get the new track
            new_track_index = len(self._song.tracks) - 1 if index == -1 else index
            new_track = self._song.tracks[new_track_index]

            result = {
                "index": new_track_index,
                "name": new_track.name
            }
            return result
        except Exception as e:
            self.log_message("Error creating audio track: " + str(e))
            raise

    def _create_return_track(self):
        """Append a return track via Song.create_return_track().

        The Live API takes no index: return tracks are always added after the
        existing ones, and every track (including the other returns) gets a
        new send for it, at the end of mixer_device.sends.
        """
        try:
            self._song.create_return_track()
            new_index = len(self._song.return_tracks) - 1
            new_track = self._song.return_tracks[new_index]
            return {
                "index": new_index,
                "name": str(new_track.name),
                "send_index": new_index,
                "return_track_count": len(self._song.return_tracks),
            }
        except Exception as e:
            self.log_message("Error creating return track: " + str(e))
            raise

    def _set_send(self, track_index, send_index, value, track_type="track"):
        """Set track.mixer_device.sends[send_index].value.

        send_index matches the index into Song.return_tracks (send A = 0).
        track_type selects Song.tracks ("track") or Song.return_tracks
        ("return"). The value is in the send parameter's own units (0.0-1.0
        in Live, -inf dB to 0 dB); out-of-range values are rejected,
        not clamped.
        """
        try:
            if track_type == "track":
                tracks = self._song.tracks
            elif track_type == "return":
                tracks = self._song.return_tracks
            else:
                raise ValueError(
                    "track_type must be 'track' or 'return', got %s"
                    % _short_repr(track_type))
            if isinstance(track_index, bool) or not isinstance(track_index, int):
                raise ValueError("track_index must be an integer")
            if isinstance(send_index, bool) or not isinstance(send_index, int):
                raise ValueError("send_index must be an integer")
            if track_index < 0 or track_index >= len(tracks):
                raise IndexError("Track index out of range")
            track = tracks[track_index]
            sends = list(track.mixer_device.sends)
            if send_index < 0 or send_index >= len(sends):
                raise IndexError(
                    "Send index %d out of range (track has %d send(s))"
                    % (send_index, len(sends)))
            if not (_is_number(value) and _is_finite(value)):
                raise ValueError("value must be a finite number")
            send = sends[send_index]
            lo, hi = float(send.min), float(send.max)
            value = float(value)
            if value < lo or value > hi:
                raise ValueError(
                    "value %s out of range [%s, %s]" % (value, lo, hi))
            if not getattr(send, "is_enabled", True):
                raise RuntimeError(
                    "Send %d on this track is disabled and cannot be changed"
                    % send_index)
            old = float(send.value)
            send.value = value
            return_name = None
            try:
                return_name = str(self._song.return_tracks[send_index].name)
            except Exception:
                pass
            return {
                "track_type": track_type,
                "track_index": track_index,
                "track_name": str(track.name),
                "send_index": send_index,
                "send_name": str(getattr(send, "name", "Send %d" % send_index)),
                "return_track_name": return_name,
                "old_value": old,
                "value": float(send.value),
                "min": lo,
                "max": hi,
            }
        except Exception as e:
            self.log_message("Error setting send: " + str(e))
            raise

    # ── Clip automation ──────────────────────────────────────────────────

    def _resolve_automation_clip(self, track_index, clip_index, clip_location):
        """Return (track, clip) for a Session slot or an Arrangement clip."""
        for name, val in (("track_index", track_index), ("clip_index", clip_index)):
            if isinstance(val, bool) or not isinstance(val, int):
                raise ValueError("%s must be an integer" % name)
        if track_index < 0 or track_index >= len(self._song.tracks):
            raise IndexError("Track index out of range")
        track = self._song.tracks[track_index]
        if clip_location == "session":
            slots = list(track.clip_slots)
            if clip_index < 0 or clip_index >= len(slots):
                raise IndexError("Clip index out of range")
            if not slots[clip_index].has_clip:
                raise ValueError("No clip in slot %d" % clip_index)
            return track, slots[clip_index].clip
        if clip_location == "arrangement":
            clips = list(track.arrangement_clips)
            if clip_index < 0 or clip_index >= len(clips):
                raise IndexError(
                    "Arrangement clip index out of range (track has %d)"
                    % len(clips))
            return track, clips[clip_index]
        raise ValueError("clip_location must be 'session' or 'arrangement', "
                         "got %s" % _short_repr(clip_location))

    def _resolve_automation_parameter(self, track, parameter_type,
                                      device_index=None, parameter_index=None,
                                      send_index=None):
        """Return (DeviceParameter, label) on ``track``."""
        if parameter_type not in AUTOMATION_PARAMETER_TYPES:
            raise ValueError("parameter_type must be one of %s, got %s"
                             % (", ".join(AUTOMATION_PARAMETER_TYPES),
                                _short_repr(parameter_type)))
        mixer = track.mixer_device
        if parameter_type == "volume":
            return mixer.volume, "Volume"
        if parameter_type == "panning":
            return mixer.panning, "Pan"
        if parameter_type == "send":
            if isinstance(send_index, bool) or not isinstance(send_index, int):
                raise ValueError("send_index must be an integer for parameter_type 'send'")
            sends = list(mixer.sends)
            if send_index < 0 or send_index >= len(sends):
                raise IndexError("Send index %d out of range (track has %d send(s))"
                                 % (send_index, len(sends)))
            return sends[send_index], "Send %s" % str(getattr(
                sends[send_index], "name", send_index))
        for name, val in (("device_index", device_index),
                          ("parameter_index", parameter_index)):
            if isinstance(val, bool) or not isinstance(val, int):
                raise ValueError("%s must be an integer for parameter_type 'device'" % name)
        devices = list(track.devices)
        if device_index < 0 or device_index >= len(devices):
            raise IndexError("Device index out of range")
        device = devices[device_index]
        params = list(device.parameters)
        if parameter_index < 0 or parameter_index >= len(params):
            raise IndexError("Parameter index out of range")
        return params[parameter_index], "%s: %s" % (
            str(device.name), str(params[parameter_index].name))

    def _set_clip_automation(self, track_index, clip_index, points,
                             parameter_type="device", device_index=None,
                             parameter_index=None, send_index=None,
                             clip_location="session", resolution=0.25,
                             clear_existing=True):
        """Write a clip envelope (Clip.automation_envelope / insert_step).

        Point times are beats from the clip start, the same time base as
        note start_time. Ramps are written as steps of ``resolution`` beats.
        """
        try:
            track, clip = self._resolve_automation_clip(
                track_index, clip_index, clip_location)
            param, label = self._resolve_automation_parameter(
                track, parameter_type, device_index, parameter_index, send_index)
            lo, hi = float(param.min), float(param.max)
            steps = build_automation_steps(points, clip.length, lo, hi, resolution)

            if clear_existing:
                clip.clear_envelope(param)
            envelope = clip.automation_envelope(param)
            if envelope is None:
                try:
                    envelope = clip.create_automation_envelope(param)
                except Exception as e:
                    if clip_location == "arrangement":
                        raise RuntimeError(
                            "Live cannot create a new envelope for '%s' on an "
                            "Arrangement clip (%s). Draw any automation for it "
                            "in Live first, or write it on a Session clip." % (label, e))
                    raise
            if envelope is None:
                raise RuntimeError(
                    "Live cannot create an envelope for '%s' on this clip" % label)
            for t, dur, v in steps:
                envelope.insert_step(t, dur, v)

            check = []
            times = [float(point["time"]) for point in points]
            for i, t in enumerate(times):
                if t < float(clip.length):
                    # Read just after the point (just before it when the next
                    # point jumps at the same time): exactly at a step edge
                    # Live reports the old value.
                    jump_follows = i + 1 < len(times) and abs(times[i + 1] - t) < 1e-9
                    at = t - 1e-4 if (jump_follows and t > 1e-4) else t + 1e-4
                    try:
                        check.append({"time": t,
                                      "value": float(envelope.value_at_time(at))})
                    except Exception:
                        pass
            return {
                "track_index": track_index,
                "track_name": str(track.name),
                "clip_index": clip_index,
                "clip_location": clip_location,
                "clip_name": str(clip.name),
                "clip_length": float(clip.length),
                "parameter": label,
                "min": lo,
                "max": hi,
                "step_count": len(steps),
                "resolution": float(resolution),
                "cleared_existing": bool(clear_existing),
                "check": check,
            }
        except Exception as e:
            self.log_message("Error setting clip automation: " + str(e))
            raise

    def _clear_clip_automation(self, track_index, clip_index,
                               parameter_type="all", device_index=None,
                               parameter_index=None, send_index=None,
                               clip_location="session"):
        """Clip.clear_envelope(param), or clear_all_envelopes() for 'all'."""
        try:
            track, clip = self._resolve_automation_clip(
                track_index, clip_index, clip_location)
            if parameter_type == "all":
                clip.clear_all_envelopes()
                label = "all"
            else:
                param, label = self._resolve_automation_parameter(
                    track, parameter_type, device_index, parameter_index,
                    send_index)
                clip.clear_envelope(param)
            return {
                "track_index": track_index,
                "clip_index": clip_index,
                "clip_location": clip_location,
                "clip_name": str(clip.name),
                "cleared": label,
            }
        except Exception as e:
            self.log_message("Error clearing clip automation: " + str(e))
            raise

    def _set_track_name(self, track_index, name):
        """Set the name of a track"""
        try:
            if track_index < 0 or track_index >= len(self._song.tracks):
                raise IndexError("Track index out of range")
            
            # Set the name
            track = self._song.tracks[track_index]
            track.name = name
            
            result = {
                "name": track.name
            }
            return result
        except Exception as e:
            self.log_message("Error setting track name: " + str(e))
            raise
    
    def _create_clip(self, track_index, clip_index, length):
        """Create a new MIDI clip in the specified track and clip slot"""
        try:
            if track_index < 0 or track_index >= len(self._song.tracks):
                raise IndexError("Track index out of range")
            
            track = self._song.tracks[track_index]
            
            if clip_index < 0 or clip_index >= len(track.clip_slots):
                raise IndexError("Clip index out of range")
            
            clip_slot = track.clip_slots[clip_index]
            
            # Check if the clip slot already has a clip
            if clip_slot.has_clip:
                raise Exception("Clip slot already has a clip")
            
            # Create the clip
            clip_slot.create_clip(length)
            
            result = {
                "name": clip_slot.clip.name,
                "length": clip_slot.clip.length
            }
            return result
        except Exception as e:
            self.log_message("Error creating clip: " + str(e))
            raise

    def _create_audio_clip(self, track_index, clip_index, path):
        """Create an audio clip in the specified audio track clip slot by importing a file.

        Requires Ableton Live 12.0.5 or newer (the underlying
        ClipSlot.create_audio_clip Live API was introduced in 12.0.5 — it is
        not available in earlier 12.0.x releases).
        """
        try:
            if not path:
                raise ValueError("Audio file path is required")

            if not os.path.isabs(path):
                raise ValueError("Audio file path must be absolute (got: %s)" % path)

            if track_index < 0 or track_index >= len(self._song.tracks):
                raise IndexError("Track index out of range")

            track = self._song.tracks[track_index]

            if getattr(track, "has_midi_input", False) or not getattr(track, "has_audio_input", True):
                raise ValueError("Track %d is not an audio track" % track_index)

            if clip_index < 0 or clip_index >= len(track.clip_slots):
                raise IndexError("Clip index out of range")

            clip_slot = track.clip_slots[clip_index]

            if clip_slot.has_clip:
                raise Exception("Clip slot already has a clip")

            if not hasattr(clip_slot, "create_audio_clip"):
                raise Exception(
                    "ClipSlot.create_audio_clip is unavailable in this Ableton Live "
                    "version. Requires Live 12.0.5 or newer."
                )

            clip_slot.create_audio_clip(path)

            result = {
                "name": clip_slot.clip.name,
                "length": clip_slot.clip.length,
                "is_audio_clip": clip_slot.clip.is_audio_clip
            }
            return result
        except Exception as e:
            self.log_message("Error creating audio clip: " + str(e))
            raise

    def _add_notes_to_clip(self, track_index, clip_index, notes):
        """Add MIDI notes to a clip"""
        try:
            if track_index < 0 or track_index >= len(self._song.tracks):
                raise IndexError("Track index out of range")
            
            track = self._song.tracks[track_index]
            
            if clip_index < 0 or clip_index >= len(track.clip_slots):
                raise IndexError("Clip index out of range")
            
            clip_slot = track.clip_slots[clip_index]
            
            if not clip_slot.has_clip:
                raise Exception("No clip in slot")
            
            clip = clip_slot.clip

            if not getattr(clip, "is_midi_clip", False):
                raise Exception("Clip is not a MIDI clip")

            # Refuse before touching the clip: notes written into a Step
            # Sequencer clip are accepted and read back but never shown/played.
            midi_clip_type = self._checked_midi_clip_type_for_write(clip)

            # Validate everything first so a bad note leaves the clip untouched.
            specs = normalize_note_specs(notes)

            try:
                import Live
                Spec = Live.Clip.MidiNoteSpecification
            except Exception:
                Spec = None

            ignored_fields = []
            if Spec is not None and hasattr(clip, "add_new_notes"):
                clip.add_new_notes(tuple(Spec(**s) for s in specs))
                api_used = "add_new_notes"
            else:
                # Pre-Live-11 fallback: the tuple format has no slot for the
                # extended fields, so report which ones were dropped.
                clip.set_notes(tuple(
                    (s["pitch"], s["start_time"], s["duration"],
                     s["velocity"], s["mute"]) for s in specs))
                api_used = "set_notes"
                ignored_fields = extended_fields_in(notes)

            result = {
                "note_count": len(specs),
                "api_used": api_used,
                "midi_clip_type": midi_clip_type,
            }
            if ignored_fields:
                result["ignored_fields"] = ignored_fields
            return result
        except Exception as e:
            self.log_message("Error adding notes to clip: " + str(e))
            raise

    
    def _set_clip_name(self, track_index, clip_index, name):
        """Set the name of a clip"""
        try:
            if track_index < 0 or track_index >= len(self._song.tracks):
                raise IndexError("Track index out of range")
            
            track = self._song.tracks[track_index]
            
            if clip_index < 0 or clip_index >= len(track.clip_slots):
                raise IndexError("Clip index out of range")
            
            clip_slot = track.clip_slots[clip_index]
            
            if not clip_slot.has_clip:
                raise Exception("No clip in slot")
            
            clip = clip_slot.clip
            clip.name = name
            
            result = {
                "name": clip.name
            }
            return result
        except Exception as e:
            self.log_message("Error setting clip name: " + str(e))
            raise

    def _set_arrangement_clip_name(self, track_index, clip_index, name):
        """Set the name of a clip placed in the Arrangement timeline.

        clip_index indexes into track.arrangement_clips, in the same order
        as returned by _get_arrangement_clips (i.e. ordered by start_time).
        """
        try:
            if track_index < 0 or track_index >= len(self._song.tracks):
                raise IndexError("Track index out of range")

            track = self._song.tracks[track_index]
            arrangement_clips = list(track.arrangement_clips)

            if clip_index < 0 or clip_index >= len(arrangement_clips):
                raise IndexError("Clip index out of range")

            clip = arrangement_clips[clip_index]
            clip.name = name

            result = {
                "name": clip.name
            }
            return result
        except Exception as e:
            self.log_message("Error setting arrangement clip name: " + str(e))
            raise

    
    def _fire_clip(self, track_index, clip_index):
        """Fire a clip"""
        try:
            if track_index < 0 or track_index >= len(self._song.tracks):
                raise IndexError("Track index out of range")
            
            track = self._song.tracks[track_index]
            
            if clip_index < 0 or clip_index >= len(track.clip_slots):
                raise IndexError("Clip index out of range")
            
            clip_slot = track.clip_slots[clip_index]
            
            if not clip_slot.has_clip:
                raise Exception("No clip in slot")
            
            clip_slot.fire()
            
            result = {
                "fired": True
            }
            return result
        except Exception as e:
            self.log_message("Error firing clip: " + str(e))
            raise
    
    def _stop_clip(self, track_index, clip_index):
        """Stop a clip"""
        try:
            if track_index < 0 or track_index >= len(self._song.tracks):
                raise IndexError("Track index out of range")
            
            track = self._song.tracks[track_index]
            
            if clip_index < 0 or clip_index >= len(track.clip_slots):
                raise IndexError("Clip index out of range")
            
            clip_slot = track.clip_slots[clip_index]
            
            clip_slot.stop()
            
            result = {
                "stopped": True
            }
            return result
        except Exception as e:
            self.log_message("Error stopping clip: " + str(e))
            raise

    def _delete_clip(self, track_index, clip_index):
        """Delete the clip in the given clip slot, freeing the slot for reuse."""
        try:
            if track_index < 0 or track_index >= len(self._song.tracks):
                raise IndexError("Track index out of range")

            track = self._song.tracks[track_index]

            if clip_index < 0 or clip_index >= len(track.clip_slots):
                raise IndexError("Clip index out of range")

            clip_slot = track.clip_slots[clip_index]

            if not clip_slot.has_clip:
                return {"deleted": False, "reason": "Clip slot was already empty"}

            clip_slot.delete_clip()

            return {"deleted": True}
        except Exception as e:
            self.log_message("Error deleting clip: " + str(e))
            raise


    
    
    # ── Arrangement view implementations ──────────────────────────────────────

    def _switch_to_arrangement_view(self):
        """Switch Ableton's main window to the Arrangement view"""
        try:
            self.application().view.show_view("Arranger")
            return {"view": "Arranger"}
        except Exception as e:
            self.log_message("Error switching to arrangement view: " + str(e))
            raise


    def _get_arrangement_clips(self, track_index):
        """Return all clips placed in the Arrangement timeline for a track.

        Each clip dict contains:
          name, start_time, end_time, length, color,
          is_midi_clip, is_audio_clip, is_playing
        """
        try:
            if track_index < 0 or track_index >= len(self._song.tracks):
                raise IndexError("Track index out of range")

            track = self._song.tracks[track_index]
            clips = []

            # track.arrangement_clips is available in Live 11 / 12
            for clip in track.arrangement_clips:
                clips.append({
                    "name": clip.name,
                    "start_time": clip.start_time,
                    "end_time": clip.end_time,
                    "length": clip.length,
                    "color": clip.color,
                    "is_midi_clip": clip.is_midi_clip,
                    "is_audio_clip": clip.is_audio_clip,
                    "is_playing": clip.is_playing
                })

            return {
                "track_index": track_index,
                "track_name": track.name,
                "clip_count": len(clips),
                "clips": clips
            }
        except Exception as e:
            self.log_message("Error getting arrangement clips: " + str(e))
            raise

    def _clear_notes_from_clip(self, track_index, clip_index):
        """Remove all MIDI notes from a Session clip.

        Pairs with _add_notes_to_clip to make a real replace (clear, then add),
        which the write-only API otherwise can't do. Counts notes first so the
        result can report how many were removed.
        """
        try:
            if track_index < 0 or track_index >= len(self._song.tracks):
                raise IndexError("Track index out of range")

            track = self._song.tracks[track_index]

            if clip_index < 0 or clip_index >= len(track.clip_slots):
                raise IndexError("Clip index out of range")

            clip_slot = track.clip_slots[clip_index]

            if not clip_slot.has_clip:
                raise Exception("No clip in slot")

            clip = clip_slot.clip

            if not clip.is_midi_clip:
                raise Exception("Clip is not a MIDI clip; no notes to clear")

            self._checked_midi_clip_type_for_write(clip)

            length = clip.length

            # Count existing notes for the report (best-effort; never fatal).
            cleared = 0
            try:
                getter = getattr(clip, "get_notes_extended", None)
                if getter is not None:
                    cleared = len(list(getter(0, 128, 0.0, length)))
                else:
                    cleared = len(list(clip.get_notes(0.0, 0, length, 128)))
            except Exception:
                cleared = 0

            # Remove every note across the full pitch/time range. Prefer the
            # modern API (Live 11+); fall back to the legacy signature. Argument
            # order mirrors the get/remove _extended family:
            #   remove_notes_extended(from_pitch, pitch_span, from_time, time_span)
            # vs the legacy remove_notes(from_time, from_pitch, time_span, pitch_span).
            remover = getattr(clip, "remove_notes_extended", None)
            if remover is not None:
                remover(0, 128, 0.0, length)
            else:
                clip.remove_notes(0.0, 0, length, 128)

            return {
                "track_index": track_index,
                "clip_index": clip_index,
                "clip_name": clip.name,
                "cleared_count": cleared,
            }
        except Exception as e:
            self.log_message("Error clearing notes from clip: " + str(e))
            raise


    def _duplicate_session_clip_to_arrangement(self, track_index, clip_index, destination_time):
        """Copy a Session-view clip into the Arrangement timeline.

        Uses the real Live API:
          track.duplicate_clip_to_arrangement(clip, destination_time)

        Available in Live 11 / 12.  destination_time is in beats from the
        start of the arrangement.
        """
        try:
            if track_index < 0 or track_index >= len(self._song.tracks):
                raise IndexError("Track index out of range")

            track = self._song.tracks[track_index]

            if clip_index < 0 or clip_index >= len(track.clip_slots):
                raise IndexError("Clip slot index out of range")

            clip_slot = track.clip_slots[clip_index]

            if not clip_slot.has_clip:
                raise Exception(
                    "No clip in slot " + str(clip_index) +
                    " on track " + str(track_index)
                )

            clip = clip_slot.clip

            had_envelopes = bool(getattr(clip, "has_envelopes", False))

            # Duplicate to arrangement at the requested beat position
            new_clip = track.duplicate_clip_to_arrangement(clip, float(destination_time))

            result = {
                "success": True,
                "track_index": track_index,
                "track_name": track.name,
                "clip_name": clip.name,
                "destination_time": destination_time
            }
            # Live 12.4.5 sometimes drops clip envelopes here (seen on tracks
            # with an instrument). Say so instead of failing silently.
            if had_envelopes and new_clip is not None:
                if not bool(getattr(new_clip, "has_envelopes", False)):
                    result["automation_lost"] = True
                    result["warning"] = (
                        "The Session clip has automation, but the Arrangement "
                        "copy has none (a known Live 12.4.5 issue on tracks "
                        "with an instrument). The Live API cannot add new "
                        "envelopes to Arrangement clips, so redraw it in Live "
                        "or check the copy with get_clip_automation.")
            return result
        except Exception as e:
            self.log_message("Error duplicating clip to arrangement: " + str(e))
            raise

    def _create_locator(self, name, time_val):
        """Move, toggle and discover on separate ticks; never toggle an existing cue."""
        target = finite_number(time_val, "time", 0, 1e9)
        if not isinstance(name, str) or len(name) > 256:
            raise ValueError("Locator name must be a string of at most 256 characters")
        song = self._song
        if song.is_playing:
            raise ValueError("Stop playback before creating a locator")
        original = float(song.current_song_time)
        existing = [cue for cue in song.cue_points if abs(cue.time - target) < 1e-3]
        if len(existing) > 1:
            raise ValueError("Multiple locators at this time")
        if existing:
            apply_changes([(existing[0], "name", name)])
            return {"success": True, "time": existing[0].time, "name": existing[0].name, "created": False}
        state = {"phase": "position", "cue": None, "toggled": False}
        before = list(song.cue_points)
        def cleanup(failed):
            # A cue toggle has no object-specific delete API. Only undo our cue
            # while both its identity and the stopped playhead remain owned.
            try:
                if failed and state["toggled"]:
                    matches = [cue for cue in song.cue_points if abs(cue.time - target) < 1e-3]
                    owned = [cue for cue in matches if not any(same_live_object(cue, old) for old in before)]
                    if matches:
                        if (len(matches) != 1 or len(owned) != 1 or song.is_playing or
                                abs(song.current_song_time - target) >= 1e-3):
                            raise CommandFailure("rollback_incomplete", "Created locator could not be safely removed; inspect the set")
                        song.set_or_delete_cue()
            finally:
                if not song.is_playing and abs(song.current_song_time - target) < 1e-3:
                    song.current_song_time = original
        def step():
            if song.is_playing:
                raise CommandFailure("state_changed", "Playback started during locator creation")
            if state["phase"] == "position":
                if abs(song.current_song_time - target) >= 1e-3:
                    return _WAIT_FOR_TICK
                if any(abs(cue.time - target) < 1e-3 for cue in song.cue_points):
                    raise CommandFailure("state_changed", "A locator appeared before creation")
                state["toggled"] = True
                song.set_or_delete_cue()
                state["phase"] = "lookup"
                return _WAIT_FOR_TICK
            matches = [cue for cue in song.cue_points if abs(cue.time - target) < 1e-3 and
                       not any(same_live_object(cue, old) for old in before)]
            if not matches:
                return _WAIT_FOR_TICK
            if len(matches) != 1:
                raise CommandFailure("ambiguous_target", "Cannot identify created locator")
            cue = matches[0]
            apply_changes([(cue, "name", name)])
            return {"success": True, "time": cue.time, "name": cue.name, "created": True}
        try:
            song.current_song_time = target
        except Exception:
            cleanup(True)
            raise
        return DeferredOperation(step, cleanup, max_ticks=20)

    def _get_locators(self, params):
        return {"locators": [self._target_record(cue, cue_index=i, time=float(cue.time)) for i, cue in enumerate(self._song.cue_points[:1024])]}



    # ══ 2.x command surface ══════════════════════════════════════════════
    #
    # Every 2.x handler takes the raw params dict and is dispatched through
    # INTEGRATION_COMMANDS, so it runs on Live's main thread inside the undo
    # step and safety check that _execute_command opens for every command.

    def _v2_track(self, params, allow_master=False):
        """Resolve (track, track_type, index) from track_index/track_type."""
        track_type = params.get("track_type", "track")
        if track_type == "master":
            if not allow_master:
                raise ValueError("This command does not support the master track")
            return self._song.master_track, "master", None
        if track_type == "track":
            tracks = self._song.tracks
        elif track_type == "return":
            tracks = self._song.return_tracks
        else:
            raise ValueError("track_type must be 'track', 'return'%s, got %s"
                             % (" or 'master'" if allow_master else "",
                                _short_repr(track_type)))
        index = check_int("track_index", params.get("track_index"))
        if index < 0 or index >= len(tracks):
            raise IndexError("Track index %d out of range (%d %s track(s))"
                             % (index, len(tracks), track_type))
        return tracks[index], track_type, index

    def _v2_scene(self, params, key="scene_index"):
        index = check_int(key, params.get(key))
        scenes = self._song.scenes
        if index < 0 or index >= len(scenes):
            raise IndexError("Scene index %d out of range (%d scene(s))"
                             % (index, len(scenes)))
        return scenes[index], index

    @staticmethod
    def _param_display(param, value=None):
        try:
            v = param.value if value is None else value
            return str(param.str_for_value(v))
        except Exception:
            return None

    # ── Track and scene management ───────────────────────────────────────

    def _delete_return_track(self, params):
        index = check_int("return_index", params.get("return_index"))
        returns = self._song.return_tracks
        if index < 0 or index >= len(returns):
            raise IndexError("Return index %d out of range (%d return track(s))"
                             % (index, len(returns)))
        name = str(returns[index].name)
        self._song.delete_return_track(index)
        return {"deleted_index": index, "deleted_name": name,
                "return_track_count": len(self._song.return_tracks)}

    def _fire_scene(self, params):
        scene, index = self._v2_scene(params)
        scene.fire()
        return {"scene_index": index, "name": str(scene.name)}

    def _set_scene_properties(self, params):
        scene, index = self._v2_scene(params)
        plan = []
        if params.get("name") is not None:
            plan.append(("name", str(params["name"])))
        if params.get("tempo") is not None:
            plan.append(("tempo", check_number("tempo", params["tempo"], 20.0, 999.0)))
        if params.get("tempo_enabled") is not None:
            plan.append(("tempo_enabled", check_bool("tempo_enabled", params["tempo_enabled"])))
        if params.get("time_signature_numerator") is not None:
            plan.append(("time_signature_numerator", check_int(
                "time_signature_numerator", params["time_signature_numerator"], 1, 99)))
        if params.get("time_signature_denominator") is not None:
            den = check_int("time_signature_denominator",
                            params["time_signature_denominator"])
            if den not in (1, 2, 4, 8, 16):
                raise ValueError("time_signature_denominator must be 1, 2, 4, 8 or 16")
            plan.append(("time_signature_denominator", den))
        if params.get("color_index") is not None:
            plan.append(("color_index", check_int("color_index", params["color_index"], 0, 69)))
        if not plan:
            raise ValueError("Nothing to change")
        for attr, value in plan:
            setattr(scene, attr, value)
        return {"scene_index": index, "name": str(scene.name),
                "changed": [attr for attr, _ in plan],
                "tempo": self._safe_attr(scene, "tempo", float),
                "tempo_enabled": self._safe_attr(scene, "tempo_enabled", bool)}

    # ── Clips ─────────────────────────────────────────────────────────────

    def _v2_clip(self, params):
        location = params.get("clip_location", "session")
        return self._resolve_automation_clip(
            params.get("track_index"), params.get("clip_index"), location)

    @staticmethod
    def _write_clip_range(clip, start_key, start, end_key, end):
        """Write a start/end pair; None leaves that side as it is."""
        # Live rejects a start at or after the current end (and vice
        # versa), so move whichever side keeps the range valid first.
        writes = [(start_key, start), (end_key, end)]
        if start is not None and end is not None and start >= float(getattr(clip, end_key)):
            writes.reverse()
        for key, value in writes:
            if value is not None:
                setattr(clip, key, value)

    def _set_clip_properties(self, params):
        track, clip = self._v2_clip(params)
        is_audio = bool(getattr(clip, "is_audio_clip", False))
        simple = []

        def want(key):
            return params.get(key) is not None

        if want("name"):
            simple.append(("name", str(params["name"])))
        for key in ("looping", "muted", "legato"):
            if want(key):
                simple.append((key, check_bool(key, params[key])))
        if want("color_index"):
            simple.append(("color_index", check_int("color_index", params["color_index"], 0, 69)))
        if want("launch_mode"):
            simple.append(("launch_mode", lookup_choice(
                "launch_mode", params["launch_mode"], LAUNCH_MODES)))
        if want("launch_quantization"):
            simple.append(("launch_quantization", check_int(
                "launch_quantization", params["launch_quantization"], 0, 14)))
        if want("velocity_amount"):
            simple.append(("velocity_amount", check_number(
                "velocity_amount", params["velocity_amount"], 0.0, 1.0)))
        audio_only = []
        if want("gain"):
            audio_only.append(("gain", check_number("gain", params["gain"], 0.0, 1.0)))
        if want("pitch_coarse"):
            audio_only.append(("pitch_coarse", check_int("pitch_coarse", params["pitch_coarse"], -48, 48)))
        if want("pitch_fine"):
            audio_only.append(("pitch_fine", check_number("pitch_fine", params["pitch_fine"], -50.0, 50.0)))
        if want("warping"):
            audio_only.append(("warping", check_bool("warping", params["warping"])))
        if want("warp_mode"):
            audio_only.append(("warp_mode", lookup_choice("warp_mode", params["warp_mode"], WARP_MODES)))
        if audio_only and not is_audio:
            raise ValueError("%s only apply to audio clips"
                             % ", ".join(k for k, _ in audio_only))

        ranges = []
        for start_key, end_key in (("loop_start", "loop_end"),
                                   ("start_marker", "end_marker")):
            start = params.get(start_key)
            end = params.get(end_key)
            if start is None and end is None:
                continue
            start = None if start is None else check_number(start_key, start)
            end = None if end is None else check_number(end_key, end)
            new_start = start if start is not None else float(getattr(clip, start_key))
            new_end = end if end is not None else float(getattr(clip, end_key))
            if new_end <= new_start:
                raise ValueError("%s (%s) must be after %s (%s)"
                                 % (end_key, new_end, start_key, new_start))
            ranges.append((start_key, start, end_key, end))

        if not (simple or audio_only or ranges):
            raise ValueError("Nothing to change")

        for attr, value in simple + audio_only:
            setattr(clip, attr, value)
        for start_key, start, end_key, end in ranges:
            self._write_clip_range(clip, start_key, start, end_key, end)

        state = {}
        for key in ("name", "looping", "loop_start", "loop_end", "start_marker",
                    "end_marker", "length", "muted", "launch_mode",
                    "launch_quantization", "legato", "color_index"):
            state[key] = self._safe_attr(clip, key)
        if is_audio:
            for key in ("gain", "pitch_coarse", "pitch_fine", "warping", "warp_mode"):
                state[key] = self._safe_attr(clip, key)
        return {"track_name": str(track.name),
                "clip_location": params.get("clip_location", "session"),
                "clip_index": params.get("clip_index"),
                "changed": [k for k, _ in simple + audio_only]
                           + [k for r in ranges for k in (r[0], r[2])
                              if params.get(k) is not None],
                "clip": state}

    def _edit_clip(self, params):
        action = params.get("action")
        track, clip = self._v2_clip(params)
        result = {"action": action, "track_name": str(track.name),
                  "clip_name": str(clip.name)}
        if action == "quantize":
            grid = lookup_choice("grid", params.get("grid", "1/16"), QUANTIZE_GRIDS)
            amount = check_number("amount", params.get("amount", 1.0), 0.0, 1.0)
            clip.quantize(grid, amount)
            result.update({"grid": params.get("grid", "1/16"), "amount": amount})
        elif action == "crop":
            clip.crop()
        elif action == "duplicate_loop":
            clip.duplicate_loop()
        elif action == "duplicate_region":
            if not getattr(clip, "is_midi_clip", False):
                raise ValueError("duplicate_region works on MIDI clips only")
            start = check_number("region_start", params.get("region_start"))
            length = check_number("region_length", params.get("region_length"))
            if length <= 0:
                raise ValueError("region_length must be > 0")
            dest = check_number("destination_time", params.get("destination_time"))
            pitch = check_int("pitch", params.get("pitch", -1), -1, 127)
            transpose = check_int("transposition", params.get("transposition", 0), -127, 127)
            clip.duplicate_region(start, length, dest, pitch, transpose)
            result.update({"region_start": start, "region_length": length,
                           "destination_time": dest})
        elif action == "duplicate_slot":
            if params.get("clip_location", "session") != "session":
                raise ValueError("duplicate_slot works on Session clips only")
            index = params.get("clip_index")
            slots = list(track.clip_slots)
            below = index + 1
            if below < len(slots) and slots[below].has_clip:
                raise ValueError(
                    "Slot %d below already holds clip '%s'; Live would overwrite it. "
                    "Use edit_structure duplicate_clip with an empty destination slot."
                    % (below, str(slots[below].clip.name)))
            new_index = track.duplicate_clip_slot(index)
            result["new_clip_index"] = int(new_index)
        else:
            raise ValueError("action must be one of quantize, crop, duplicate_loop, "
                             "duplicate_region, duplicate_slot; got %s"
                             % _short_repr(action))
        for key in ("length", "loop_start", "loop_end"):
            result[key] = self._safe_attr(clip, key, float)
        return result

    # ── Arrangement clips ────────────────────────────────────────────────

    def _create_arrangement_clip(self, params):
        """Create a clip directly in the Arrangement (Track.create_midi_clip /
        Track.create_audio_clip), without the Session detour."""
        track, _, index = self._v2_track(params)
        start = check_number("start_time", params.get("start_time"), 0.0)
        path = params.get("path")
        notes = params.get("notes")
        if path:
            if notes:
                raise ValueError("notes cannot be added to an audio clip")
            if not getattr(track, "has_audio_input", False):
                raise ValueError("Audio clips need an audio track")
            if not hasattr(track, "create_audio_clip"):
                raise RuntimeError("Track.create_audio_clip needs Live 12.0 or newer")
            path = str(path)
            if not os.path.isabs(path) or not os.path.isfile(path):
                raise ValueError("path must be an absolute path to an existing audio file")
            clip = track.create_audio_clip(path, start)
        else:
            length = check_number("length", params.get("length", 4.0), 0.0)
            if length <= 0:
                raise ValueError("length must be > 0")
            if not getattr(track, "has_midi_input", False):
                raise ValueError("MIDI clips need a MIDI track (pass path for an audio clip)")
            if not hasattr(track, "create_midi_clip"):
                raise RuntimeError("Track.create_midi_clip needs Live 12.0 or newer")
            specs = normalize_note_specs(notes) if notes else []
            clip = track.create_midi_clip(start, length)
            if specs:
                import Live
                clip.add_new_notes(tuple(
                    Live.Clip.MidiNoteSpecification(**s) for s in specs))
        if params.get("name"):
            clip.name = str(params["name"])
        clip_index = None
        for i, c in enumerate(track.arrangement_clips):
            if c == clip or abs(float(c.start_time) - start) < 1e-6:
                clip_index = i
                break
        return {"track_index": index, "track_name": str(track.name),
                "clip_index": clip_index, "name": str(clip.name),
                "start_time": float(clip.start_time),
                "end_time": float(clip.end_time),
                "is_audio_clip": bool(getattr(clip, "is_audio_clip", False)),
                "note_count": len(notes) if notes else 0}

    def _delete_arrangement_clip(self, params):
        track, clip = self._resolve_automation_clip(
            params.get("track_index"), params.get("clip_index"), "arrangement")
        info = {"name": str(clip.name), "start_time": float(clip.start_time)}
        track.delete_clip(clip)
        info["remaining_clips"] = len(track.arrangement_clips)
        return info

    # ── Automation read-back ─────────────────────────────────────────────

    def _parameter_catalog(self, track):
        """[(param, descriptor)] for every automatable parameter on a track."""
        out = []
        mixer = track.mixer_device
        out.append((mixer.volume, {"parameter_type": "volume", "label": "Volume"}))
        out.append((mixer.panning, {"parameter_type": "panning", "label": "Pan"}))
        for i, send in enumerate(mixer.sends):
            out.append((send, {"parameter_type": "send", "send_index": i,
                               "label": "Send %s" % str(getattr(send, "name", i))}))
        for d_i, device in enumerate(track.devices):
            for p_i, p in enumerate(device.parameters):
                out.append((p, {"parameter_type": "device", "device_index": d_i,
                                "parameter_index": p_i,
                                "label": "%s: %s" % (str(device.name), str(p.name))}))
        return out

    def _read_envelope(self, envelope, clip, param, sample_step):
        end = max(float(clip.length), float(self._safe_attr(clip, "loop_end", float, 0.0)),
                  float(self._safe_attr(clip, "end_marker", float, 0.0)))
        data = {"min": float(param.min), "max": float(param.max)}
        events = None
        if hasattr(envelope, "events_in_range"):
            try:
                raw = envelope.events_in_range(0.0, end)
                times = [float(e.time) for e in raw]
                events = envelope_points_in_parameter_units(envelope, times, end)
            except Exception:
                events = None
        if events is not None:
            data["raw_event_count"] = len(events)
            points = compress_envelope_events(events)
            data["truncated"] = len(points) > MAX_ENVELOPE_EVENTS
            data["points"] = points[:MAX_ENVELOPE_EVENTS]
        if sample_step is not None or events is None:
            step = check_number("sample_step", sample_step if sample_step is not None else 0.25,
                                MIN_AUTOMATION_RESOLUTION)
            n = min(int(end / step) + 1, MAX_ENVELOPE_EVENTS)
            data["samples"] = [{"time": round(k * step, 6),
                                "value": float(envelope.value_at_time(k * step))}
                               for k in range(n)]
        return data

    def _get_clip_automation(self, params):
        """Read clip envelopes back: breakpoints via Envelope.events_in_range,
        optional regular samples via value_at_time."""
        track, clip = self._v2_clip(params)
        parameter_type = params.get("parameter_type", "all")
        sample_step = params.get("sample_step")
        result = {"track_name": str(track.name), "clip_name": str(clip.name),
                  "clip_location": params.get("clip_location", "session"),
                  "clip_length": float(clip.length),
                  "has_envelopes": self._safe_attr(clip, "has_envelopes", bool)}
        if parameter_type == "all":
            catalog = self._parameter_catalog(track)
            envelopes = []
            if hasattr(clip, "automation_envelopes"):
                found = list(clip.automation_envelopes)
                for env in found:
                    param = env.parameter
                    desc = {"label": str(getattr(param, "name", "?"))}
                    for p, d in catalog:
                        if p == param:
                            desc = dict(d)
                            break
                    desc.update(self._read_envelope(env, clip, param, sample_step))
                    envelopes.append(desc)
            else:
                # Older Live: probe every parameter on the track.
                for p, d in catalog:
                    env = clip.automation_envelope(p)
                    if env is not None:
                        desc = dict(d)
                        desc.update(self._read_envelope(env, clip, p, sample_step))
                        envelopes.append(desc)
            result["envelopes"] = envelopes
            return result
        param, label = self._resolve_automation_parameter(
            track, parameter_type, params.get("device_index"),
            params.get("parameter_index"), params.get("send_index"))
        env = clip.automation_envelope(param)
        result["parameter"] = label
        if env is None:
            result["envelopes"] = []
            return result
        desc = {"label": label, "parameter_type": parameter_type}
        desc.update(self._read_envelope(env, clip, param, sample_step))
        result["envelopes"] = [desc]
        return result

    # ── Devices without the browser ──────────────────────────────────────

    def _insert_device(self, params):
        """Track.insert_device(name, index): native Live devices by name,
        no browser walk (Live 12.3+)."""
        track, track_type, index = self._v2_track(params, allow_master=True)
        name = params.get("device_name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("device_name must be a non-empty string, e.g. 'EQ Eight'")
        position = check_int("device_index", params.get("device_index", -1), -1)
        if not hasattr(track, "insert_device"):
            raise RuntimeError("Track.insert_device needs Live 12.3 or newer; use "
                               "load_instrument_or_effect with a browser URI instead")
        before = len(track.devices)
        if position > before:
            raise IndexError("device_index %d out of range (track has %d device(s))"
                             % (position, before))
        try:
            device = track.insert_device(name.strip(), position)
        except Exception as e:
            raise RuntimeError(
                "Live could not insert %s: %s. insert_device takes native Live "
                "devices by their browser name (e.g. 'Operator', 'Drift', "
                "'EQ Eight', 'Auto Filter', 'Compressor'); plug-ins, presets "
                "and Max devices still need load_instrument_or_effect."
                % (_short_repr(name), e))
        devices = list(track.devices)
        new_index = position if position >= 0 else len(devices) - 1
        for i, d in enumerate(devices):
            if device is not None and d == device:
                new_index = i
                break
        new = devices[new_index]
        return {"track_type": track_type, "track_index": index,
                "track_name": str(track.name), "device_index": new_index,
                "device_name": str(new.name),
                "class_name": str(getattr(new, "class_name", "")),
                "parameter_count": len(list(new.parameters)),
                "device_count": len(devices)}

    # ── Scale ────────────────────────────────────────────────────────────

    def _known_scale_names(self):
        try:
            import Live
            raw = Live.Song.get_all_scales_ordered()
            names = []
            for entry in raw:
                if isinstance(entry, str):
                    names.append(entry)
                elif isinstance(entry, (tuple, list)) and entry and isinstance(entry[0], str):
                    names.append(entry[0])
            if names:
                return names
        except Exception:
            pass
        return list(DEFAULT_SCALE_NAMES)

    def _read_scale(self, params=None):
        song = self._song
        root = self._safe_attr(song, "root_note", int, 0)
        intervals = list(getattr(song, "scale_intervals", []) or [])
        result = {
            "root_note": root,
            "root_name": NOTE_NAMES[root % 12],
            "scale_name": self._safe_attr(song, "scale_name", str),
            "scale_mode": self._safe_attr(song, "scale_mode", bool),
            "scale_intervals": [int(i) for i in intervals],
            "note_names": scale_note_names(root, intervals),
        }
        if params and params.get("include_available"):
            result["available_scales"] = self._known_scale_names()
        return result

    def _set_scale(self, params):
        song = self._song
        plan = []
        if params.get("root_note") is not None:
            plan.append(("root_note", parse_root_note(params["root_note"])))
        if params.get("scale_name") is not None:
            plan.append(("scale_name", match_scale_name(
                params["scale_name"], self._known_scale_names())))
        if params.get("scale_mode") is not None:
            plan.append(("scale_mode", check_bool("scale_mode", params["scale_mode"])))
        if not plan:
            raise ValueError("Nothing to change: pass root_note, scale_name or scale_mode")
        old = self._read_scale()
        for attr, value in plan:
            if not hasattr(song, attr):
                raise RuntimeError("Song.%s needs Live 12 or newer" % attr)
            setattr(song, attr, value)
        return {"old": old, "new": self._read_scale()}

    # ── Transport ────────────────────────────────────────────────────────

    def _transport_state(self):
        song = self._song
        s = lambda attr, cast=None: self._safe_attr(song, attr, cast)
        return {
            "is_playing": s("is_playing", bool),
            "current_song_time": s("current_song_time", float),
            "tempo": s("tempo", float),
            "signature_numerator": s("signature_numerator", int),
            "signature_denominator": s("signature_denominator", int),
            "loop": s("loop", bool),
            "loop_start": s("loop_start", float),
            "loop_length": s("loop_length", float),
            "song_length": s("song_length", float),
            "metronome": s("metronome", bool),
            "record_mode": s("record_mode", bool),
            "arrangement_overdub": s("arrangement_overdub", bool),
            "session_record": s("session_record", bool),
            "punch_in": s("punch_in", bool),
            "punch_out": s("punch_out", bool),
            "clip_trigger_quantization": s("clip_trigger_quantization", int),
            "swing_amount": s("swing_amount", float),
            "can_undo": s("can_undo", bool),
            "can_redo": s("can_redo", bool),
            "can_capture_midi": s("can_capture_midi", bool),
            "cue_points": [{"name": str(c.name), "time": float(c.time)}
                           for c in getattr(song, "cue_points", [])],
        }

    def _set_transport(self, params):
        song = self._song
        plan = []
        # Tempo, signature, metronome, overdub and swing are upstream's
        # set_song_settings; this tool covers loop, recording, punch and
        # launch quantization, which upstream leaves out.
        moved = [k for k in ("metronome", "arrangement_overdub", "signature_numerator",
                             "signature_denominator", "swing_amount", "tempo")
                 if params.get(k) is not None]
        if moved:
            raise ValueError("Use set_song_settings for: " + ", ".join(moved))
        for key in ("loop", "record_mode", "session_record", "punch_in", "punch_out"):
            if params.get(key) is not None:
                plan.append((key, check_bool(key, params[key])))
        if params.get("loop_start") is not None:
            plan.append(("loop_start", check_number("loop_start", params["loop_start"], 0.0)))
        if params.get("loop_length") is not None:
            length = check_number("loop_length", params["loop_length"], 0.0)
            if length <= 0:
                raise ValueError("loop_length must be > 0")
            plan.append(("loop_length", length))
        if params.get("clip_trigger_quantization") is not None:
            plan.append(("clip_trigger_quantization", check_int(
                "clip_trigger_quantization", params["clip_trigger_quantization"], 0, 13)))
        if not plan:
            raise ValueError("Nothing to change")
        for attr, value in plan:
            setattr(song, attr, value)

        def report():
            # Live applies transport writes on its next tick; reading them
            # back right away returns the old values.
            state = self._transport_state()
            warnings = []
            for attr, value in plan:
                actual = state.get(attr)
                if isinstance(value, float) and actual is not None and abs(actual - value) > 1e-6:
                    warnings.append(
                        "%s is %s, not %s: Live does not place the loop beyond the "
                        "song end (song_length %s). Add clips further out or use a "
                        "shorter loop." % (attr, actual, value, state.get("song_length")))
            return {"changed": [a for a, _ in plan], "state": state,
                    "warnings": warnings}
        return DeferredOperation(report, max_ticks=4)

    def _transport_action(self, params):
        song = self._song
        action = params.get("action")
        if action == "continue_playing":
            song.continue_playing()
        elif action == "jump_by":
            song.jump_by(check_number("beats", params.get("beats")))
        elif action == "jump_to_next_cue":
            if not song.can_jump_to_next_cue:
                raise ValueError("No locator after the current position")
            song.jump_to_next_cue()
        elif action == "jump_to_prev_cue":
            if not song.can_jump_to_prev_cue:
                raise ValueError("No locator before the current position")
            song.jump_to_prev_cue()
        elif action == "tap_tempo":
            song.tap_tempo()
        elif action == "capture_midi":
            if not getattr(song, "can_capture_midi", False):
                raise ValueError("Nothing to capture: play some MIDI into an armed "
                                 "or monitored track first")
            song.capture_midi()
        elif action == "re_enable_automation":
            song.re_enable_automation()
        else:
            raise ValueError("action must be one of continue_playing, "
                             "jump_by, jump_to_next_cue, jump_to_prev_cue, tap_tempo, "
                             "capture_midi, re_enable_automation (stop_all_clips is "
                             "its own tool); got %s"
                             % _short_repr(action))
        # Read the playhead on the next tick, after Live has applied the jump.
        return DeferredOperation(lambda: {
            "action": action,
            "current_song_time": self._safe_attr(song, "current_song_time", float),
            "is_playing": self._safe_attr(song, "is_playing", bool)}, max_ticks=4)

    def _undo(self, params=None):
        if not self._song.can_undo:
            raise ValueError("Nothing to undo")
        self._song.undo()
        return {"can_undo": bool(self._song.can_undo),
                "can_redo": bool(self._song.can_redo)}

    def _redo(self, params=None):
        if not self._song.can_redo:
            raise ValueError("Nothing to redo")
        self._song.redo()
        return {"can_undo": bool(self._song.can_undo),
                "can_redo": bool(self._song.can_redo)}

    # ── Changes that need several of Live's ticks ────────────────────────

    def _ticking_operation(self, flow, restore):
        """Run a change that has to wait for Live in between.

        flow() is a generator: it yields _WAIT_FOR_TICK to wait and its result
        at the end. If it raises, the generator restore() brings the old state
        back the same way, and the error tells whether that worked.
        """
        state = {"steps": flow(), "error": None, "settled": False}

        def step():
            if state["error"] is None:
                try:
                    return next(state["steps"])
                except Exception as error:
                    state["error"], state["steps"] = error, restore()
            details = {"rollback_complete": True}
            try:
                next(state["steps"])
                return _WAIT_FOR_TICK
            except StopIteration:
                pass
            except Exception as error:
                details = {"rollback_complete": False, "rollback_error": str(error)}
            state["settled"] = True
            raise CommandFailure("mutation_failed", str(state["error"]), details)

        def cleanup(failed):
            # Cancelled or out of time: there are no more ticks to wait for.
            if failed and not state["settled"]:
                state["settled"] = True
                for _ in restore():
                    pass

        return DeferredOperation(step, cleanup)

    # ── Sidechain source and device routing ──────────────────────────────

    def _routing_ports(self, device):
        """[(port, owner, attribute prefix)] of everything Live lets us route.

        That is the sidechain input of the Compressor and the audio and MIDI
        ports of Max for Live devices. Other devices with a sidechain (Glue
        Compressor, Multiband Dynamics, Gate, Auto Filter, ...) do not have it
        in Live's API.
        """
        ports = []
        if hasattr(device, "available_input_routing_types"):
            ports.append(("sidechain", device, "input_routing_"))
        for kind in ("audio_inputs", "audio_outputs", "midi_inputs", "midi_outputs"):
            for i, io in enumerate(self._safe_attr(device, kind, list, [])):
                ports.append(("%s:%d" % (kind, i), io, "routing_"))
        return ports

    @staticmethod
    def _sidechain_switch(device):
        return next((p for p in device.parameters if str(p.name) == "S/C On"), None)

    def _device_routing_record(self, track, kind, index, device, path):
        record = self._target_record(device, track_type=kind, track_index=index,
                                     track_name=str(track.name), device_path=path,
                                     class_name=str(device.class_name), ports=[])
        for port, owner, prefix in self._routing_ports(device):
            record["ports"].append({
                "port": port,
                "source": str(getattr(owner, prefix + "type").display_name),
                "channel": str(getattr(owner, prefix + "channel").display_name),
                "available_sources": [str(option.display_name) for option in
                                      getattr(owner, "available_" + prefix + "types")],
                "available_channels": [str(option.display_name) for option in
                                       getattr(owner, "available_" + prefix + "channels")]})
        switch = self._sidechain_switch(device)
        if switch is not None:
            record["sidechain_on"] = bool(switch.value)
        if not record["ports"]:
            record["note"] = ("Live's API has no routing for this device. If it has a sidechain, "
                              "its source can only be chosen by hand.")
        return record

    def _get_device_routing(self, params):
        track, kind, index = self._resolve_track(params)
        _, device, path = self._resolve_device(params)
        return self._device_routing_record(track, kind, index, device, path)

    @staticmethod
    def _same_routing(left, right):
        # Live makes a new object on every read; compare what they stand for.
        return same_live_object(left, right) or (
            str(left.display_name) == str(right.display_name)
            and same_live_object(getattr(left, "attached_object", None),
                                 getattr(right, "attached_object", None)))

    @staticmethod
    def _routing_option(label, wanted, options):
        """Find a routing option by its name, its track's name, or either one loosely."""
        def loose(name):
            # "3-DK Kick" or "A-Hall" in the list, "DK Kick" or "hall" in the request
            head, dash, tail = str(name).strip().lower().partition("-")
            return tail if dash and (head.isdigit() or len(head) == 1) else head + dash + tail

        def track_name(option):
            return str(getattr(getattr(option, "attached_object", None), "name", ""))

        for matches in (
                [o for o in options if str(o.display_name) == wanted],
                [o for o in options if track_name(o) == wanted],
                [o for o in options if loose(wanted) in (loose(o.display_name), loose(track_name(o)))]):
            if len(matches) == 1:
                return matches[0]
            if matches:
                raise ValueError("%s %s is ambiguous: %s%s" % (
                    label, _short_repr(wanted), ", ".join(str(o.display_name) for o in matches[:20]),
                    ". Use source_track_index." if label == "source" else ""))
        raise ValueError("No %s %s. Available: %s" % (
            label, _short_repr(wanted), ", ".join(str(o.display_name) for o in options[:60])))

    def _set_device_routing(self, params):
        track, kind, index = self._resolve_track(params)
        _, device, path = self._resolve_device(params)
        ports = self._routing_ports(device)
        if not ports:
            raise ValueError("Live's API has no routing for %s. It only offers the sidechain of the "
                             "Compressor and the ports of Max for Live devices." % str(device.name))
        wanted_port = params.get("port") or ports[0][0]
        found = [entry for entry in ports if entry[0] == wanted_port]
        if not found:
            raise ValueError("port must be one of %s" % ", ".join(entry[0] for entry in ports))
        _, owner, prefix = found[0]
        type_attr, channel_attr = prefix + "type", prefix + "channel"
        switch = self._sidechain_switch(device)

        types = list(getattr(owner, "available_" + type_attr + "s"))
        source, channel = params.get("source"), params.get("channel")
        turn_on = params.get("sidechain_on")
        new_type = None
        if source is not None and (not isinstance(source, str) or not source.strip()
                                   or params.get("source_track_index") is not None):
            raise ValueError("Give either source, a name, or source_track_index")
        if params.get("source_track_index") is not None:
            wanted, _, _ = self._resolve_track({
                "track_index": params["source_track_index"],
                "track_type": params.get("source_track_type", "track")})
            new_type = next((o for o in types if same_live_object(
                getattr(o, "attached_object", None), wanted)), None)
            if new_type is None:
                raise ValueError("Live does not offer track %s as a source here" % _short_repr(str(wanted.name)))
        elif source is not None:
            new_type = self._routing_option("source", source, types)
        if turn_on is not None:
            check_bool("sidechain_on", turn_on)
            if switch is None:
                raise ValueError("%s has no sidechain switch" % str(device.name))
        elif new_type is not None and switch is not None:
            # A source does nothing without the switch, so choosing one turns it on
            # and choosing "No Input" turns it off.
            turn_on = str(getattr(new_type, "category", "")).split(".")[-1] != "none"
        if new_type is None and channel is None and turn_on is None:
            raise ValueError("Nothing to change: give source, channel or sidechain_on")
        old_type, old_channel = getattr(owner, type_attr), getattr(owner, channel_attr)
        old_switch = switch.value if switch is not None else None

        def flow():
            if new_type is not None:
                setattr(owner, type_attr, new_type)
                yield _WAIT_FOR_TICK  # the list of channels follows the source
                if not self._same_routing(getattr(owner, type_attr), new_type):
                    raise ValueError("Live did not take over the source")
            new_channel = None
            if channel is not None:
                new_channel = self._routing_option(
                    "channel", str(channel), list(getattr(owner, "available_" + channel_attr + "s")))
                setattr(owner, channel_attr, new_channel)
            if turn_on is not None:
                switch.value = 1.0 if turn_on else 0.0
            yield _WAIT_FOR_TICK
            if new_channel is not None and not self._same_routing(getattr(owner, channel_attr), new_channel):
                raise ValueError("Live did not take over the channel")
            if turn_on is not None and bool(switch.value) != turn_on:
                raise ValueError("Live did not switch the sidechain")
            yield self._device_routing_record(track, kind, index, device, path)

        def restore():
            setattr(owner, type_attr, old_type)
            yield _WAIT_FOR_TICK
            setattr(owner, channel_attr, old_channel)
            if switch is not None:
                switch.value = old_switch
            yield _WAIT_FOR_TICK
            if not (self._same_routing(getattr(owner, type_attr), old_type)
                    and self._same_routing(getattr(owner, channel_attr), old_channel)):
                raise ValueError("The old source could not be restored")

        return self._ticking_operation(flow, restore)

    # ── Monitoring and track colors ──────────────────────────────────────

    def _set_track_monitoring(self, params):
        track, kind, index = self._resolve_track(params)
        state = lookup_choice("monitoring", params.get("monitoring"), MONITORING_STATES)
        try:
            track.current_monitoring_state
        except (AttributeError, RuntimeError):
            raise ValueError("%s has no monitor switch; only audio and MIDI tracks have one"
                             % _short_repr(str(track.name)))
        names = dict((value, name) for name, value in MONITORING_STATES.items())
        return self._transaction(
            [(track, "current_monitoring_state", state)],
            lambda: self._target_record(track, track_type=kind, track_index=index,
                                        monitoring=names[int(track.current_monitoring_state)]))

    @staticmethod
    def _color_change(entry):
        """(attribute, value) of a {color: 0xRRGGBB} or {color_index: 0..69} entry."""
        if not isinstance(entry, dict) or ("color" in entry) == ("color_index" in entry):
            raise ValueError("Give either color (RGB integer) or color_index")
        if "color" in entry:
            return "color", check_int("color", entry["color"], 0, 0xFFFFFF)
        return "color_index", check_int("color_index", entry["color_index"], 0, 69)

    def _set_track_color(self, params):
        """Color the listed tracks, or every track whose name starts with a known prefix."""
        plan, unmatched = [], []
        if params.get("prefixes") is not None:
            prefixes = params["prefixes"]
            if not isinstance(prefixes, dict) or not prefixes:
                raise ValueError("prefixes must map a name prefix to a color")
            changes = dict((prefix.strip().upper(), self._color_change(entry))
                           for prefix, entry in prefixes.items())
            for kind, tracks in (("track", self._song.tracks), ("return", self._song.return_tracks)):
                for index, track in enumerate(tracks):
                    word = re.search(r"[^\W_]+", str(track.name))
                    change = changes.get(word.group(0).upper()) if word else None
                    if change:
                        plan.append((track, kind, index, change))
                    else:
                        unmatched.append(str(track.name))
        else:
            entries = params.get("tracks")
            if not isinstance(entries, list) or not entries:
                raise ValueError("Give tracks, a list of {track_index, color or color_index}, or prefixes")
            for entry in entries:
                change = self._color_change(entry)
                plan.append(self._resolve_track(entry) + (change,))
        old_colors = [int(track.color) for track, _, _, _ in plan]

        def report(**extra):
            return dict(extra, unmatched=unmatched, tracks=[self._target_record(
                track, track_type=kind, track_index=index, old_color="#%06X" % old,
                color="#%06X" % int(track.color), color_index=self._safe_attr(track, "color_index", int))
                for (track, kind, index, _), old in zip(plan, old_colors)])

        if params.get("dry_run"):
            return report(dry_run=True)

        def flow():
            for track, _, _, (attr, value) in plan:
                setattr(track, attr, value)
            # Live replaces an RGB value with the closest color of its palette.
            yield _WAIT_FOR_TICK
            yield report()

        def restore():
            for (track, _, _, _), old in zip(plan, old_colors):
                track.color = old
            yield _WAIT_FOR_TICK
            if any(int(track.color) != old for (track, _, _, _), old in zip(plan, old_colors)):
                raise ValueError("Some track colors could not be restored")

        return self._ticking_operation(flow, restore)

    # ── Warp markers ─────────────────────────────────────────────────────

    def _warp_clip(self, params):
        track, clip = self._v2_clip(params)
        self._check_identity(clip, params.get("clip_id"))
        if not getattr(clip, "is_audio_clip", False):
            raise ValueError("Only audio clips have warp markers")
        return track, clip

    @staticmethod
    def _read_warp_markers(clip):
        return split_hidden_warp_marker(
            [(float(m.sample_time), float(m.beat_time)) for m in clip.warp_markers])

    def _clip_seconds(self, clip):
        frames = self._safe_attr(clip, "sample_length", float)
        rate = self._safe_attr(clip, "sample_rate", float)
        return frames / rate if frames and rate and frames > 0 and rate > 0 else None

    def _warp_record(self, params, track, clip):
        warping = bool(clip.warping)
        markers, tail = self._read_warp_markers(clip) if warping else ([], None)
        tempos = [warp_tempo(*pair) for pair in zip(markers, markers[1:])] + [tail]
        record = self._target_record(
            clip, track_index=params.get("track_index"), track_name=str(track.name),
            clip_index=params.get("clip_index"), clip_location=params.get("clip_location", "session"),
            file_path=self._safe_attr(clip, "file_path", str), length_s=self._clip_seconds(clip),
            warping=warping,
            markers=[{"sample_time": sample, "beat_time": beat, "bpm": bpm}
                     for (sample, beat), bpm in zip(markers, tempos)])
        for key in ("warp_mode", "looping", "loop_start", "loop_end", "start_marker", "end_marker"):
            record[key] = self._safe_attr(clip, key)
        return record

    def _get_warp_markers(self, params):
        track, clip = self._warp_clip(params)
        return dict(self._warp_record(params, track, clip), song_tempo=float(self._song.tempo))

    @staticmethod
    def _marker_pairs(label, raw):
        if not isinstance(raw, list) or not raw:
            raise ValueError("%s must be a list of {sample_time, beat_time}" % label)
        pairs = []
        for item in raw:
            if not isinstance(item, dict):
                raise ValueError("%s must be a list of {sample_time, beat_time}" % label)
            pairs.append((check_number("sample_time", item.get("sample_time")),
                          check_number("beat_time", item.get("beat_time"))))
        return sorted(pairs)

    def _wanted_warp_markers(self, clip, entry):
        """The full marker list an entry of set_warp_markers asks for."""
        if entry.get("markers") is not None:
            wanted = self._marker_pairs("markers", entry["markers"])
            if len(wanted) < 2:
                raise ValueError("markers needs at least two entries: the tempo is what lies between them")
        else:
            wanted, _ = self._read_warp_markers(clip)

            def take(beat):
                beat = check_number("beat_time", beat)
                marker = next((m for m in wanted if abs(m[1] - beat) <= SAME_WARP_MARKER[1]), None)
                if marker is None:
                    raise ValueError("No warp marker at beat %s" % beat)
                wanted.remove(marker)
                return marker

            for beat in entry.get("remove") or []:
                take(beat)
            for move in entry.get("move") or []:
                if not isinstance(move, dict):
                    raise ValueError("move must be a list of {beat_time, to_beat_time}")
                sample, _ = take(move.get("beat_time"))
                wanted.append((sample, check_number("to_beat_time", move.get("to_beat_time"))))
            if entry.get("add"):
                wanted.extend(self._marker_pairs("add", entry["add"]))
            wanted.sort()
        check_warp_markers(wanted, self._clip_seconds(clip))
        return wanted

    def _warp_ticks(self, targets):
        """Generator: bring each (clip, wanted markers) there, one round of edits per tick."""
        for _ in range(MAX_WARP_ROUNDS):
            busy = False
            for clip, wanted in targets:
                for action, marker in next_warp_edits(self._read_warp_markers(clip)[0], wanted):
                    busy = True
                    if action == "remove":
                        clip.remove_warp_marker(marker[1])
                    elif action == "move":
                        clip.move_warp_marker(marker[1], marker[2])
                    else:
                        import Live
                        clip.add_warp_marker(Live.Clip.WarpMarker(
                            sample_time=marker[0], beat_time=marker[1]))
            if not busy:
                return
            yield _WAIT_FOR_TICK
        raise ValueError("Live did not take over the warp markers")

    def _set_warp_markers(self, params):
        entries = params.get("clips")
        if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_WARP_CLIPS:
            raise ValueError("clips must be a list of 1 to %d clips" % MAX_WARP_CLIPS)
        range_keys = ("loop_start", "loop_end", "start_marker", "end_marker")
        jobs = []
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError("clips must be a list of objects")
            track, clip = self._warp_clip(entry)
            if any(same_live_object(clip, job["clip"]) for job in jobs):
                raise ValueError("The same clip is listed twice")
            edits = [key for key in ("add", "remove", "move") if entry.get(key)]
            if (entry.get("markers") is not None) == bool(edits):
                raise ValueError("Give every clip either markers or add/remove/move")
            warping = bool(clip.warping)
            if edits and not warping:
                raise ValueError("The clip is not warped, so it has no markers to edit; give markers")
            new_range = entry.get("range") or {}
            if not isinstance(new_range, dict) or set(new_range) - set(range_keys):
                raise ValueError("range takes %s" % ", ".join(range_keys))
            old_markers, old_tail = self._read_warp_markers(clip) if warping else (None, None)
            jobs.append({
                "entry": entry, "track": track, "clip": clip, "warping": warping,
                "wanted": self._wanted_warp_markers(clip, entry),
                "range": dict((key, check_number(key, value)) for key, value in new_range.items()),
                "old_markers": old_markers, "old_tail": old_tail,
                "old_range": dict((key, float(getattr(clip, key))) for key in range_keys)})

        def write_range(clip, values):
            for start_key, end_key in (range_keys[:2], range_keys[2:]):
                self._write_clip_range(clip, start_key, values.get(start_key), end_key, values.get(end_key))

        def switch_warping(on):
            """Generator: for the clips that came unwarped; Live takes a moment."""
            clips = [job["clip"] for job in jobs if not job["warping"]]
            for clip in clips:
                clip.warping = on
            for _ in range(MAX_WARP_ROUNDS):
                if all(bool(clip.warping) == on for clip in clips):
                    return
                yield _WAIT_FOR_TICK
            raise ValueError("Live did not switch warping %s" % ("on" if on else "off"))

        def flow():
            for wait in switch_warping(True):
                yield wait
            for wait in self._warp_ticks([(job["clip"], job["wanted"]) for job in jobs]):
                yield wait
            # The markers are what counts. If Live refuses part of the range,
            # say so instead of taking everything back.
            warnings = []
            for job in jobs:
                try:
                    write_range(job["clip"], job["range"])
                except Exception as error:
                    warnings.append("%s: %s" % (str(job["track"].name), error))
            yield _WAIT_FOR_TICK
            records = []
            for job in jobs:
                record = self._warp_record(job["entry"], job["track"], job["clip"])
                records.append(record)
                for key, value in sorted(job["range"].items()):
                    if record[key] is None or abs(record[key] - value) > 0.01:
                        warnings.append("%s: %s is %s, not %s" % (record["track_name"], key, record[key], value))
            yield {"clips": records, "warnings": warnings}

        def restore():
            for wait in self._warp_ticks([(job["clip"], job["old_markers"]) for job in jobs if job["warping"]]):
                yield wait
            for wait in switch_warping(False):
                yield wait
            for job in jobs:
                write_range(job["clip"], job["old_range"])
            for job in jobs:
                tail = self._read_warp_markers(job["clip"])[1] if job["old_tail"] else None
                if tail and abs(tail - job["old_tail"]) > 0.01:
                    raise ValueError("The tempo after the last warp marker is %.2f, not %.2f BPM"
                                     % (tail, job["old_tail"]))

        return self._ticking_operation(flow, restore)

    # ── Grooves ──────────────────────────────────────────────────────────

    def _get_groove_pool(self, params):
        grooves = []
        for i, groove in enumerate(self._song.groove_pool.grooves):
            base = self._safe_attr(groove, "base", int)
            record = {"groove_index": i, "name": str(groove.name),
                      "base": GROOVE_BASES[base] if base in range(len(GROOVE_BASES)) else None}
            for key in ("timing_amount", "velocity_amount", "random_amount", "quantization_amount"):
                record[key] = self._safe_attr(groove, key, float)
            grooves.append(record)
        return {"grooves": grooves, "groove_amount": self._safe_attr(self._song, "groove_amount", float)}

    def _set_clip_groove(self, params):
        grooves = list(self._song.groove_pool.grooves)
        wanted = params.get("groove")
        if not grooves:
            raise ValueError("The Groove Pool is empty. Live's API cannot fill it: extract a groove "
                             "from a clip or drag one in by hand first")
        if isinstance(wanted, int) and not isinstance(wanted, bool):
            groove = grooves[strict_index(wanted, "groove", len(grooves))]
        else:
            named = ([g for g in grooves if str(g.name) == wanted]
                     or [g for g in grooves if str(g.name).lower() == str(wanted).strip().lower()])
            if len(named) != 1:
                raise ValueError("%s groove named %s; use its groove_index. Pool: %s" % (
                    "More than one" if named else "No", _short_repr(wanted),
                    ", ".join("%d = %s" % (i, g.name) for i, g in enumerate(grooves[:40]))))
            groove = named[0]
        entries = params.get("clips")
        if not isinstance(entries, list) or not entries or not all(isinstance(e, dict) for e in entries):
            raise ValueError("clips must be a list of {track_index, clip_index, clip_location}")
        clips = [(entry,) + self._v2_clip(entry) for entry in entries]

        def report():
            return {"groove": str(groove.name),
                    "groove_amount": self._safe_attr(self._song, "groove_amount", float),
                    "clips": [self._target_record(
                        clip, track_index=entry["track_index"], track_name=str(track.name),
                        clip_index=entry["clip_index"], clip_location=entry.get("clip_location", "session"))
                        for entry, track, clip in clips]}
        return self._transaction([(clip, "groove", groove) for _, _, clip in clips], report)

    # ── Browser implementations ───────────────────────────────────────────────

    def _get_browser_item(self, uri, path):
        """Get a browser item by URI or path"""
        try:
            # Access the application's browser instance instead of creating a new one
            app = self.application()
            if not app:
                raise RuntimeError("Could not access Live application")
                
            result = {
                "uri": uri,
                "path": path,
                "found": False
            }
            
            # Try to find by URI first if provided
            if uri:
                item = self._find_browser_item_by_uri(app.browser, uri)
                if item:
                    result["found"] = True
                    result["item"] = {
                        "name": item.name,
                        "is_folder": item.is_folder,
                        "is_device": item.is_device,
                        "is_loadable": item.is_loadable,
                        "uri": item.uri
                    }
                    return result
            
            # If URI not provided or not found, try by path
            if path:
                # Parse the path and navigate to the specified item
                path_parts = path.split("/")
                
                # Determine the root based on the first part
                current_item = None
                if path_parts[0].lower() == "instruments":
                    current_item = app.browser.instruments
                elif path_parts[0].lower() == "sounds":
                    current_item = app.browser.sounds
                elif path_parts[0].lower() == "drums":
                    current_item = app.browser.drums
                elif path_parts[0].lower() == "audio_effects":
                    current_item = app.browser.audio_effects
                elif path_parts[0].lower() == "midi_effects":
                    current_item = app.browser.midi_effects
                else:
                    # Default to instruments if not specified
                    current_item = app.browser.instruments
                    # Don't skip the first part in this case
                    path_parts = ["instruments"] + path_parts
                
                # Navigate through the path
                for i in range(1, len(path_parts)):
                    part = path_parts[i]
                    if not part:  # Skip empty parts
                        continue
                    
                    found = False
                    for child in current_item.children:
                        if child.name.lower() == part.lower():
                            current_item = child
                            found = True
                            break
                    
                    if not found:
                        result["error"] = "Path part '{0}' not found".format(part)
                        return result
                
                # Found the item
                result["found"] = True
                result["item"] = {
                    "name": current_item.name,
                    "is_folder": current_item.is_folder,
                    "is_device": current_item.is_device,
                    "is_loadable": current_item.is_loadable,
                    "uri": current_item.uri
                }
            
            return result
        except Exception as e:
            self._log_command_error("Error getting browser item", e)
            raise   
    
    
    
    def _load_instrument_or_effect(self, track_index, uri):
        """Load an instrument or effect onto a track by its browser URI.

        The command dispatcher above calls this method, but it was never
        defined — and "load_instrument_or_effect" was missing from the list of
        main-thread commands as well, so the command fell through to the final
        "Unknown command" branch. Loading a device is exactly what
        _load_browser_item does, so delegate to it; the only difference is the
        parameter name the MCP server uses ("uri" vs "item_uri").
        """
        return self._load_browser_item(track_index, uri)

    def _load_browser_item(self, track_index, item_uri):
        strict_index(track_index, "track_index", len(self._song.tracks))
        track = self._song.tracks[track_index]
        app = self.application()
        item = self._find_browser_item_by_uri(app.browser, item_uri)
        if item is None or not getattr(item, "is_loadable", False):
            raise ValueError("Browser item is unavailable or not loadable")
        before = list(track.devices)
        if len(before) > 128:
            raise ValueError("Device chain exceeds completion-check bound")
        def fingerprint(devices):
            return [tuple(float(p.value) for p in list(d.parameters)[:256]) for d in devices]
        old_values = fingerprint(before)
        view = self._song.view
        selected = view.selected_track
        def cleanup(failed):
            if same_live_object(view.selected_track, track):
                view.selected_track = selected
        def step():
            if not any(same_live_object(track, current) for current in self._song.tracks):
                raise CommandFailure("stale_target", "Load target disappeared")
            after = list(track.devices)
            changed = len(after) != len(before) or any(not same_live_object(a, b) for a, b in zip(after, before))
            if not changed and fingerprint(after) == old_values:
                return _WAIT_FOR_TICK
            return {"loaded": True, "settled": True, "item_name": item.name,
                    "track_name": track.name, "uri": item_uri,
                    "new_devices": [d.name for d in after if not any(same_live_object(d, old) for old in before)]}
        try:
            view.selected_track = track
            app.browser.load_item(item)
        except Exception:
            cleanup(True)
            raise
        # No change is not proof of completion (including identical preset reload).
        return DeferredOperation(step, cleanup, max_ticks=50)


    
    # Substring markers that point a URI at a likely root. Unmatched URIs fall
    # back to the default search order.
    _URI_ROOT_HINTS = (
        ('plugins',       ('vst:', 'vst3:', 'au:', 'query:plugins', 'plugin#')),
        ('max_for_live',  ('max for live', 'maxforlive', 'm4l', 'query:max')),
        ('user_library',  ('user library', 'userlibrary', 'query:user library', 'query:user-library')),
        ('packs',         ('query:packs', '/packs/')),
        ('samples',       ('query:samples', 'sample:', '/samples/')),
        ('drums',         ('query:drums', '/drums/')),
        ('instruments',   ('query:instruments', '/instruments/')),
        ('sounds',        ('query:sounds', '/sounds/')),
        ('audio_effects', ('query:audio effects', 'audioeffects', '/audio_effects/')),
        ('midi_effects',  ('query:midi effects', 'midieffects', '/midi_effects/')),
    )

    def _order_roots_by_uri(self, roots, uri):
        """Reorder ``roots`` so the URI's likely root is walked first."""
        if not isinstance(uri, (bytes, str)) or not uri:
            return roots
        lowered = uri.lower()
        for attr, markers in self._URI_ROOT_HINTS:
            if any(m in lowered for m in markers):
                head = [(a, r) for (a, r) in roots if a == attr]
                tail = [(a, r) for (a, r) in roots if a != attr]
                return head + tail
        return roots

    def _find_browser_item_by_uri(self, browser_or_item, uri, max_depth=10, current_depth=0):
        """Find a browser item by its URI.

        Top-level lookups are memoised on ``self._uri_cache`` so repeated
        loads of the same URI don't re-walk the entire browser tree.
        """
        if current_depth == 0:
            cache = getattr(self, '_uri_cache', None)
            if cache is None:
                self._uri_cache = cache = {}
            if uri in cache:
                return cache[uri]
            result = self._walk_browser_for_uri(browser_or_item, uri, max_depth, 0)
            if result is not None:
                cache[uri] = result
            return result
        return self._walk_browser_for_uri(browser_or_item, uri, max_depth, current_depth)

    def _walk_browser_for_uri(self, browser_or_item, uri, max_depth, current_depth):
        """Recursive walk used by :py:meth:`_find_browser_item_by_uri`."""
        try:
            # Check if this is the item we're looking for
            if hasattr(browser_or_item, 'uri') and browser_or_item.uri == uri:
                return browser_or_item

            # Stop recursion if we've reached max depth
            if current_depth >= max_depth:
                return None

            # Check if this is a browser with root categories
            if hasattr(browser_or_item, 'instruments'):
                roots = [
                    ('instruments', browser_or_item.instruments),
                    ('sounds', browser_or_item.sounds),
                    ('drums', browser_or_item.drums),
                    ('audio_effects', browser_or_item.audio_effects),
                    ('midi_effects', browser_or_item.midi_effects),
                ]
                for extra_attr in ('plugins', 'max_for_live', 'user_library', 'packs', 'samples'):
                    if hasattr(browser_or_item, extra_attr):
                        try:
                            roots.append((extra_attr, getattr(browser_or_item, extra_attr)))
                        except (AttributeError, RuntimeError) as e:
                            self.log_message("Could not access browser.{0}: {1}".format(extra_attr, str(e)))

                for _attr, category in self._order_roots_by_uri(roots, uri):
                    item = self._find_browser_item_by_uri(category, uri, max_depth, current_depth + 1)
                    if item:
                        return item

                return None

            # Check if this item has children
            if hasattr(browser_or_item, 'children') and browser_or_item.children:
                for child in browser_or_item.children:
                    item = self._find_browser_item_by_uri(child, uri, max_depth, current_depth + 1)
                    if item:
                        return item

            return None
        except Exception as e:
            self.log_message("Error finding browser item by URI: {0}".format(str(e)))
            return None
    
    # Helper methods

    def _find_blend_parameter(self, device):
        """Find Dry/Wet, Mix, or Amount on a device for Magnitude mapping."""
        preferred = ("Dry/Wet", "Dry Wet", "Mix", "Amount")
        by_name = {}
        for param in device.parameters:
            try:
                by_name[param.name] = param
            except Exception:
                continue
        for name in preferred:
            if name in by_name:
                return by_name[name], name
        # Case-insensitive fallback
        lowered = dict((k.lower(), (v, k)) for k, v in by_name.items())
        for name in preferred:
            hit = lowered.get(name.lower())
            if hit:
                return hit[0], hit[1]
        return None, None

    def _inspect_rack(self, track_index, device_index=0):
        """Inspect a rack's nested devices and blend parameters."""
        if track_index < 0 or track_index >= len(self._song.tracks):
            raise IndexError("Track index out of range")
        track = self._song.tracks[track_index]
        if device_index < 0 or device_index >= len(track.devices):
            raise IndexError("Device index out of range")
        rack = track.devices[device_index]
        if not getattr(rack, "can_have_chains", False):
            raise ValueError("Device '{0}' is not a rack".format(rack.name))

        devices_info = []
        for chain_index, chain in enumerate(rack.chains):
            for nested in chain.devices:
                blend, blend_name = self._find_blend_parameter(nested)
                param_names = []
                try:
                    param_names = [p.name for p in nested.parameters]
                except Exception:
                    pass
                devices_info.append({
                    "chain_index": chain_index,
                    "name": nested.name,
                    "class_name": nested.class_name,
                    "blend_param": blend_name,
                    "parameters": param_names,
                })

        return {
            "track_index": track_index,
            "device_index": device_index,
            "rack_name": rack.name,
            "has_macro_map": hasattr(rack, "macro_map"),
            "has_rename_macro": hasattr(rack, "rename_macro"),
            "macros_mapped": list(getattr(rack, "macros_mapped", [])),
            "devices": devices_info,
        }

    def _map_rack_magnitude(self, track_index, device_index=0, macro_name="Magnitude"):
        """Rename Macro 1 and map nested Dry/Wet (or Mix/Amount) params to it."""
        if track_index < 0 or track_index >= len(self._song.tracks):
            raise IndexError("Track index out of range")
        track = self._song.tracks[track_index]
        if device_index < 0 or device_index >= len(track.devices):
            raise IndexError("Device index out of range")
        rack = track.devices[device_index]
        if not getattr(rack, "can_have_chains", False):
            raise ValueError("Device '{0}' is not a rack".format(rack.name))
        if not hasattr(rack, "macro_map"):
            raise RuntimeError(
                "RackDevice.macro_map is unavailable in this Live version")

        # Ensure at least one macro is visible
        try:
            visible = int(getattr(rack, "visible_macro_count", 1) or 1)
            while visible < 1 and hasattr(rack, "add_macro"):
                rack.add_macro()
                visible = int(rack.visible_macro_count)
        except Exception as e:
            self.log_message("Could not adjust visible macros: {0}".format(e))

        if hasattr(rack, "rename_macro"):
            rack.rename_macro(0, macro_name)
        else:
            # Fallback: Macro 1 is usually parameters[1] (0 = Device On)
            try:
                if len(rack.parameters) > 1:
                    rack.parameters[1].name = macro_name
            except Exception:
                pass

        mapped = []
        skipped = []
        for chain_index, chain in enumerate(rack.chains):
            for nested in chain.devices:
                blend, blend_name = self._find_blend_parameter(nested)
                if not blend:
                    skipped.append({
                        "device": nested.name,
                        "reason": "no Dry/Wet, Mix, or Amount parameter",
                    })
                    continue
                try:
                    rack.macro_map(0, blend)
                    mapped.append({
                        "device": nested.name,
                        "parameter": blend_name,
                        "chain_index": chain_index,
                    })
                except Exception as e:
                    skipped.append({
                        "device": nested.name,
                        "parameter": blend_name,
                        "reason": str(e),
                    })

        return {
            "rack_name": rack.name,
            "macro_name": macro_name,
            "macro_index": 0,
            "mapped": mapped,
            "skipped": skipped,
            "macros_mapped": list(getattr(rack, "macros_mapped", [])),
        }
    
    def _get_device_type(self, device):
        """Get the type of a device"""
        try:
            # Simple heuristic - in a real implementation you'd look at the device class
            if device.can_have_drum_pads:
                return "drum_machine"
            elif device.can_have_chains:
                return "rack"
            elif "instrument" in device.class_display_name.lower():
                return "instrument"
            elif "audio_effect" in device.class_name.lower():
                return "audio_effect"
            elif "midi_effect" in device.class_name.lower():
                return "midi_effect"
            else:
                return "unknown"
        except:
            return "unknown"

    # ── Passive human-UI listeners ──────────────────────────────────────────────

    def _enqueue_passive(self, event_type, detail=None, track_index=None, clip_index=None):
        """Append a coarse human-UI event (capped FIFO)."""
        evt = {
            "type": event_type,
            "ts": time.time(),
            "track_index": track_index,
            "clip_index": clip_index,
            "detail": detail if detail is not None else {},
        }
        with self._passive_lock:
            self._passive_events.append(evt)
            if len(self._passive_events) > self._passive_max:
                self._passive_events = self._passive_events[-self._passive_max:]

    def _drain_passive_events(self):
        """Return and clear the passive event queue (called by MCP poller)."""
        with self._passive_lock:
            events = list(self._passive_events)
            self._passive_events = []
        return {"events": events, "count": len(events)}

    def _safe_add_listener(self, obj, add_name, callback):
        try:
            if obj is not None and hasattr(obj, add_name):
                getattr(obj, add_name)(callback)
                return True
        except Exception as e:
            self.log_message("add listener %s failed: %s" % (add_name, str(e)))
        return False

    def _safe_remove_listener(self, obj, remove_name, callback):
        try:
            if obj is not None and hasattr(obj, remove_name):
                getattr(obj, remove_name)(callback)
        except Exception:
            pass

    def _setup_passive_listeners(self):
        """Register high-signal LOM listeners for Mode C / assisted human edits."""
        song = self._song

        def on_tempo():
            try:
                self._enqueue_passive("tempo_changed", {"tempo": float(song.tempo)})
            except Exception:
                self._enqueue_passive("tempo_changed")

        def on_sig_num():
            try:
                self._enqueue_passive(
                    "time_signature_changed",
                    {
                        "signature_numerator": int(song.signature_numerator),
                        "signature_denominator": int(song.signature_denominator),
                    },
                )
            except Exception:
                self._enqueue_passive("time_signature_changed")

        def on_sig_den():
            on_sig_num()

        def on_is_playing():
            try:
                self._enqueue_passive(
                    "playback_changed",
                    {"is_playing": bool(song.is_playing)},
                )
            except Exception:
                self._enqueue_passive("playback_changed")

        def on_tracks():
            count = len(song.tracks)
            previous = getattr(self, "_passive_track_count", None)
            self._passive_track_count = count
            detail = {"track_count": count}
            if previous is not None:
                detail["previous_count"] = previous
                detail["removed"] = count < previous
                detail["added"] = count > previous
            self._enqueue_passive("tracks_changed", detail)
            try:
                self._rebind_track_listeners()
            except Exception as e:
                self.log_message("rebind track listeners failed: " + str(e))

        self._safe_add_listener(song, "add_tempo_listener", on_tempo)
        self._safe_add_listener(song, "add_signature_numerator_listener", on_sig_num)
        self._safe_add_listener(song, "add_signature_denominator_listener", on_sig_den)
        self._safe_add_listener(song, "add_is_playing_listener", on_is_playing)
        self._safe_add_listener(song, "add_tracks_listener", on_tracks)

        self._song_passive_callbacks = [
            ("tempo_listener", on_tempo),
            ("signature_numerator_listener", on_sig_num),
            ("signature_denominator_listener", on_sig_den),
            ("is_playing_listener", on_is_playing),
            ("tracks_listener", on_tracks),
        ]

        self._rebind_track_listeners()
        self.log_message("Passive LOM listeners registered")

    def _teardown_passive_listeners(self):
        song = getattr(self, "_song", None)
        for suffix, cb in getattr(self, "_song_passive_callbacks", []):
            self._safe_remove_listener(song, "remove_" + suffix, cb)
        self._clear_track_listeners()

    def _clear_track_listeners(self):
        for track, bindings in getattr(self, "_passive_track_bindings", []):
            for add_name, callback in bindings:
                remove_name = "remove_" + add_name[len("add_"):]
                target = getattr(callback, "_passive_target", None)
                if target is not None:
                    self._safe_remove_listener(target, remove_name, callback)
                else:
                    self._safe_remove_listener(track, remove_name, callback)
        self._passive_track_bindings = []

    def _rebind_track_listeners(self):
        self._clear_track_listeners()
        song = self._song
        for track_index, track in enumerate(song.tracks):
            bindings = []

            def make_track_cb(kind, t_index):
                def _cb():
                    detail = {}
                    try:
                        t = song.tracks[t_index]
                        if kind == "name_changed":
                            detail["name"] = t.name
                        elif kind == "mute_changed":
                            detail["mute"] = bool(t.mute)
                        elif kind == "solo_changed":
                            detail["solo"] = bool(t.solo)
                        elif kind == "arm_changed":
                            detail["arm"] = self._safe_arm(t)
                        elif kind == "devices_changed":
                            detail["device_count"] = len(t.devices)
                        elif kind == "volume_changed":
                            detail["volume"] = float(t.mixer_device.volume.value)
                        elif kind == "panning_changed":
                            detail["panning"] = float(t.mixer_device.panning.value)
                    except Exception:
                        pass
                    self._enqueue_passive(kind, detail, track_index=t_index)
                return _cb

            pairs = [
                ("add_name_listener", "name_changed"),
                ("add_mute_listener", "mute_changed"),
                ("add_solo_listener", "solo_changed"),
                ("add_arm_listener", "arm_changed"),
                ("add_devices_listener", "devices_changed"),
            ]
            for add_name, kind in pairs:
                cb = make_track_cb(kind, track_index)
                if self._safe_add_listener(track, add_name, cb):
                    bindings.append((add_name, cb))

            try:
                mixer = track.mixer_device
                vol_cb = make_track_cb("volume_changed", track_index)
                vol_cb._passive_target = mixer.volume
                if self._safe_add_listener(mixer.volume, "add_value_listener", vol_cb):
                    bindings.append(("add_value_listener", vol_cb))
                pan_cb = make_track_cb("panning_changed", track_index)
                pan_cb._passive_target = mixer.panning
                if self._safe_add_listener(mixer.panning, "add_value_listener", pan_cb):
                    bindings.append(("add_value_listener", pan_cb))
            except Exception as e:
                self.log_message("mixer listeners failed on track %d: %s" % (track_index, str(e)))

            try:
                for clip_index, slot in enumerate(track.clip_slots):
                    def make_slot_cb(t_index, c_index):
                        def _cb():
                            has = False
                            try:
                                has = bool(song.tracks[t_index].clip_slots[c_index].has_clip)
                            except Exception:
                                pass
                            self._enqueue_passive(
                                "clip_slot_changed",
                                {"has_clip": has},
                                track_index=t_index,
                                clip_index=c_index,
                            )
                            try:
                                self._bind_clip_listeners(t_index, c_index)
                            except Exception:
                                pass
                        return _cb

                    slot_cb = make_slot_cb(track_index, clip_index)
                    slot_cb._passive_target = slot
                    if self._safe_add_listener(slot, "add_has_clip_listener", slot_cb):
                        bindings.append(("add_has_clip_listener", slot_cb))
                    if slot.has_clip:
                        self._bind_clip_listeners(track_index, clip_index, bindings)
            except Exception as e:
                self.log_message("clip slot listeners failed on track %d: %s" % (track_index, str(e)))

            self._passive_track_bindings.append((track, bindings))

    def _bind_clip_listeners(self, track_index, clip_index, bindings=None):
        try:
            track = self._song.tracks[track_index]
            slot = track.clip_slots[clip_index]
            if not slot.has_clip:
                return
            clip = slot.clip

            def on_name():
                name = ""
                try:
                    name = clip.name
                except Exception:
                    pass
                self._enqueue_passive(
                    "clip_name_changed",
                    {"name": name},
                    track_index=track_index,
                    clip_index=clip_index,
                )

            def on_notes():
                self._enqueue_passive(
                    "clip_notes_changed",
                    {},
                    track_index=track_index,
                    clip_index=clip_index,
                )

            def on_playing():
                playing = False
                try:
                    playing = bool(clip.is_playing)
                except Exception:
                    pass
                self._enqueue_passive(
                    "clip_playing_changed",
                    {"is_playing": playing},
                    track_index=track_index,
                    clip_index=clip_index,
                )

            for add_name, cb in [
                ("add_name_listener", on_name),
                ("add_notes_listener", on_notes),
                ("add_playing_status_listener", on_playing),
            ]:
                cb._passive_target = clip
                if self._safe_add_listener(clip, add_name, cb):
                    if bindings is not None:
                        bindings.append((add_name, cb))
        except Exception as e:
            self.log_message(
                "bind clip listeners %d/%d failed: %s"
                % (track_index, clip_index, str(e))
            )

    # ── Dataset / state snapshot helpers ──────────────────────────────────────

    def _safe_attr(self, obj, attr, cast=None, default=None):
        try:
            val = getattr(obj, attr)
            if callable(val):
                return default
            if cast is not None:
                return cast(val)
            return val
        except Exception:
            return default

    def _midi_clip_type(self, clip):
        """Live 13's Clip.midi_clip_type (0 = piano roll, 1 = Step Sequencer).

        None only when the clip is not a MIDI clip or the property does not
        exist (AttributeError: Live <= 12), so older Live behaves as before.

        Fails closed otherwise: if the property exists but cannot be read, or
        holds something that is not an integer, this raises rather than
        returning None. None means "normal MIDI clip" to the write guard, and
        Live silently accepts invisible notes in Step Sequencer clips, so an
        unreadable type must never be mistaken for a safe one.
        """
        if not getattr(clip, "is_midi_clip", False):
            return None
        try:
            value = clip.midi_clip_type
        except AttributeError:
            return None
        except Exception as e:
            raise Exception("Could not read midi_clip_type: %s" % e)
        if isinstance(value, bool):
            raise Exception("Unexpected midi_clip_type value: %s" % _short_repr(value))
        try:
            as_int = int(value)
        except Exception:
            raise Exception("Unexpected midi_clip_type value: %s" % _short_repr(value))
        # Only a float can be non-integral; an int-like enum (as Boost.Python
        # exposes Live enums) must pass even if it does not compare equal.
        if isinstance(value, float) and as_int != value:
            raise Exception("Unexpected midi_clip_type value: %s" % _short_repr(value))
        return as_int

    def _checked_midi_clip_type_for_write(self, clip):
        """Return the clip type, refusing anything but a plain MIDI clip."""
        try:
            midi_clip_type = self._midi_clip_type(clip)
        except Exception as e:
            raise Exception(
                "Refusing to modify notes: cannot determine whether this is a "
                "Step Sequencer clip (%s). Notes written to a Step Sequencer "
                "clip are stored invisibly." % e)
        if midi_clip_type:
            raise Exception(step_sequencer_error(midi_clip_type))
        return midi_clip_type

    def _is_non_standard_midi_clip(self, clip):
        """True for any MIDI clip that is not a plain piano-roll clip.

        Checked as != 0 rather than == 1: other values may exist and none of
        them is known to show API-written notes. Raises when the type cannot
        be determined (see _midi_clip_type).
        """
        return bool(self._midi_clip_type(clip))

    def _clip_type_info(self, clip):
        """Fields that tell a reader whether the returned notes are trustworthy.

        Readers must not fail a whole track or snapshot over one clip, so an
        unreadable type is reported instead of raised, and it counts as
        "may not match the UI".
        """
        try:
            midi_clip_type = self._midi_clip_type(clip)
        except Exception as e:
            return {
                "midi_clip_type": None,
                "midi_clip_type_error": str(e),
                "notes_may_not_match_ui": True,
            }
        return {
            "midi_clip_type": midi_clip_type,
            "notes_may_not_match_ui": bool(midi_clip_type),
        }


    def _notes_from_clip(self, clip):
        """Extract MIDI notes from a clip (incl. MPE/expression when available)."""
        notes = []
        if not clip or not getattr(clip, "is_midi_clip", False):
            return notes

        if hasattr(clip, "get_notes_extended"):
            try:
                raw = clip.get_notes_extended(0, 128, 0.0, float(clip.length) + 1.0)
                for n in raw:
                    entry = {
                        "pitch": int(getattr(n, "pitch", 0)),
                        "start_time": float(getattr(n, "start_time", 0.0)),
                        "duration": float(getattr(n, "duration", 0.0)),
                        "velocity": float(getattr(n, "velocity", 0)),
                        "mute": bool(getattr(n, "mute", False)),
                    }
                    for opt, caster in [
                        ("probability", float),
                        ("velocity_deviation", float),
                        ("release_velocity", float),
                        ("note_id", int),
                    ]:
                        if hasattr(n, opt):
                            try:
                                entry[opt] = caster(getattr(n, opt))
                            except Exception:
                                pass
                    for opt in ("pitch_bend_range", "pressure", "timbre", "slide"):
                        if hasattr(n, opt):
                            try:
                                entry[opt] = float(getattr(n, opt))
                            except Exception:
                                pass
                    notes.append(entry)
                return notes
            except Exception as e:
                self.log_message("get_notes_extended failed, falling back: " + str(e))

        if hasattr(clip, "get_notes"):
            try:
                raw = clip.get_notes(0.0, 0, float(clip.length) + 1.0, 128)
                for n in raw:
                    notes.append({
                        "pitch": int(n[0]),
                        "start_time": float(n[1]),
                        "duration": float(n[2]),
                        "velocity": float(n[3]),
                        "mute": bool(n[4]) if len(n) > 4 else False,
                    })
            except Exception as e:
                self.log_message("get_notes failed: " + str(e))
        return notes

    def _warp_markers_from_clip(self, clip):
        markers = []
        try:
            raw = getattr(clip, "warp_markers", None)
            if not raw:
                return markers
            for m in raw:
                markers.append({
                    "beat_time": float(getattr(m, "beat_time", getattr(m, "time", 0.0))),
                    "sample_time": float(
                        getattr(m, "sample_time", getattr(m, "time", 0.0))
                    ),
                })
        except Exception as e:
            self.log_message("warp_markers read failed: " + str(e))
        return markers

    def _automated_params_for_device(self, device):
        automated = []
        try:
            for param in device.parameters:
                is_auto = False
                try:
                    if hasattr(param, "automation_state"):
                        is_auto = int(param.automation_state) != 0
                    elif hasattr(param, "is_automated"):
                        is_auto = bool(param.is_automated)
                except Exception:
                    continue
                if is_auto:
                    automated.append(param.name)
        except Exception:
            pass
        return automated

    # Racks nest, and a pathological project could nest deeply. Cap the walk so
    # a snapshot can never blow the stack or the payload size.
    _MAX_CHAIN_DEPTH = 4

    def _serialize_device(self, device, device_index, include_params=True, depth=0):
        info = {
            "index": device_index,
            "name": device.name,
            "class_name": device.class_name,
            "type": self._get_device_type(device),
        }
        automated = self._automated_params_for_device(device)
        if automated:
            info["automated_parameters"] = automated
            info["automation_enabled"] = True
        else:
            info["automation_enabled"] = False

        if include_params:
            params = []
            try:
                for p_index, param in enumerate(device.parameters):
                    try:
                        entry = {
                            "index": p_index,
                            "name": param.name,
                            "value": float(param.value),
                            "min": float(param.min),
                            "max": float(param.max),
                            "is_enabled": bool(getattr(param, "is_enabled", True)),
                            "is_quantized": bool(getattr(param, "is_quantized", False)),
                        }
                        if hasattr(param, "value_string"):
                            entry["value_string"] = str(param.value_string)
                        if hasattr(param, "automation_state"):
                            try:
                                entry["automation_state"] = int(param.automation_state)
                            except Exception:
                                pass
                        params.append(entry)
                    except Exception:
                        continue
            except Exception as e:
                self.log_message("Error reading device parameters: " + str(e))
            info["parameters"] = params

        # Devices inside a rack carry the actual sound design — a drum rack's
        # nested Operator, an instrument rack's filter. Without this walk a rack
        # contributes only its 8 macros and the timbral state is invisible.
        if getattr(device, "can_have_chains", False):
            if depth >= self._MAX_CHAIN_DEPTH:
                info["chains_truncated"] = True
            else:
                info["chains"] = self._serialize_chains(
                    device, include_params=include_params, depth=depth
                )
        return info

    def _serialize_chains(self, rack, include_params=True, depth=0):
        chains = []
        try:
            chain_lists = [("chains", getattr(rack, "chains", []))]
            returns = getattr(rack, "return_chains", None)
            if returns:
                chain_lists.append(("return_chains", returns))

            for kind, chain_list in chain_lists:
                for chain_index, chain in enumerate(chain_list):
                    entry = {
                        "index": chain_index,
                        "kind": kind,
                        "chain_name": self._safe_attr(chain, "name", str, ""),
                        "mute": bool(self._safe_attr(chain, "mute", bool, False)),
                        "solo": bool(self._safe_attr(chain, "solo", bool, False)),
                    }
                    try:
                        mixer = chain.mixer_device
                        entry["volume"] = float(mixer.volume.value)
                        entry["panning"] = float(mixer.panning.value)
                    except Exception:
                        pass

                    # Drum racks expose the pad's note, which is what ties a
                    # nested device back to the kick/snare/hat it voices.
                    note = self._safe_attr(chain, "out_note", int, None)
                    if note is not None:
                        entry["out_note"] = note

                    nested = []
                    try:
                        for d_i, dev in enumerate(chain.devices):
                            nested.append(
                                self._serialize_device(
                                    dev,
                                    d_i,
                                    include_params=include_params,
                                    depth=depth + 1,
                                )
                            )
                    except Exception as e:
                        self.log_message("Error reading chain devices: " + str(e))
                    entry["devices"] = nested
                    chains.append(entry)
        except Exception as e:
            self.log_message("Error serializing rack chains: " + str(e))
        return chains

    def _serialize_clip_common(self, clip):
        info = {
            "looping": bool(self._safe_attr(clip, "looping", bool, False)),
            "loop_start": self._safe_attr(clip, "loop_start", float, None),
            "loop_end": self._safe_attr(clip, "loop_end", float, None),
            "warping": bool(self._safe_attr(clip, "warping", bool, False)),
            "warp_mode": self._safe_attr(clip, "warp_mode", int, None),
            "gain": self._safe_attr(clip, "gain", float, None),
            "pitch_coarse": self._safe_attr(clip, "pitch_coarse", int, None),
            "pitch_fine": self._safe_attr(clip, "pitch_fine", int, None),
            "launch_mode": self._safe_attr(clip, "launch_mode", int, None),
        }
        for attr in ("file_path", "file_path_relative"):
            path = self._safe_attr(clip, attr, str, None)
            if path:
                info["file_path"] = path
                break
        markers = self._warp_markers_from_clip(clip)
        if markers:
            info["warp_markers"] = markers
            info["warp_marker_count"] = len(markers)
        return dict((k, v) for k, v in info.items() if v is not None)

    def _serialize_session_clip(self, clip, include_notes=True):
        info = {
            "name": clip.name,
            "length": float(clip.length),
            "is_playing": bool(clip.is_playing),
            "is_recording": bool(getattr(clip, "is_recording", False)),
            "is_midi_clip": bool(getattr(clip, "is_midi_clip", False)),
            "is_audio_clip": bool(getattr(clip, "is_audio_clip", False)),
            "color": int(getattr(clip, "color", 0)),
        }
        info.update(self._serialize_clip_common(clip))
        if info["is_midi_clip"]:
            info.update(self._clip_type_info(clip))
        if include_notes and info["is_midi_clip"]:
            info["notes"] = self._notes_from_clip(clip)
            info["note_count"] = len(info["notes"])
        return info


    def _serialize_arrangement_clip(self, clip, include_notes=True):
        info = {
            "name": clip.name,
            "start_time": float(clip.start_time),
            "end_time": float(clip.end_time),
            "length": float(clip.length),
            "color": int(getattr(clip, "color", 0)),
            "is_midi_clip": bool(getattr(clip, "is_midi_clip", False)),
            "is_audio_clip": bool(getattr(clip, "is_audio_clip", False)),
            "is_playing": bool(getattr(clip, "is_playing", False)),
        }
        info.update(self._serialize_clip_common(clip))
        if info["is_midi_clip"]:
            info.update(self._clip_type_info(clip))
        if include_notes and info["is_midi_clip"]:
            info["notes"] = self._notes_from_clip(clip)
            info["note_count"] = len(info["notes"])
        return info


    def _serialize_sends(self, track):
        sends = []
        try:
            for i, send in enumerate(track.mixer_device.sends):
                sends.append({
                    "index": i,
                    "value": float(send.value),
                    "name": str(getattr(send, "name", "Send %d" % i)),
                })
        except Exception:
            pass
        return sends

    def _serialize_scenes(self):
        scenes = []
        try:
            for i, scene in enumerate(self._song.scenes):
                scenes.append({
                    "index": i,
                    "name": str(scene.name),
                    "tempo": self._safe_attr(scene, "tempo", float, None),
                    "is_triggered": bool(self._safe_attr(scene, "is_triggered", bool, False)),
                })
        except Exception as e:
            self.log_message("scenes serialize failed: " + str(e))
        return scenes

    def _serialize_cue_points(self):
        cues = []
        try:
            for cue in self._song.cue_points:
                cues.append({
                    "name": str(getattr(cue, "name", "")),
                    "time": float(getattr(cue, "time", 0.0)),
                })
        except Exception as e:
            self.log_message("cue_points serialize failed: " + str(e))
        return cues

    def _serialize_return_tracks(self, include_params=True):
        returns = []
        try:
            for i, track in enumerate(self._song.return_tracks):
                devices = []
                for d_i, device in enumerate(track.devices):
                    devices.append(
                        self._serialize_device(device, d_i, include_params=include_params)
                    )
                returns.append({
                    "index": i,
                    "name": track.name,
                    "mute": bool(track.mute),
                    "solo": bool(track.solo),
                    "volume": float(track.mixer_device.volume.value),
                    "panning": float(track.mixer_device.panning.value),
                    "devices": devices,
                })
                returns[-1].update(self._output_meters(track))
        except Exception as e:
            self.log_message("return_tracks serialize failed: " + str(e))
        return returns

    def _serialize_master_track(self, include_params=True):
        """Master chain — the bus compressor/limiter that shapes the final sound."""
        try:
            track = self._song.master_track
            devices = []
            for d_i, device in enumerate(track.devices):
                devices.append(
                    self._serialize_device(device, d_i, include_params=include_params)
                )
            result = {
                "volume": float(track.mixer_device.volume.value),
                "panning": float(track.mixer_device.panning.value),
                "devices": devices,
            }
            result.update(self._output_meters(track))
            return result
        except Exception as e:
            self.log_message("master_track serialize failed: " + str(e))
            return None

    def _get_clip_notes(self, track_index, clip_index):
        try:
            if track_index < 0 or track_index >= len(self._song.tracks):
                raise IndexError("Track index out of range")
            track = self._song.tracks[track_index]
            if clip_index < 0 or clip_index >= len(track.clip_slots):
                raise IndexError("Clip index out of range")
            slot = track.clip_slots[clip_index]
            if not slot.has_clip:
                raise Exception("No clip in slot")
            clip = slot.clip
            if not getattr(clip, "is_midi_clip", False):
                raise Exception("Clip is not a MIDI clip")
            notes = self._notes_from_clip(clip)
            result = {
                "track_index": track_index,
                "clip_index": clip_index,
                "clip_name": clip.name,
                "length": float(clip.length),
                "note_count": len(notes),
                "notes": notes,
            }
            result.update(self._clip_type_info(clip))
            return result
        except Exception as e:
            self.log_message("Error getting clip notes: " + str(e))
            raise


    def _get_device_parameters(self, track_index, device_index):
        try:
            if track_index < 0 or track_index >= len(self._song.tracks):
                raise IndexError("Track index out of range")
            track = self._song.tracks[track_index]
            if device_index < 0 or device_index >= len(track.devices):
                raise IndexError("Device index out of range")
            device = track.devices[device_index]
            return {
                "track_index": track_index,
                "device": self._serialize_device(device, device_index, include_params=True),
            }
        except Exception as e:
            self.log_message("Error getting device parameters: " + str(e))
            raise

    def _get_session_snapshot(self, include_notes=True, include_params=True):
        """Full v2 project state dump for trajectory dataset recording."""
        try:
            session = self._get_session_info()
            tracks = []
            for track_index, track in enumerate(self._song.tracks):
                clip_slots = []
                for slot_index, slot in enumerate(track.clip_slots):
                    clip_info = None
                    if slot.has_clip:
                        clip_info = self._serialize_session_clip(
                            slot.clip, include_notes=include_notes
                        )
                    clip_slots.append({
                        "index": slot_index,
                        "has_clip": bool(slot.has_clip),
                        "clip": clip_info,
                    })

                devices = []
                for device_index, device in enumerate(track.devices):
                    devices.append(
                        self._serialize_device(
                            device, device_index, include_params=include_params
                        )
                    )

                arrangement_clips = []
                try:
                    for clip in track.arrangement_clips:
                        arrangement_clips.append(
                            self._serialize_arrangement_clip(
                                clip, include_notes=include_notes
                            )
                        )
                except Exception as e:
                    self.log_message(
                        "arrangement_clips unavailable on track %d: %s"
                        % (track_index, str(e))
                    )

                tracks.append({
                    "index": track_index,
                    "name": track.name,
                    "is_audio_track": bool(track.has_audio_input),
                    "is_midi_track": bool(track.has_midi_input),
                    "mute": bool(track.mute),
                    "solo": bool(track.solo),
                    "arm": self._safe_arm(track),
                    "volume": float(track.mixer_device.volume.value),
                    "panning": float(track.mixer_device.panning.value),
                    "sends": self._serialize_sends(track),
                    "clip_slots": clip_slots,
                    "devices": devices,
                    "arrangement_clips": arrangement_clips,
                })
                tracks[-1].update(self._output_meters(track))

            return {
                "schema": "ableton_mcp_snapshot_v2",
                "session": session,
                "tracks": tracks,
                "scenes": self._serialize_scenes(),
                "return_tracks": self._serialize_return_tracks(
                    include_params=include_params
                ),
                "master_track": self._serialize_master_track(
                    include_params=include_params
                ),
                "cue_points": self._serialize_cue_points(),
                "include_notes": bool(include_notes),
                "include_params": bool(include_params),
            }
        except Exception as e:
            self.log_message("Error getting session snapshot: " + str(e))
            raise

    def _set_device_parameter(self, track_index, device_index, parameter_index, value):
        try:
            if track_index < 0 or track_index >= len(self._song.tracks):
                raise IndexError("Track index out of range")
            track = self._song.tracks[track_index]
            if device_index < 0 or device_index >= len(track.devices):
                raise IndexError("Device index out of range")
            device = track.devices[device_index]
            if parameter_index < 0 or parameter_index >= len(device.parameters):
                raise IndexError("Parameter index out of range")
            param = device.parameters[parameter_index]
            value = float(value)
            if not float(param.min) <= value <= float(param.max):
                raise ValueError("Value is outside the range of parameter '{0}'".format(param.name))
            old = float(param.value)
            param.value = value
            return {
                "track_index": track_index,
                "device_index": device_index,
                "parameter_index": parameter_index,
                "name": param.name,
                "old_value": old,
                "value": float(param.value),
                "min": float(param.min),
                "max": float(param.max),
            }
        except Exception as e:
            self.log_message("Error setting device parameter: " + str(e))
            raise

    def get_browser_tree(self, category_type="all"):
        """
        Get a simplified tree of browser categories.
        
        Args:
            category_type: Type of categories to get ('all', 'instruments', 'sounds', etc.)
            
        Returns:
            Dictionary with the browser tree structure
        """
        try:
            # Access the application's browser instance instead of creating a new one
            app = self.application()
            if not app:
                raise RuntimeError("Could not access Live application")
                
            # Check if browser is available
            if not hasattr(app, 'browser') or app.browser is None:
                raise RuntimeError("Browser is not available in the Live application")
            
            # Log available browser attributes to help diagnose issues
            browser_attrs = [attr for attr in dir(app.browser) if not attr.startswith('_')]
            self.log_message("Available browser attributes: {0}".format(browser_attrs))
            
            result = {
                "type": category_type,
                "categories": [],
                "available_categories": browser_attrs
            }
            
            # The full browser is far too large to serialise, so descend one
            # level and mark anything deeper with has_more. The MCP server
            # renders that as "[...]" and get_browser_items_at_path walks on
            # from there.
            max_depth = 1
            max_children = 64
            folder_count = [0]

            def process_item(item, depth=0):
                if not item:
                    return None

                children = getattr(item, 'children', None) or []
                is_folder = bool(children)
                if is_folder:
                    folder_count[0] += 1

                node = {
                    "name": item.name if hasattr(item, 'name') else "Unknown",
                    "is_folder": is_folder,
                    "is_device": hasattr(item, 'is_device') and item.is_device,
                    "is_loadable": hasattr(item, 'is_loadable') and item.is_loadable,
                    "uri": item.uri if hasattr(item, 'uri') else None,
                    "children": []
                }

                if is_folder and depth >= max_depth:
                    node["has_more"] = True
                    return node

                for child in children[:max_children]:
                    try:
                        processed = process_item(child, depth + 1)
                    except Exception as e:
                        self.log_message("Error processing browser child: {0}".format(str(e)))
                        continue
                    if processed:
                        node["children"].append(processed)
                if len(children) > max_children:
                    node["has_more"] = True

                return node

            # Process based on category type and available attributes
            if (category_type == "all" or category_type == "instruments") and hasattr(app.browser, 'instruments'):
                try:
                    instruments = process_item(app.browser.instruments)
                    if instruments:
                        instruments["name"] = "Instruments"  # Ensure consistent naming
                        result["categories"].append(instruments)
                except Exception as e:
                    self.log_message("Error processing instruments: {0}".format(str(e)))
            
            if (category_type == "all" or category_type == "sounds") and hasattr(app.browser, 'sounds'):
                try:
                    sounds = process_item(app.browser.sounds)
                    if sounds:
                        sounds["name"] = "Sounds"  # Ensure consistent naming
                        result["categories"].append(sounds)
                except Exception as e:
                    self.log_message("Error processing sounds: {0}".format(str(e)))
            
            if (category_type == "all" or category_type == "drums") and hasattr(app.browser, 'drums'):
                try:
                    drums = process_item(app.browser.drums)
                    if drums:
                        drums["name"] = "Drums"  # Ensure consistent naming
                        result["categories"].append(drums)
                except Exception as e:
                    self.log_message("Error processing drums: {0}".format(str(e)))
            
            if (category_type == "all" or category_type == "audio_effects") and hasattr(app.browser, 'audio_effects'):
                try:
                    audio_effects = process_item(app.browser.audio_effects)
                    if audio_effects:
                        audio_effects["name"] = "Audio Effects"  # Ensure consistent naming
                        result["categories"].append(audio_effects)
                except Exception as e:
                    self.log_message("Error processing audio_effects: {0}".format(str(e)))
            
            if (category_type == "all" or category_type == "midi_effects") and hasattr(app.browser, 'midi_effects'):
                try:
                    midi_effects = process_item(app.browser.midi_effects)
                    if midi_effects:
                        midi_effects["name"] = "MIDI Effects"
                        result["categories"].append(midi_effects)
                except Exception as e:
                    self.log_message("Error processing midi_effects: {0}".format(str(e)))
            
            # Try to process other potentially available categories
            for attr in browser_attrs:
                if attr not in ['instruments', 'sounds', 'drums', 'audio_effects', 'midi_effects'] and \
                   (category_type == "all" or category_type == attr):
                    try:
                        item = getattr(app.browser, attr)
                        if hasattr(item, 'children') or hasattr(item, 'name'):
                            category = process_item(item)
                            if category:
                                category["name"] = attr.capitalize()
                                result["categories"].append(category)
                    except Exception as e:
                        self.log_message("Error processing {0}: {1}".format(attr, str(e)))
            
            # The MCP server reports this back to the caller; without it the
            # header always claimed zero folders.
            result["total_folders"] = folder_count[0]

            self.log_message("Browser tree generated for {0} with {1} root categories".format(
                category_type, len(result['categories'])))
            return result
            
        except Exception as e:
            self._log_command_error("Error getting browser tree", e)
            raise
    
    def get_browser_items_at_path(self, path):
        """
        Get browser items at a specific path.
        
        Args:
            path: Path in the format "category/folder/subfolder"
                 where category is one of: instruments, sounds, drums, audio_effects, midi_effects
                 or any other available browser category
                 
        Returns:
            Dictionary with items at the specified path
        """
        try:
            # Access the application's browser instance instead of creating a new one
            app = self.application()
            if not app:
                raise RuntimeError("Could not access Live application")
                
            # Check if browser is available
            if not hasattr(app, 'browser') or app.browser is None:
                raise RuntimeError("Browser is not available in the Live application")
            
            # Log available browser attributes to help diagnose issues
            browser_attrs = [attr for attr in dir(app.browser) if not attr.startswith('_')]
            self.log_message("Available browser attributes: {0}".format(browser_attrs))
                
            # Parse the path
            path_parts = path.split("/")
            if not path_parts:
                raise ValueError("Invalid path")
            
            # Determine the root category
            root_category = path_parts[0].lower()
            current_item = None
            
            # Check standard categories first
            if root_category == "instruments" and hasattr(app.browser, 'instruments'):
                current_item = app.browser.instruments
            elif root_category == "sounds" and hasattr(app.browser, 'sounds'):
                current_item = app.browser.sounds
            elif root_category == "drums" and hasattr(app.browser, 'drums'):
                current_item = app.browser.drums
            elif root_category == "audio_effects" and hasattr(app.browser, 'audio_effects'):
                current_item = app.browser.audio_effects
            elif root_category == "midi_effects" and hasattr(app.browser, 'midi_effects'):
                current_item = app.browser.midi_effects
            else:
                # Try to find the category in other browser attributes
                found = False
                for attr in browser_attrs:
                    if attr.lower() == root_category:
                        try:
                            current_item = getattr(app.browser, attr)
                            found = True
                            break
                        except Exception as e:
                            self.log_message("Error accessing browser attribute {0}: {1}".format(attr, str(e)))
                
                if not found:
                    # If we still haven't found the category, return available categories
                    return {
                        "path": path,
                        "error": "Unknown or unavailable category: {0}".format(root_category),
                        "available_categories": browser_attrs,
                        "items": []
                    }
            
            # Navigate through the path
            for i in range(1, len(path_parts)):
                part = path_parts[i]
                if not part:  # Skip empty parts
                    continue
                
                if not hasattr(current_item, 'children'):
                    return {
                        "path": path,
                        "error": "Item at '{0}' has no children".format('/'.join(path_parts[:i])),
                        "items": []
                    }
                
                found = False
                for child in current_item.children:
                    if hasattr(child, 'name') and child.name.lower() == part.lower():
                        current_item = child
                        found = True
                        break
                
                if not found:
                    return {
                        "path": path,
                        "error": "Path part '{0}' not found".format(part),
                        "items": []
                    }
            
            # Get items at the current path
            items = []
            if hasattr(current_item, 'children'):
                for child in current_item.children:
                    item_info = {
                        "name": child.name if hasattr(child, 'name') else "Unknown",
                        "is_folder": hasattr(child, 'children') and bool(child.children),
                        "is_device": hasattr(child, 'is_device') and child.is_device,
                        "is_loadable": hasattr(child, 'is_loadable') and child.is_loadable,
                        "uri": child.uri if hasattr(child, 'uri') else None
                    }
                    items.append(item_info)
            
            result = {
                "path": path,
                "name": current_item.name if hasattr(current_item, 'name') else "Unknown",
                "uri": current_item.uri if hasattr(current_item, 'uri') else None,
                "is_folder": hasattr(current_item, 'children') and bool(current_item.children),
                "is_device": hasattr(current_item, 'is_device') and current_item.is_device,
                "is_loadable": hasattr(current_item, 'is_loadable') and current_item.is_loadable,
                "items": items
            }
            
            self.log_message("Retrieved {0} items at path: {1}".format(len(items), path))
            return result
            
        except Exception as e:
            self._log_command_error("Error getting browser items at path", e)
            raise
