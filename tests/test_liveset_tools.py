"""Sidechain sources, monitoring, track colors, warp markers and grooves.

The MCP tools run against the real Remote Script, which in turn runs against
fakes. The fakes copy the documented limits of Live's API that matter here:
warp markers have to fit between their neighbours, the last one stays, a hidden
one follows it, Live applies some writes only on its next tick, colors snap to
the palette, and a groove can be replaced but not removed.
"""

import asyncio
import json
import sys
import threading
import types

import pytest
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

import MCP_Server.server as server
from MCP_Server.liveset_tools import register_liveset_tools, straight_markers, straight_range
from tests.test_remote_script_bridge import _load_script_module, make_instance
from tests.test_returns_and_sends import _hermetic  # noqa: F401


# ---------------------------------------------------------------- Live fakes

class World(object):
    """Writes that Live applies on its next tick."""

    def __init__(self):
        self.pending = []

    def tick(self):
        pending, self.pending = self.pending, []
        for apply in pending:
            apply()


class WarpMarker(object):
    def __init__(self, sample_time=0.0, beat_time=0.0):
        self.sample_time = sample_time
        self.beat_time = beat_time


class Clip(object):
    """Session or Arrangement clip; audio if it has seconds."""

    def __init__(self, world, name="Clip", seconds=None, warping=True, markers=((0.0, 0.0),), tail_bpm=120.0,
                 path="/music/song.wav", looping=False):
        self.world = world
        self.name = name
        self.is_audio_clip = seconds is not None
        self.is_midi_clip = not self.is_audio_clip
        self.file_path = path
        self.sample_rate = 44100.0
        self.sample_length = int((seconds or 0) * 44100)
        self.seconds = seconds
        self.markers = [list(m) for m in markers]
        self.tail_bpm = tail_bpm
        self.warp_mode = 0
        self.looping = looping
        self._warping = warping
        self._groove = None
        self.refuse_at = None           # Live refuses a marker at this sample_time
        self.log = []
        end = self.beat_at(seconds) if seconds and warping else seconds or 4.0
        self.__dict__.update(loop_start=0.0, loop_end=end, start_marker=0.0, end_marker=end)

    def __setattr__(self, key, value):
        ready = "end_marker" in self.__dict__
        if ready and key == "loop_start" and value >= self.loop_end or ready and key == "loop_end" and value <= self.loop_start:
            raise RuntimeError("Loop start must be before loop end")
        if ready and key == "start_marker" and not self.looping:
            return      # silently ignored by Live
        object.__setattr__(self, key, value)

    @property
    def warping(self):
        return self._warping

    @warping.setter
    def warping(self, value):
        def apply():
            object.__setattr__(self, "_warping", value)
        self.world.pending.append(lambda: self.world.pending.append(apply))      # takes two ticks

    @property
    def warp_markers(self):
        if not self._warping:
            raise RuntimeError("Clip is not warped")
        sample, beat = self.markers[-1]
        hidden = WarpMarker(sample + 0.03125 * 60.0 / self.tail_bpm, beat + 0.03125)
        return tuple([WarpMarker(*m) for m in self.markers] + [hidden])

    def beat_at(self, seconds):
        sample, beat = [m for m in self.markers if m[0] <= seconds][-1]
        return beat + (seconds - sample) * self.tail_bpm / 60.0

    def _index(self, beat):
        for i, marker in enumerate(self.markers):
            if abs(marker[1] - beat) < 1e-6:
                return i
        raise RuntimeError("No warp marker at this beat time")

    def _check(self, markers):
        for (s0, b0), (s1, b1) in zip(markers, markers[1:]):
            if s1 <= s0 or b1 <= b0 or not 5.0 <= 60.0 * (b1 - b0) / (s1 - s0) <= 999.0:
                raise RuntimeError("Invalid warp marker position")

    def add_warp_marker(self, marker):
        if not isinstance(marker, WarpMarker):
            raise TypeError("Python argument types did not match C++ signature")
        if not self._warping or not 0 <= marker.sample_time <= self.seconds:
            raise RuntimeError("Invalid warp marker position")
        if marker.sample_time == self.refuse_at:
            raise RuntimeError("Live refused this marker")
        markers = sorted(self.markers + [[marker.sample_time, marker.beat_time]])
        self._check(markers)
        object.__setattr__(self, "markers", markers)
        self.log.append("add")

    def remove_warp_marker(self, beat):
        index = self._index(beat)
        if len(self.markers) == 1:
            raise RuntimeError("The last warp marker cannot be removed")
        del self.markers[index]
        self.log.append("remove")

    def move_warp_marker(self, beat, distance):
        moved = [list(m) for m in self.markers]
        moved[self._index(beat)][1] += distance
        self._check(moved)
        object.__setattr__(self, "markers", moved)
        self.log.append("move")

    @property
    def groove(self):
        return self._groove

    @groove.setter
    def groove(self, value):
        if value is None:
            raise TypeError("Python argument types did not match C++ signature")
        object.__setattr__(self, "_groove", value)


