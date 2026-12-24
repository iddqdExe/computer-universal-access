"""Unit tests for Windows WASAPI loopback / microphone audio capture."""

from __future__ import annotations

import os
import struct
import threading
import time
import wave
from pathlib import Path

import pytest

from cua.core.backend import BackendError
from cua.core.control import Stopped
from cua.win import audio


class FakeStream:
    def __init__(self, chunks: list[bytes], callback=None) -> None:
        self._chunks = list(chunks)
        self._callback = callback
        self.started = False
        self.closed = False
        self.stopped = False
        self._thread: threading.Thread | None = None

    def start_stream(self) -> None:
        self.started = True
        if self._callback is not None and self._chunks:
            def pump() -> None:
                for chunk in self._chunks:
                    if self.stopped or self.closed:
                        return
                    frames = len(chunk) // 4 or 1
                    _, flag = self._callback(chunk, frames, {}, 0)
                    if flag != 0:
                        return
                    time.sleep(0.005)

            self._thread = threading.Thread(target=pump, daemon=True)
            self._thread.start()

    def stop_stream(self) -> None:
        self.stopped = True
        if self._thread is not None:
            self._thread.join(timeout=1.0)

    def close(self) -> None:
        self.closed = True


class FakePyAudio:
    def __init__(self, loopbacks: list[dict], inputs: list[dict], chunks: list[bytes]) -> None:
        self._loopbacks = loopbacks
        self._inputs = inputs
        self._chunks = chunks
        self.opened: list[dict] = []
        self.stream: FakeStream | None = None
        self.terminated = False

    def __enter__(self) -> FakePyAudio:
        return self

    def __exit__(self, *exc: object) -> None:
        self.terminated = True

    def get_default_wasapi_loopback(self) -> dict:
        if not self._loopbacks:
            raise OSError("no default loopback")
        return self._loopbacks[0]

    def get_loopback_device_info_generator(self):
        yield from self._loopbacks

    def get_default_input_device_info(self) -> dict:
        if not self._inputs:
            raise OSError("no default input")
        return self._inputs[0]

    def get_device_count(self) -> int:
        return len(self._loopbacks) + len(self._inputs)

    def get_device_info_by_index(self, idx: int) -> dict:
        return (self._loopbacks + self._inputs)[idx]

    def open(self, **kwargs) -> FakeStream:
        self.opened.append(kwargs)
        self.stream = FakeStream(self._chunks, callback=kwargs.get("stream_callback"))
        return self.stream


