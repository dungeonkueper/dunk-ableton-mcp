"""Beat grid of whole songs, on synthetic audio with a known tempo and downbeat."""

import json

import numpy as np
import pytest

pytest.importorskip("scipy")
sf = pytest.importorskip("soundfile")

from MCP_Server.ears import beatgrid  # noqa: E402

SR = 22050


def _hit(length_s, decay_s, tone=None, seed=0):
    t = np.arange(int(length_s * SR)) / SR
    body = np.sin(2 * np.pi * np.cumsum(tone(t)) / SR) if tone else np.random.default_rng(seed).normal(size=t.size)
    return body * np.exp(-t / decay_s)


def _chord(notes, length_s):
    t = np.arange(int(length_s * SR)) / SR
    wave = sum(np.sin(2 * np.pi * 440 * 2 ** ((n - 69) / 12) * h * t) / h for n in notes for h in (1, 2, 3))
    return wave * np.minimum(1.0, t / 0.005) * np.minimum(1.0, (length_s - t) / 0.02)


KICK = 0.9 * _hit(0.25, 0.08, lambda t: 50 + 110 * np.exp(-t / 0.025))
SNARE = 0.25 * _hit(0.2, 0.05, seed=1)
HAT = 0.08 * np.diff(_hit(0.05, 0.01, seed=2))
CHORDS = ([57, 60, 64], [62, 65, 69], [55, 59, 62], [60, 64, 67])


def song(tmp_path, bpm, bars=24, lead_in=0.0, cut_beats=0, drift=None, drums=True, name="song.wav"):
    """Kick on 1 and 3, snare on 2 and 4, hats, a chord per bar, a break in bars 9-12."""
    period = 60.0 / bpm
    out = np.zeros(int((lead_in + bars * 4 * period + 1.0) * SR))

    def put(sound, beat):
        start = int(round((lead_in + beat * period + (drift(beat) if drift else 0.0)) * SR))
        out[start:start + sound.size] += sound[:max(0, out.size - start)]

    for bar in range(bars):
        put(0.05 * _chord(CHORDS[bar % 4], 4 * period), bar * 4)
        if not drums or 8 <= bar < 12:
            continue
        for sound, beats in ((KICK, (0, 2, 2.5)), (SNARE, (1, 3)), (HAT, np.arange(0, 4, 0.5))):
            for beat in beats:
                put(sound, bar * 4 + beat)
    out = out[int(round(cut_beats * period * SR)):]
    path = tmp_path / name
    sf.write(path, out / np.abs(out).max() * 0.8, SR)
    return str(path), period


@pytest.mark.parametrize("bpm,lead_in", [(126.0, 0.0), (98.37, 0.7), (171.5, 0.05)])
def test_tempo_and_downbeat_of_a_steady_song(tmp_path, bpm, lead_in):
    path, _ = song(tmp_path, bpm, lead_in=lead_in)
    grid = beatgrid.find_beat_grid(path, expected_bpm=126.0)
    # Good enough that the last bar is still on the grid.
    assert abs(grid["bpm"] - bpm) / bpm * grid["length_s"] < 0.005
    assert grid["downbeat_s"] == pytest.approx(lead_in, abs=0.005)
    assert grid["downbeat_confidence"] == "high"
    assert grid["steady"] and grid["drift_ms"] < 5
    json.dumps(grid, allow_nan=False)


def test_downbeat_of_a_song_that_starts_inside_a_bar(tmp_path):
    path, period = song(tmp_path, 126.0, cut_beats=1)
    grid = beatgrid.find_beat_grid(path)
    assert grid["downbeat_s"] == pytest.approx(3 * period, abs=0.005)
    assert grid["downbeat_confidence"] != "high"        # the start of the file says otherwise


def test_wobbling_tempo_is_reported(tmp_path):
    path, _ = song(tmp_path, 120.0, bars=48, drift=lambda beat: 0.03 * np.sin(2 * np.pi * beat / 96))
    grid = beatgrid.find_beat_grid(path)
    assert grid["bpm_measured"] == pytest.approx(120.0, abs=0.2)
    assert not grid["steady"]
    assert 20 < grid["drift_ms"] < 60