class Slot(object):
    def __init__(self, clip=None):
        self.clip = clip

    @property
    def has_clip(self):
        return self.clip is not None


class Track(object):
    PALETTE = (0x886CE4, 0x10A4EE, 0xF66C03, 0xA9A9A9, 0xFF3636)

    def __init__(self, name, clips=(), devices=(), group=False):
        self.name = name
        self.clip_slots = [Slot(clip) for clip in clips]
        self.arrangement_clips = []
        self.devices = list(devices)
        self.group = group
        self._color = 0xFF3636
        self._monitoring = 1

    @property
    def color(self):
        return self._color

    @color.setter
    def color(self, value):
        def distance(entry):
            return sum(((entry >> s & 255) - (value >> s & 255)) ** 2 for s in (16, 8, 0))
        self._color = min(self.PALETTE, key=distance)

    @property
    def color_index(self):
        return self.PALETTE.index(self._color)

    @color_index.setter
    def color_index(self, value):
        self._color = self.PALETTE[value]

    @property
    def current_monitoring_state(self):
        if self.group:
            raise RuntimeError("Master, group and return tracks have no monitoring state")
        return self._monitoring

    @current_monitoring_state.setter
    def current_monitoring_state(self, value):
        self._monitoring = value


class Routing(object):
    """RoutingType/RoutingChannel: a new object on every read, equal by content."""

    def __init__(self, name, attached=None, category="track"):
        self.display_name = name
        self.attached_object = attached
        self.category = category


class Param(object):
    def __init__(self, name, value=0.0):
        self.name, self.value, self.min, self.max = name, value, 0.0, 1.0


class Device(object):
    def __init__(self, name, class_name, parameters=()):
        self.name, self.class_name = name, class_name
        self.parameters = [Param("Device On", 1.0)] + [Param(p) for p in parameters]


class Compressor(Device):
    """Its channel list follows the source one tick later."""

    def __init__(self, world, tracks):
        Device.__init__(self, "Compressor", "Compressor2", ["S/C On", "S/C Mix"])
        self.world, self.tracks = world, tracks
        self.source, self.channel, self.stale = 0, "", False
        self.refuse_channel = False

    @property
    def available_input_routing_types(self):
        return [Routing("No Input", category="none"), Routing("Ext. In", category="external")] + [
            Routing("%d-%s" % (i + 1, t.name), t) for i, t in enumerate(self.tracks)]

    @property
    def input_routing_type(self):
        return self.available_input_routing_types[self.source]

    @input_routing_type.setter
    def input_routing_type(self, value):
        names = [t.display_name for t in self.available_input_routing_types]
        self.source, self.stale = names.index(value.display_name), True

        def settle():
            self.stale, self.channel = False, "Post Mixer" if self.source > 1 else ""
        self.world.pending.append(settle)

    @property
    def available_input_routing_channels(self):
        names = ("Pre FX", "Post FX", "Post Mixer") if self.source > 1 and not self.stale else ("",)
        return [Routing(name, category=None) for name in names]

    @property
    def input_routing_channel(self):
        return Routing(self.channel, category=None)

    @input_routing_channel.setter
    def input_routing_channel(self, value):
        if self.refuse_channel and value.display_name == "Post FX":
            raise RuntimeError("Live refused the channel")
        self.channel = value.display_name


class Song(object):
    tempo = 126.0
    groove_amount = 1.0

    def __init__(self, tracks, returns=()):
        self.tracks, self.return_tracks = list(tracks), list(returns)
        self.master_track = Track("Main", group=True)
        self.groove_pool = types.SimpleNamespace(grooves=[
            types.SimpleNamespace(name=name, base=3, timing_amount=100.0, velocity_amount=0.0, random_amount=0.0,
                                  quantization_amount=0.0) for name in ("LY Funk 04", "MPC 16 Swing-57")])
        self.undo_steps = []

    def begin_undo_step(self):
        self.undo_steps.append("open")

    def end_undo_step(self):
        self.undo_steps[-1] = "done"


