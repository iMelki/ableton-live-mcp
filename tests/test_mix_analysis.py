from __future__ import annotations

import json
import wave
from pathlib import Path

import numpy as np
import pytest

from mix_analysis import analyze_masking, main, read_wav_mono

RATE = 44100


def write_wav(path: Path, signal, width: int = 2, channels: int = 1) -> None:
    signal = np.clip(signal, -1.0, 1.0)
    if channels == 2:
        signal = np.stack([signal, signal], axis=1).reshape(-1)
    if width == 2:
        raw = (signal * 32767).astype("<i2").tobytes()
    else:
        ints = (signal * 8388607).astype(np.int32)
        raw = b"".join(int(v & 0xFFFFFF).to_bytes(3, "little") for v in ints)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(width)
        handle.setframerate(RATE)
        handle.writeframes(raw)


def sine(freq: float, seconds: float = 1.0, amp: float = 0.4):
    t = np.arange(int(RATE * seconds)) / RATE
    return amp * np.sin(2 * np.pi * freq * t)


def test_overlapping_tracks_rank_above_disjoint_ones(tmp_path):
    write_wav(tmp_path / "bass.wav", sine(80))
    write_wav(tmp_path / "bass2.wav", sine(90))
    write_wav(tmp_path / "hats.wav", sine(8000))

    result = analyze_masking([str(tmp_path / n) for n in ("bass.wav", "bass2.wav", "hats.wav")])

    top = result["pairs_by_overlap"][0]
    assert top["tracks"] == ["bass", "bass2"]
    assert top["overlap"] > 0.9
    assert top["shared_bands"] == ["bass"]
    assert result["pairs_by_overlap"][-1]["overlap"] < 0.05
    assert result["tracks"]["hats"]["dominant_band"] == "presence"
    assert result["crowded_band"] == "bass"


def test_mud_share_flags_low_mid_buildup(tmp_path):
    write_wav(tmp_path / "pad.wav", sine(350))
    write_wav(tmp_path / "lead.wav", sine(1000))

    tracks = analyze_masking([str(tmp_path / "pad.wav"), str(tmp_path / "lead.wav")])["tracks"]

    assert tracks["pad"]["mud_share"] > 0.9
    assert tracks["lead"]["mud_share"] < 0.05


def test_reads_24_bit_and_stereo(tmp_path):
    write_wav(tmp_path / "wide.wav", sine(1000), width=3, channels=2)

    samples, rate = read_wav_mono(tmp_path / "wide.wav")

    assert rate == RATE
    assert len(samples) == RATE
    assert abs(samples).max() == pytest.approx(0.4, abs=0.01)


def write_float_wav(path: Path, signal, bits: int = 32, extensible: bool = False, data_size: int | None = None) -> None:
    import struct

    raw = np.asarray(signal, dtype="<f%d" % (bits // 8)).tobytes()
    block = bits // 8
    if extensible:
        fmt = struct.pack("<HHIIHHHHIH14s", 0xFFFE, 1, RATE, RATE * block, block, bits, 22, bits, 4, 3, b"\x00\x00\x00\x00\x10\x00\x80\x00\x00\xaa\x00\x38\x9b\x71")
    else:
        fmt = struct.pack("<HHIIHH", 3, 1, RATE, RATE * block, block, bits)
    size = len(raw) if data_size is None else data_size
    body = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", size) + raw
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)


@pytest.mark.parametrize("bits,extensible", [(32, False), (64, False), (32, True)])
def test_reads_float_wavs(tmp_path, bits, extensible):
    write_float_wav(tmp_path / "f.wav", sine(1000), bits=bits, extensible=extensible)

    samples, rate = read_wav_mono(tmp_path / "f.wav")

    assert rate == RATE
    assert len(samples) == RATE
    assert abs(samples).max() == pytest.approx(0.4, abs=0.001)


def test_reads_unfinalized_capture_with_oversized_data_chunk(tmp_path):
    write_float_wav(tmp_path / "live.wav", sine(1000), data_size=0xFFFFFFFF)

    samples, _ = read_wav_mono(tmp_path / "live.wav")

    assert len(samples) == RATE


def test_rejects_unsupported_format(tmp_path):
    path = tmp_path / "bad.wav"
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(1)
        handle.setframerate(RATE)
        handle.writeframes(b"\x80" * 100)
    with pytest.raises(ValueError, match="Unsupported WAV format"):
        read_wav_mono(path)


def test_rejects_non_wav(tmp_path):
    (tmp_path / "x.wav").write_bytes(b"not a wav file at all")
    with pytest.raises(ValueError, match="Not a RIFF/WAVE"):
        read_wav_mono(tmp_path / "x.wav")


def test_silent_track_does_not_divide_by_zero(tmp_path):
    write_wav(tmp_path / "silent.wav", np.zeros(RATE))
    write_wav(tmp_path / "tone.wav", sine(1000))

    result = analyze_masking([str(tmp_path / "silent.wav"), str(tmp_path / "tone.wav")])

    assert result["pairs_by_overlap"][0]["overlap"] == 0.0
    assert result["tracks"]["silent"]["dominant_band"] is None
    assert result["tracks"]["tone"]["dominant_band"] == "mid"


def test_all_silent_input_has_no_crowded_band(tmp_path):
    write_wav(tmp_path / "a.wav", np.zeros(RATE))

    assert analyze_masking([str(tmp_path / "a.wav")])["crowded_band"] is None


def test_cli_prints_json(tmp_path, capsys):
    write_wav(tmp_path / "a.wav", sine(200))

    assert main([str(tmp_path / "a.wav")]) == 0

    assert '"crowded_band": "low_mid"' in capsys.readouterr().out


def test_cli_privacy_defaults_to_track_numbers(tmp_path, capsys):
    path = tmp_path / "private_collaborator_name.wav"
    write_wav(path, sine(200))

    assert main([str(path), str(path)]) == 0
    result = capsys.readouterr()
    report = json.loads(result.out)
    assert list(report["tracks"]) == ["Track 1", "Track 2"]
    assert report["pairs_by_overlap"][0]["tracks"] == ["Track 1", "Track 2"]
    assert path.stem not in result.out
    assert str(path.parent) not in result.out
    assert not result.err


def test_cli_track_names_are_optional(tmp_path, capsys):
    path = tmp_path / "local_track_name.wav"
    write_wav(path, sine(200))

    assert main(["--include-track-names", str(path)]) == 0
    result = capsys.readouterr()
    assert path.stem in json.loads(result.out)["tracks"]
    assert str(path.parent) not in result.out


@pytest.mark.parametrize("bad_input", ["missing", "malformed", "truncated"])
def test_cli_input_failure_does_not_echo_path(tmp_path, capsys, bad_input):
    path = tmp_path / "private_project_file.wav"
    if bad_input == "malformed":
        path.write_bytes(b"not a wav")
    elif bad_input == "truncated":
        path.write_bytes(b"RIFF" + bytes(4) + b"WAVEfmt " + bytes(4))

    assert main([str(path)]) == 1
    result = capsys.readouterr()
    assert not result.out
    assert "Could not analyze the WAV inputs" in result.err
    assert str(path.parent) not in result.err
    assert path.stem not in result.err