@pytest.mark.parametrize("drift", [
    lambda beat: 0.04 * np.sin(2 * np.pi * beat / 64),                       # wobbles faster than a line can follow
    lambda beat: max(0, beat - 72) * (60 / 124.0 - 60 / 120.0),              # another tempo in the second half
    lambda beat: 0.25 if beat >= 72 else 0.0,                                # half a beat too many
], ids=["wobble", "tempo change", "half beat"])
def test_song_that_leaves_the_grid_is_not_steady(tmp_path, drift):
    path, _ = song(tmp_path, 120.0, bars=36, drift=drift)
    assert not beatgrid.find_beat_grid(path)["steady"]


def test_an_extra_beat_moves_the_bars_but_not_the_grid(tmp_path):
    path, period = song(tmp_path, 120.0, bars=48, drift=lambda beat: 0.5 if beat >= 96 else 0.0)
    grid = beatgrid.find_beat_grid(path)
    assert grid["steady"]
    assert grid["bar_jumps_s"] == [pytest.approx(96 * period, abs=6 * period)]


def test_expected_tempo_only_decides_the_octave(tmp_path):
    path, _ = song(tmp_path, 87.0)
    assert beatgrid.find_beat_grid(path, expected_bpm=90)["bpm"] == 87.0
    assert beatgrid.find_beat_grid(path, expected_bpm=170)["bpm"] == 174.0
    # A set at another tempo does not pull the measurement towards it.
    assert beatgrid.find_beat_grid(path, expected_bpm=100)["bpm"] == 87.0


def test_short_loop(tmp_path):
    path, _ = song(tmp_path, 126.0, bars=4)
    grid = beatgrid.find_beat_grid(path)
    assert grid["bpm"] == 126.0 and grid["steady"]
    assert grid["downbeat_s"] == pytest.approx(0.0, abs=0.005)


def test_three_four_time(tmp_path):
    period = 60.0 / 100.0
    out = np.zeros(int(72 * period * SR) + SR)
    for beat in range(72):
        for sound in ([KICK, 0.05 * _chord(CHORDS[beat // 3 % 4], 3 * period)] if beat % 3 == 0 else [SNARE]):
            start = int(beat * period * SR)
            out[start:start + sound.size] += sound[:out.size - start]
    path = str(tmp_path / "waltz.wav")
    sf.write(path, out[int(period * SR):] * 0.5, SR)       # starts on the two
    grid = beatgrid.find_beat_grid(path, beats_per_bar=3)
    assert grid["bpm"] == 100.0 and grid["steady"]
    assert grid["downbeat_s"] == pytest.approx(2 * period, abs=0.005)


def test_given_tempo_is_kept(tmp_path):
    path, _ = song(tmp_path, 126.0, lead_in=0.3)
    grid = beatgrid.find_beat_grid(path, bpm=126)
    assert grid["bpm"] == 126.0 and grid["bpm_measured"] == 126.0
    assert grid["downbeat_s"] == pytest.approx(0.3, abs=0.005)


def test_audio_without_a_beat(tmp_path):
    silence, noise = str(tmp_path / "silence.wav"), str(tmp_path / "noise.wav")
    sf.write(silence, np.zeros(30 * SR), SR)
    sf.write(noise, np.random.default_rng(3).normal(size=30 * SR) * 0.1, SR)
    with pytest.raises(ValueError, match="No beat"):
        beatgrid.find_beat_grid(silence)
    assert not beatgrid.find_beat_grid(noise)["steady"]


def test_unreadable_file_does_not_leak_its_path(tmp_path):
    path = tmp_path / "private-name.wav"
    path.write_text("no audio")
    with pytest.raises(ValueError) as error:
        beatgrid.find_beat_grid(str(path))
    assert "private-name" not in str(error.value)


@pytest.mark.parametrize("rate", [SR, 88200])
def test_reading_in_blocks_changes_nothing(tmp_path, monkeypatch, rate):
    path, _ = song(tmp_path, 126.0, bars=12)
    if rate != SR:
        sf.write(path, np.repeat(sf.read(path)[0], rate // SR), rate)
    whole = beatgrid._read_curves(path)
    monkeypatch.setattr(beatgrid, "_BLOCK_S", 5.0)
    blocks = beatgrid._read_curves(path)
    for key in ("full", "low", "mid", "energy", "notes", "levels_db"):
        assert whole[key].shape == blocks[key].shape
        assert np.allclose(whole[key], blocks[key], atol=0.02), key


def test_tempo_is_rounded_only_as_far_as_the_length_allows():
    assert beatgrid._round_tempo(125.996, 180.0) == 126.0
    assert beatgrid._round_tempo(125.96, 180.0) == 125.96
    assert beatgrid._round_tempo(98.4, 60.0) == 98.4