class Live(object):
    """Remote Script on fake Live objects, reachable like the socket connection."""

    def __init__(self, rs, world, song):
        self.rs, self.world, self.song = rs, world, song
        self.script = make_instance(rs)
        self.script._song = song
        self.sent = []
        self.mcp = FastMCP("test")
        register_liveset_tools(self.mcp, lambda: self)

    def send_command(self, command, params=None):
        self.sent.append((command, params))
        command = json.loads(json.dumps({"type": command, "params": params or {}}))
        request = self.rs._CommandRequest(command, self.rs._command_clock() + 10.0)
        self.script._command_thread = threading.current_thread().ident
        self.script._command_queue.put(request)
        for _ in range(60):
            self.script.update_display()
            if request.completed.is_set():
                break
            self.world.tick()
        response = json.loads(json.dumps(request.response, allow_nan=False))
        if response["status"] == "error":
            raise server.AbletonCommandError(response["message"], response.get("error"))
        return response["result"]

    def call(self, tool, **arguments):
        result = asyncio.run(self.mcp.call_tool(tool, arguments))
        content = result[0] if isinstance(result, tuple) else result
        return json.loads(content[0].text)


@pytest.fixture(scope="module")
def rs():
    return _load_script_module()


@pytest.fixture
def world():
    return World()


@pytest.fixture
def make_live(rs, world, monkeypatch, tmp_path):
    module = types.ModuleType("Live")
    module.Clip = types.SimpleNamespace(WarpMarker=WarpMarker)
    monkeypatch.setitem(sys.modules, "Live", module)
    monkeypatch.setenv("ABLETON_MCP_SAFETY_CONFIG", str(tmp_path / "safety.json"))
    (tmp_path / "safety.json").write_text("{}")
    return lambda tracks, returns=(): Live(rs, world, Song(tracks, returns))


# ------------------------------------------------------------------- sidechain

@pytest.fixture
def ducking(make_live, world):
    kick = Track("UT SC Kick")
    tracks = [kick, Track("DK Bass")]
    compressor = Compressor(world, tracks)
    tracks[1].devices = [Device("EQ Eight", "Eq8"), compressor]
    hall = Track("B HALL", devices=[Compressor(world, tracks)], group=True)
    live = make_live(tracks, [Track("A ROOM", group=True), hall])
    live.compressor, live.hall = compressor, hall.devices[0]
    return live


def test_sidechain_source_and_channel_in_one_call(ducking):
    result = ducking.call("set_device_routing", track_index=1, device_index=1, source="UT SC Kick", channel="Post FX")
    assert result["ports"][0]["source"] == "1-UT SC Kick"
    assert result["ports"][0]["channel"] == "Post FX"
    assert result["ports"][0]["available_channels"] == ["Pre FX", "Post FX", "Post Mixer"]
    assert result["sidechain_on"] is True
    assert ducking.compressor.parameters[1].value == 1.0
    assert ducking.song.undo_steps == ["done"]


@pytest.mark.parametrize("how", [{"source": "1-UT SC Kick"}, {"source": "ut sc kick"}, {"source_track_index": 0}])
def test_ways_to_name_the_source(ducking, how):
    ducking.call("set_device_routing", track_index=1, track_type="return", device_index=0, channel="post fx", **how)
    assert (ducking.hall.source, ducking.hall.channel) == (2, "Post FX")


def test_sidechain_can_be_switched_off_again(ducking):
    ducking.call("set_device_routing", track_index=1, device_index=1, source="UT SC Kick")
    result = ducking.call("set_device_routing", track_index=1, device_index=1, source="No Input")
    assert result["sidechain_on"] is False
    result = ducking.call("set_device_routing", track_index=1, device_index=1, sidechain_on=True)
    assert result["sidechain_on"] is True and result["ports"][0]["source"] == "No Input"


def test_unknown_source_lists_what_there_is(ducking):
    with pytest.raises(ToolError, match="1-UT SC Kick, 2-DK Bass"):
        ducking.call("set_device_routing", track_index=1, device_index=1, source="Kick 2")
    assert ducking.compressor.source == 0


def test_ambiguous_source_asks_for_the_index(ducking):
    ducking.song.tracks[1].name = "UT SC Kick"
    with pytest.raises(ToolError, match="source_track_index"):
        ducking.call("set_device_routing", track_index=1, device_index=1, source="UT SC Kick")