def _tone_pcm(samples: int, amplitude: int = 16384) -> bytes:
    return struct.pack(f"<{samples}h", *([amplitude, -amplitude] * (samples // 2)))


def test_peak_level_measures_silence_and_signal():
    assert audio.peak_level(b"") == 0.0
    assert audio.peak_level(b"\x00\x00" * 100) == 0.0
    assert abs(audio.peak_level(_tone_pcm(100, 16384)) - 0.5) < 0.01


def test_prune_old_removes_only_stale_wavs(tmp_path: Path):
    stale = tmp_path / "cua-old.wav"
    unfinished = tmp_path / "cua-older.wav.tmp"  # the server was killed while it wrote
    fresh = tmp_path / "cua-new.wav"
    other = tmp_path / "notes.txt"
    for p in (stale, unfinished, fresh, other):
        p.write_bytes(b"data")
    old_ts = time.time() - 7200
    for p in (stale, unfinished, other):
        os.utime(p, (old_ts, old_ts))

    audio.prune_old(tmp_path, max_age_s=3600)

    assert not stale.exists() and not unfinished.exists()
    assert fresh.exists()
    assert other.exists()


def test_record_audio_captures_system_loopback_wav(tmp_path: Path):
    loopback = {
        "index": 3,
        "name": "Voicemeeter Input (VB-Audio) [Loopback]",
        "maxInputChannels": 2,
        "defaultSampleRate": 16000.0,
        "isLoopbackDevice": True,
    }
    chunk = _tone_pcm(3200, 16384)  # 1600 stereo frames = 0.1 s at 16 kHz
    pa = FakePyAudio([loopback], [], [chunk] * 5)

    clip = audio.record_audio(0.5, source="system", out_dir=tmp_path, pa_factory=lambda: pa)

    assert clip.path.exists() and clip.path.suffix == ".wav"
    assert clip.device == loopback["name"]
    assert clip.sample_rate == 16000 and clip.channels == 2
    assert not clip.silent and abs(clip.peak - 0.5) < 0.01
    assert pa.opened[0]["input_device_index"] == 3
    assert pa.opened[0]["stream_callback"] is not None
    assert pa.stream is not None and pa.stream.closed and pa.terminated
    with wave.open(str(clip.path), "rb") as wf:
        assert (wf.getnchannels(), wf.getsampwidth(), wf.getframerate()) == (2, 2, 16000)
        assert wf.getnframes() == 8000


def test_record_audio_selects_mic_by_substring_and_errors_on_unknown(tmp_path: Path):
    mics = [
        {"index": 1, "name": "Default Mic", "maxInputChannels": 1,
         "defaultSampleRate": 16000.0, "isLoopbackDevice": False},
        {"index": 2, "name": "HyperX QuadCast", "maxInputChannels": 1,
         "defaultSampleRate": 16000.0, "isLoopbackDevice": False},
    ]
    pa = FakePyAudio([], mics, [b"\x00\x00" * 1600] * 5)
    clip = audio.record_audio(0.5, source="mic", device="quadcast",
                              out_dir=tmp_path, pa_factory=lambda: pa)
    assert clip.device == "HyperX QuadCast" and clip.silent

    pa2 = FakePyAudio([], mics, [])
    with pytest.raises(BackendError, match="HyperX QuadCast"):
        audio.record_audio(0.5, source="mic", device="nonexistent",
                           out_dir=tmp_path, pa_factory=lambda: pa2)


def test_record_audio_cancels_cleanly_even_when_device_produces_no_frames(tmp_path: Path):
    loopback = {
        "index": 0,
        "name": "Main 1/2 (Minifuse 2) [Loopback]",
        "maxInputChannels": 2,
        "defaultSampleRate": 16000.0,
        "isLoopbackDevice": True,
    }
    pa = FakePyAudio([loopback], [], [])  # never produces frames (e.g. ASIO exclusive mode)
    calls = [0]

    def stop_on_second():
        calls[0] += 1
        if calls[0] >= 2:
            raise Stopped()

    with pytest.raises(Stopped):
        audio.record_audio(1.0, source="system", check=stop_on_second,
                           out_dir=tmp_path, pa_factory=lambda: pa)
    assert pa.stream is not None and pa.stream.closed and pa.terminated
    assert list(tmp_path.glob("*.wav")) == []


def test_record_audio_times_out_cleanly_on_idle_or_asio_device(tmp_path: Path):
    loopback = {
        "index": 0,
        "name": "Main 1/2 (Minifuse 2) [Loopback]",
        "maxInputChannels": 2,
        "defaultSampleRate": 48000.0,
        "isLoopbackDevice": True,
    }
    pa = FakePyAudio([loopback], [], [])  # zero frames delivered by WASAPI
    started = time.monotonic()
    with pytest.raises(BackendError, match="ASIO"):
        audio.record_audio(0.5, source="system", out_dir=tmp_path, pa_factory=lambda: pa)
    assert time.monotonic() - started < 2.0
    assert pa.stream is not None and pa.stream.closed and pa.terminated
    assert list(tmp_path.glob("*.wav")) == []


SURROUND = {
    "index": 0,
    "name": "Speakers (7.1) [Loopback]",
    "maxInputChannels": 8,
    "defaultSampleRate": 16000.0,
    "isLoopbackDevice": True,
}


def test_record_audio_opens_a_surround_output_with_all_its_channels(tmp_path: Path):
    chunk = _tone_pcm(1600 * 8)  # 1600 frames of 8 channels = 0.1 s at 16 kHz
    pa = FakePyAudio([SURROUND], [], [chunk] * 5)
    clip = audio.record_audio(0.5, source="system", out_dir=tmp_path, pa_factory=lambda: pa)
    assert pa.opened[0]["channels"] == clip.channels == 8  # loopback takes no other number
    with wave.open(str(clip.path), "rb") as wf:
        assert (wf.getnchannels(), wf.getnframes()) == (8, 8000)


def test_record_audio_reports_a_device_that_cannot_be_opened(tmp_path: Path):
    pa = FakePyAudio([SURROUND], [], [])

    def refuse(**kwargs):
        raise OSError(-9998, "Invalid number of channels")

    pa.open = refuse
    with pytest.raises(BackendError, match=r"Speakers \(7\.1\).*Invalid number of channels"):
        audio.record_audio(0.5, source="system", out_dir=tmp_path, pa_factory=lambda: pa)
    assert pa.terminated


MICS = [
    {"index": 1, "name": "Webcam", "maxInputChannels": 1, "defaultSampleRate": 16000.0},
    {"index": 2, "name": "Headset", "maxInputChannels": 1, "defaultSampleRate": 16000.0},
]
OUTPUTS = [
    {"index": 3, "name": "HDMI monitor [Loopback]", "maxInputChannels": 1,
     "defaultSampleRate": 16000.0, "isLoopbackDevice": True},
    {"index": 4, "name": "Speakers [Loopback]", "maxInputChannels": 1,
     "defaultSampleRate": 16000.0, "isLoopbackDevice": True},
]


@pytest.mark.parametrize("blank", ["", "  "])
@pytest.mark.parametrize(("source", "default"), [("mic", 2), ("system", 4)])
def test_a_blank_device_is_the_default_one_not_the_first(tmp_path, source, default, blank):
    pa = FakePyAudio(OUTPUTS, MICS, [_tone_pcm(1600)] * 5)
    pa.get_default_input_device_info = lambda: MICS[1]
    pa.get_default_wasapi_loopback = lambda: OUTPUTS[1]
    audio.record_audio(0.5, source=source, device=blank, out_dir=tmp_path, pa_factory=lambda: pa)
    assert pa.opened[0]["input_device_index"] == default


def test_a_microphone_that_goes_away_leaves_what_it_recorded(tmp_path, monkeypatch):
    def gone(stream):
        raise OSError(-9999, "Unanticipated host error")

    monkeypatch.setattr(FakeStream, "stop_stream", gone)
    pa = FakePyAudio([], MICS, [_tone_pcm(1600)] * 2)  # 0.2 s, then it is unplugged
    clip = audio.record_audio(0.5, source="mic", out_dir=tmp_path, pa_factory=lambda: pa)
    assert clip.duration_s == pytest.approx(0.2) and clip.path.exists()
    assert pa.stream is not None and pa.stream.closed


def test_a_recording_that_cannot_be_saved_leaves_no_file(tmp_path, monkeypatch):
    def full(wav, data):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(wave.Wave_write, "writeframes", full)
    pa = FakePyAudio([], MICS, [_tone_pcm(1600)] * 5)
    with pytest.raises(OSError, match="No space left"):
        audio.record_audio(0.5, source="mic", out_dir=tmp_path, pa_factory=lambda: pa)
    assert list(tmp_path.iterdir()) == []


def test_a_click_of_60_ms_is_heard(tmp_path):
    sound = _tone_pcm(960)  # 60 ms at 16 kHz

    class FullBuffersOnly(FakePyAudio):  # PortAudio keeps back a buffer that is not full
        def open(self, **kwargs):
            size = 2 * kwargs["channels"] * kwargs["frames_per_buffer"]
            self._chunks = [sound[i:i + size] for i in range(0, len(sound) - size + 1, size)]
            return super().open(**kwargs)

    clip = audio.record_audio(0.5, source="system", out_dir=tmp_path,
                              pa_factory=lambda: FullBuffersOnly(OUTPUTS, [], []))
    assert not clip.silent