@pytest.mark.parametrize("channel,refuse", [("Post Everything", False), ("Post FX", True)])
def test_refused_channel_restores_the_old_source(ducking, channel, refuse):
    ducking.compressor.refuse_channel = refuse
    with pytest.raises(ToolError, match="Everything is back"):
        ducking.call("set_device_routing", track_index=1, device_index=1, source="UT SC Kick", channel=channel)
    assert (ducking.compressor.source, ducking.compressor.channel) == (0, "")
    assert ducking.compressor.parameters[1].value == 0.0


def test_devices_without_routing_say_so(ducking):
    ducking.song.tracks[1].devices[0] = Device("Glue Compressor", "GlueCompressor", ["S/C On"])
    assert "by hand" in ducking.call("get_device_routing", track_index=1, device_index=0)["note"]
    with pytest.raises(ToolError, match="Live's API has no routing for Glue Compressor"):
        ducking.call("set_device_routing", track_index=1, device_index=0, source="UT SC Kick")


def test_ports_of_max_devices(ducking):
    kick = ducking.song.tracks[0]
    types_ = [Routing("No Output", category="none"), Routing("UT SC Kick", kick)]
    channels = [Routing("Track In"), Routing("Post FX")]
    ports = [types.SimpleNamespace(routing_type=types_[0], routing_channel=channels[0], available_routing_types=types_,
                                   available_routing_channels=channels) for _ in range(2)]
    device = Device("Shaper", "MxDeviceAudioEffect")
    device.audio_inputs, device.audio_outputs, device.midi_inputs, device.midi_outputs = ports, (), (), ()
    ducking.song.tracks[1].devices.append(device)
    names = [p["port"] for p in ducking.call("get_device_routing", track_index=1, device_index=2)["ports"]]
    assert names == ["audio_inputs:0", "audio_inputs:1"]
    ducking.call("set_device_routing", track_index=1, device_index=2, port="audio_inputs:1", source="UT SC Kick",
                 channel="Post FX")
    assert ports[0].routing_type is types_[0]
    assert ports[1].routing_type is types_[1] and ports[1].routing_channel is channels[1]


# ---------------------------------------------------------- monitoring, colors

def test_monitoring(make_live):
    live = make_live([Track("UT PRINT"), Track("DRUMS", group=True)])
    assert live.call("set_track_monitoring", track_index=0, monitoring="Off")["monitoring"] == "off"
    assert live.song.tracks[0].current_monitoring_state == 2
    with pytest.raises(ToolError, match="no monitor switch"):
        live.call("set_track_monitoring", track_index=1, monitoring="off")
    with pytest.raises(ToolError, match="must be one of"):
        live.call("set_track_monitoring", track_index=0, monitoring="mute")


def test_track_color_reports_the_palette_color(make_live):
    live = make_live([Track("Lead")])
    for color, shown in (("violet", "#886CE4"), ("#0fa0f0", "#10A4EE"), (2, "#F66C03"), ("3", "#A9A9A9")):
        assert live.call("set_track_color", track_index=0, color=color)["tracks"][0]["color"] == shown
    with pytest.raises(ToolError, match="Unknown color"):
        live.call("set_track_color", track_index=0, color="purple-ish")


def test_color_by_prefix(make_live):
    names = ["LY Tops-Maker", "cl Rolling Bass", "DK_Lead", "UT → FLOW", "LYRA", "1-MIDI", "→"]
    live = make_live([Track(name) for name in names], [Track("UT Verb"), Track("B HALL")])
    plan = live.call("color_tracks_by_prefix", dry_run=True)
    assert [t["name"] for t in plan["tracks"]] == names[:4] + ["UT Verb"]
    assert all(track.color == 0xFF3636 for track in live.song.tracks) and plan["dry_run"]

    result = live.call("color_tracks_by_prefix")
    assert [t["color"] for t in result["tracks"]] == ["#886CE4", "#10A4EE", "#F66C03", "#A9A9A9", "#A9A9A9"]
    assert result["unmatched"] == ["LYRA", "1-MIDI", "→", "B HALL"]
    assert live.song.undo_steps[-1] == "done"

    result = live.call("color_tracks_by_prefix", scheme={"LYRA": "red", "b": 1})
    assert [(t["name"], t["color"]) for t in result["tracks"]] == [("LYRA", "#FF3636"), ("B HALL", "#10A4EE")]


# ---------------------------------------------------------------- warp markers

def grid(clip):
    return [(round(s, 4), round(b, 4)) for s, b in clip.markers]


def test_get_warp_markers_hides_the_shadow_marker(make_live, world):
    clip = Clip(world, "Song", 100.0, markers=[(0.5, 0.0), (60.5, 120.0)], tail_bpm=90.0)
    info = make_live([Track("LY Mix", [clip])]).call("get_warp_markers", track_index=0, clip_index=0)
    assert [(m["sample_time"], m["beat_time"]) for m in info["markers"]] == [(0.5, 0.0), (60.5, 120.0)]
    assert [m["bpm"] for m in info["markers"]] == [pytest.approx(120.0), pytest.approx(90.0)]
    assert info["length_s"] == pytest.approx(100.0) and info["song_tempo"] == 126.0


@pytest.mark.parametrize("old", [
    [(0.0, 0.0)],                                                    # Live's default
    [(0.02, 0.0), (10.0, 20.0), (50.0, 98.0), (90.0, 181.0)],        # auto-warp got it wrong
    [(0.5, 0.0), (30.0, 60.0)],                                      # first marker already right
    [(0.5, -3.0)],                                                   # right place, wrong beat
    [(99.0, 0.0)],                                                   # nothing fits next to this one
    [(0.5, 0.0), (95.5, 190.0)],                                     # already done
])
def test_any_old_markers_can_be_replaced(make_live, world, old):
    clip = Clip(world, "Song", 100.0, markers=old)
    live = make_live([Track("LY Mix", [clip])])
    wanted = [{"sample_time": 0.5, "beat_time": 0}, {"sample_time": 95.5, "beat_time": 190}]
    result = live.call("set_warp_markers", clips=[{"track_index": 0, "clip_index": 0, "markers": wanted}])
    assert grid(clip) == [(0.5, 0.0), (95.5, 190.0)]
    assert result["clips"][0]["markers"][0]["bpm"] == pytest.approx(120.0)
    assert live.song.undo_steps == ["done"]


def test_unwarped_clip_gets_warped(make_live, world):
    clip = Clip(world, "Song", 100.0, warping=False)
    live = make_live([Track("LY Mix", [clip])])
    live.call("set_warp_markers", clips=[{
        "track_index": 0, "clip_index": 0, "range": {"loop_start": 120, "loop_end": 190},
        "markers": [{"sample_time": 0.5, "beat_time": 0}, {"sample_time": 95.5, "beat_time": 190}]}])
    assert clip.warping and grid(clip) == [(0.5, 0.0), (95.5, 190.0)]
    assert (clip.loop_start, clip.loop_end) == (120, 190)


def test_single_markers_can_be_added_moved_and_removed(make_live, world):
    clip = Clip(world, "Take", 100.0, markers=[(0.0, 0.0), (10.0, 20.0), (50.0, 100.0)])
    live = make_live([Track("LY Take", [clip])])
    live.call("set_warp_markers", clips=[{"track_index": 0, "clip_index": 0, "remove": [20], "add": [
        {"sample_time": 30.0, "beat_time": 61.0}], "move": [{"beat_time": 100, "to_beat_time": 102}]}])
    assert grid(clip) == [(0.0, 0.0), (30.0, 61.0), (50.0, 102.0)]


def test_failure_in_one_clip_restores_all_of_them(make_live, world):
    clips = [Clip(world, "Mix", 100.0, markers=[(0.0, 0.0), (40.0, 81.0)]), Clip(world, "Drums", 100.0, warping=False),
             Clip(world, "Bass", 100.0)]
    clips[2].refuse_at = 95.5
    live = make_live([Track("LY %s" % clip.name, [clip]) for clip in clips])
    wanted = [{"sample_time": 0.5, "beat_time": 0}, {"sample_time": 95.5, "beat_time": 190}]
    with pytest.raises(ToolError, match="Live refused this marker. Everything is back"):
        live.call("set_warp_markers", clips=[{"track_index": i, "clip_index": 0, "markers": wanted} for i in range(3)])
    assert grid(clips[0]) == [(0.0, 0.0), (40.0, 81.0)]
    assert not clips[1].warping
    assert grid(clips[2]) == [(0.0, 0.0)]
    assert live.song.undo_steps == ["done"]


def test_incomplete_rollback_is_admitted(make_live, world):
    clip = Clip(world, "Mix", 100.0, tail_bpm=117.0)
    clip.refuse_at = 0.5
    live = make_live([Track("LY Mix", [clip])])
    add = clip.add_warp_marker

    def add_and_change_the_tail(marker):        # the hidden marker takes over the new tempo
        clip.tail_bpm = 120.0
        add(marker)
    clip.add_warp_marker = add_and_change_the_tail
    with pytest.raises(ToolError, match="Live kept part of the change; undo it"):
        live.call("set_warp_markers", clips=[{"track_index": 0, "clip_index": 0, "markers": [
            {"sample_time": 0.5, "beat_time": 0}, {"sample_time": 95.5, "beat_time": 190}]}])
    assert grid(clip) == [(0.0, 0.0)]


def test_cancelled_request_restores_the_markers(rs, make_live, world):
    clip = Clip(world, "Mix", 100.0, markers=[(0.0, 0.0), (40.0, 81.0)])
    live = make_live([Track("LY Mix", [clip])])
    operation = live.script._execute_command({"type": "set_warp_markers", "params": {"clips": [{
        "track_index": 0, "clip_index": 0,
        "markers": [{"sample_time": 0.5, "beat_time": 0}, {"sample_time": 95.5, "beat_time": 190}]}]}})
    for _ in range(2):
        assert operation.poll() is rs._WAIT_FOR_TICK
    assert grid(clip) != [(0.0, 0.0), (40.0, 81.0)]
    operation.close(failed=True)
    assert grid(clip) == [(0.0, 0.0), (40.0, 81.0)]


@pytest.mark.parametrize("change,message", [
    ({"markers": [{"sample_time": 1, "beat_time": 0}]}, "at least two"),
    ({"markers": [{"sample_time": 1, "beat_time": 4}, {"sample_time": 2, "beat_time": 3}]}, "later beat_time"),
    ({"markers": [{"sample_time": 1, "beat_time": 0}, {"sample_time": 2, "beat_time": 40}]}, "2400.0 BPM"),
    ({"markers": [{"sample_time": 1, "beat_time": 0}, {"sample_time": 101, "beat_time": 200}]}, "inside the sample"),
    ({"remove": [7]}, "No warp marker at beat 7"),
    ({"remove": [0]}, "at least one"),
    ({}, "either markers or"),
    ({"markers": [], "add": [{"sample_time": 1, "beat_time": 2}]}, "either markers or"),
    ({"add": [{"sample_time": 9, "beat_time": 18}], "range": {"loop_begin": 0}}, "range takes"),
])
def test_impossible_requests_change_nothing(make_live, world, change, message):
    clip = Clip(world, "Song", 100.0)
    live = make_live([Track("LY Mix", [clip])])
    with pytest.raises(ToolError, match=message):
        live.call("set_warp_markers", clips=[dict(change, track_index=0, clip_index=0)])
    assert clip.log == [] and grid(clip) == [(0.0, 0.0)]


def test_midi_and_exchanged_clips_are_refused(make_live, world):
    live = make_live([Track("CL Keys", [Clip(world)]), Track("LY Mix", [Clip(world, "Song", 100.0)])])
    with pytest.raises(ToolError, match="Only audio clips"):
        live.call("get_warp_markers", track_index=0, clip_index=0)
    clip_id = live.call("get_warp_markers", track_index=1, clip_index=0)["target_id"]
    live.song.tracks[1].clip_slots[0].clip = Clip(world, "Other song", 100.0)
    with pytest.raises(ToolError, match="Target identity changed"):
        live.call("set_warp_markers", clips=[{"track_index": 1, "clip_index": 0, "clip_id": clip_id, "markers": [
            {"sample_time": 0, "beat_time": 0}, {"sample_time": 90, "beat_time": 180}]}])


# -------------------------------------------------------------------- autowarp

def test_straight_markers():
    first, last = straight_markers(120.0, 0.7, 100.0)
    assert (first["sample_time"], first["beat_time"]) == (0.7, 0.0)
    assert (last["sample_time"], last["beat_time"]) == (pytest.approx(99.7), 198.0)
    # A measured downbeat a hair off the file start is the file start ...
    assert straight_markers(120.0, -0.003, 100.0)[0]["sample_time"] == 0.0
    # ... but a file that really starts late in the bar keeps an exact grid.
    first = straight_markers(120.0, -0.3, 100.0)[0]
    assert (first["sample_time"], first["beat_time"]) == (pytest.approx(1.7), 4.0)


def test_straight_range_keeps_what_the_clip_plays():
    markers = straight_markers(120.0, 0.5, 100.0)
    old = [{"sample_time": 0.0, "beat_time": 0.0, "bpm": 100.0}]
    clip = {"warping": True, "markers": old, "looping": False}
    # The whole file: from the first downbeat to the end.
    assert straight_range(dict(clip, loop_start=0.0, loop_end=166.0), markers, 100.0) == {
        "loop_start": 0.0, "loop_end": pytest.approx(199.0)}
    # A part of it: seconds 16.5 to 32.48 are beats 32 to 64.
    assert straight_range(dict(clip, loop_start=27.5, loop_end=54.13), markers, 100.0) == {
        "loop_start": 32.0, "loop_end": 64.0}
    # Loops end on a full bar; before warping, positions are in seconds.
    assert straight_range({"warping": False, "markers": [], "looping": True, "loop_start": 0.0, "loop_end": 100.0,
                           "start_marker": 0.0, "end_marker": 100.0}, markers, 100.0) == {
        "loop_start": 0.0, "loop_end": 196.0, "start_marker": 0.0, "end_marker": pytest.approx(199.0)}
    # A loop stays on whole beats, even if the old tempo was a little off.
    looped = straight_range(dict(clip, looping=True, loop_start=27.7, loop_end=54.4, start_marker=27.7, end_marker=60.0),
                            markers, 100.0)
    assert (looped["loop_start"], looped["loop_end"]) == (32.0, 64.0)


@pytest.fixture
def stems(make_live, world):
    return make_live([Track("LY %s" % name, [Clip(world, name, seconds)])
                      for name, seconds in (("Mix", 100.0), ("Drums", 100.0), ("Bass", 100.0))])


def test_given_tempo_and_downbeat_need_no_analysis(stems):
    result = stems.call("autowarp_clip", track_index=0, clip_index=0, bpm=126.0, downbeat_s=0.25,
                        same_grid_clips=[{"track_index": 1}, {"track_index": 2}])
    assert result["written"] and result["bpm"] == 126.0 and not result["notes"]
    clips = [track.clip_slots[0].clip for track in stems.song.tracks]
    assert grid(clips[0])[0] == (0.25, 0.0) and len(clips[0].markers) == 2
    assert grid(clips[0]) == grid(clips[1]) == grid(clips[2])
    assert clips[0].loop_start == 0.0
    assert stems.song.undo_steps == ["done"]


def test_missing_file_is_explained(stems):
    with pytest.raises(ToolError, match="not found on this computer"):
        stems.call("autowarp_clip", track_index=0, clip_index=0)


GRID = {"bpm": 126.0, "bpm_measured": 126.0004, "downbeat_s": 0.25, "downbeat_confidence": "high",
        "other_downbeats_s": [0.726], "grid_fit": 1.0, "drift_ms": 0.4, "bar_jumps_s": [], "steady": True,
        "first_sound_s": 0.25, "length_s": 100.0}


@pytest.fixture
def analyzed(stems, monkeypatch, tmp_path):
    """The clip's file exists; the analysis returns what the test puts in."""
    pytest.importorskip("scipy")
    pytest.importorskip("soundfile")
    from MCP_Server.ears import beatgrid
    path = tmp_path / "song.wav"
    path.write_bytes(b"")
    stems.song.tracks[0].clip_slots[0].clip.file_path = str(path)
    stems.grid, stems.asked = dict(GRID), []

    def find_beat_grid(path, **options):
        stems.asked.append(options)
        return stems.grid
    monkeypatch.setattr(beatgrid, "find_beat_grid", find_beat_grid)
    return stems


def test_measured_grid_is_written(analyzed):
    clip = analyzed.song.tracks[0].clip_slots[0].clip
    result = analyzed.call("autowarp_clip", track_index=0, clip_index=0)
    assert result["written"] and result["notes"] == []
    assert grid(clip)[0] == (0.25, 0.0)
    assert result["clips"][0]["markers"][0]["bpm"] == pytest.approx(126.0)
    assert analyzed.asked == [{"bpm": None, "beats_per_bar": 4, "expected_bpm": 126.0}]


def test_dry_run_writes_nothing(analyzed):
    result = analyzed.call("autowarp_clip", track_index=0, clip_index=0, dry_run=True)
    assert not result["written"] and len(result["clips"][0]["markers"]) == 2
    assert [command for command, _ in analyzed.sent] == ["get_warp_markers"]


@pytest.mark.parametrize("change,reason", [
    ({"steady": False, "drift_ms": 38.0}, "38 ms away"),
    ({"steady": False, "grid_fit": 0.7}, "only 70% of the song"),
    ({"steady": False, "grid_fit": 0.2, "drift_ms": None}, "no steady beat")])
def test_unsteady_song_is_left_alone(analyzed, change, reason):
    analyzed.grid.update(change)
    result = analyzed.call("autowarp_clip", track_index=0, clip_index=0)
    assert not result["written"] and reason in result["reason"]
    assert analyzed.song.tracks[0].clip_slots[0].clip.log == []


def test_doubts_are_passed_on(analyzed):
    analyzed.grid.update(downbeat_confidence="low", length_s=99.975, bar_jumps_s=[61.0])
    notes = " ".join(analyzed.call("autowarp_clip", track_index=0, clip_index=0)["notes"])
    assert "first downbeat is not certain" in notes
    assert "25 ms longer or shorter" in notes
    assert "61.0 s" in notes
    # Once the user has said where the one is, there is nothing left to doubt.
    result = analyzed.call("autowarp_clip", track_index=0, clip_index=0, downbeat_s=0.726)
    assert "not certain" not in " ".join(result["notes"])
    assert grid(analyzed.song.tracks[0].clip_slots[0].clip)[0] == (0.726, 0.0)


def test_clip_exchanged_during_the_analysis_is_not_touched(analyzed, world, monkeypatch):
    from MCP_Server.ears import beatgrid
    other = Clip(world, "Other song", 100.0)

    def exchange(path, **options):
        analyzed.song.tracks[0].clip_slots[0].clip = other
        return analyzed.grid
    monkeypatch.setattr(beatgrid, "find_beat_grid", exchange)
    with pytest.raises(ToolError, match="Target identity changed"):
        analyzed.call("autowarp_clip", track_index=0, clip_index=0)
    assert other.log == []


def test_autowarp_of_a_real_file(make_live, world, tmp_path):
    pytest.importorskip("scipy")
    pytest.importorskip("soundfile")
    from tests.test_beatgrid import song
    path, period = song(tmp_path, 123.4, bars=16, lead_in=0.4)
    seconds = 0.4 + 64 * period + 1.0
    clip = Clip(world, "Song", seconds, path=path, tail_bpm=117.0)
    live = make_live([Track("LY Mix", [clip])])
    result = live.call("autowarp_clip", track_index=0, clip_index=0)
    assert result["written"] and result["bpm"] == pytest.approx(123.4, abs=0.01)
    assert clip.markers[0][1] == 0.0 and clip.markers[0][0] == pytest.approx(0.4, abs=0.005)
    # The last marker sits on a beat of the song, not just of the measured grid.
    beats = (clip.markers[1][0] - 0.4) / period
    assert beats == pytest.approx(clip.markers[1][1], abs=0.02)


# --------------------------------------------------------------------- grooves

def test_groove_for_several_clips(make_live, world):
    live = make_live([Track("CL Keys", [Clip(world)]), Track("CL Bass", [Clip(world)])])
    live.song.tracks[1].arrangement_clips = [Clip(world, "Bass A")]
    pool = live.call("get_groove_pool")
    assert [(g["groove_index"], g["name"], g["base"]) for g in pool["grooves"]] == [
        (0, "LY Funk 04", "1/16"), (1, "MPC 16 Swing-57", "1/16")]
    result = live.call("set_clip_groove", groove="ly funk 04", clips=[
        {"track_index": 0, "clip_index": 0}, {"track_index": 1, "clip_index": 0, "clip_location": "arrangement"}])
    assert result["groove"] == "LY Funk 04" and len(result["clips"]) == 2
    funk = live.song.groove_pool.grooves[0]
    assert live.song.tracks[0].clip_slots[0].clip.groove is funk
    assert live.song.tracks[1].arrangement_clips[0].groove is funk
    assert live.song.tracks[1].clip_slots[0].clip.groove is None
    live.call("set_clip_groove", groove=1, clips=[{"track_index": 0, "clip_index": 0}])
    assert live.song.tracks[0].clip_slots[0].clip.groove is live.song.groove_pool.grooves[1]


def test_missing_groove_is_explained(make_live, world):
    live = make_live([Track("CL Keys", [Clip(world)])])
    clips = [{"track_index": 0, "clip_index": 0}]
    with pytest.raises(ToolError, match="0 = LY Funk 04, 1 = MPC"):
        live.call("set_clip_groove", groove="Shuffle", clips=clips)
    live.song.groove_pool.grooves = []
    with pytest.raises(ToolError, match="Groove Pool is empty"):
        live.call("set_clip_groove", groove=0, clips=clips)


# ---------------------------------------------------------------------- safety

def test_routing_policy_covers_the_new_commands(ducking, tmp_path):
    (tmp_path / "safety.json").write_text(json.dumps({"allow": {"routing": False}}))
    for tool, arguments in (("set_track_monitoring", {"monitoring": "off"}), ("set_device_routing", {"source": "x"})):
        with pytest.raises(ToolError, match="Safety policy refuses routing"):
            ducking.call(tool, track_index=1, **arguments)
    ducking.call("get_device_routing", track_index=1, device_index=1)
    ducking.call("set_track_color", track_index=1, color="gray")
