"""Windows system audio (WASAPI loopback) and microphone recording via PyAudioWPatch."""

from __future__ import annotations

import os
import tempfile
import threading
import time
import wave
from array import array
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core.backend import AudioClip, AudioSource, BackendError

MIN_DURATION_S = 0.5
MAX_DURATION_S = 60.0
MAX_FILE_AGE_S = 3600.0
CHUNK_S = 0.02  # a sound that does not fill one buffer is lost
POLL_S = 0.05
DEADLINE_GRACE_S = 0.35
SILENCE_PEAK = 0.002
_PA_INT16 = 8  # pyaudio.paInt16
_PA_CONTINUE = 0
_PA_COMPLETE = 1


def default_audio_dir() -> Path:
    return Path(tempfile.gettempdir()) / "cua-audio"


def peak_level(pcm16: bytes) -> float:
    """Normalized peak amplitude (0.0..1.0) of little-endian 16-bit signed PCM audio."""
    if len(pcm16) < 2:
        return 0.0
    samples = array("h")
    samples.frombytes(pcm16[: len(pcm16) - (len(pcm16) % 2)])
    if not samples:
        return 0.0
    return min(1.0, max(abs(min(samples)), abs(max(samples))) / 32768.0)


def prune_old(directory: Path, max_age_s: float = MAX_FILE_AGE_S) -> None:
    """Remove temporary recordings older than max_age_s, unfinished ones too."""
    if not directory.is_dir():
        return
    cutoff = time.time() - max_age_s
    for path in directory.glob("*.wav*"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink(missing_ok=True)
        except OSError:
            pass


def _default_pa_factory() -> Any:
    try:
        import pyaudiowpatch as pyaudio
    except ImportError as exc:
        raise BackendError(f"PyAudioWPatch is not installed: {exc}") from None
    return pyaudio.PyAudio()


def _pick_device(pa: Any, source: AudioSource, device: str | None) -> dict[str, Any]:
    device = (device or "").strip() or None  # a blank name is part of every name
    if source == "system":
        if device is None:
            try:
                return dict(pa.get_default_wasapi_loopback())
            except Exception as exc:
                raise BackendError(f"No default WASAPI loopback output found: {exc}") from None
        loopbacks = [dict(d) for d in pa.get_loopback_device_info_generator()]
        needle = device.casefold()
        found = next((d for d in loopbacks if needle in str(d.get("name", "")).casefold()), None)
        if found is None:
            names = ", ".join(str(d.get("name", "")) for d in loopbacks) or "none"
            raise BackendError(f'No loopback device matching "{device}". Available: {names}')
        return found

    if device is None:
        try:
            return dict(pa.get_default_input_device_info())
        except Exception as exc:
            raise BackendError(f"No default microphone input found: {exc}") from None
    mics = []
    for idx in range(pa.get_device_count()):
        info = dict(pa.get_device_info_by_index(idx))
        if info.get("maxInputChannels", 0) > 0 and not info.get("isLoopbackDevice", False):
            mics.append(info)
    needle = device.casefold()
    found = next((d for d in mics if needle in str(d.get("name", "")).casefold()), None)
    if found is None:
        names = ", ".join(str(d.get("name", "")) for d in mics) or "none"
        raise BackendError(f'No microphone matching "{device}". Available: {names}')
    return found


def record_audio(
    duration_s: float = 5.0,
    source: AudioSource = "system",
    device: str | None = None,
    *,
    check: Callable[[], None] | None = None,
    out_dir: Path | None = None,
    pa_factory: Callable[[], Any] | None = None,
) -> AudioClip:
    """Capture system loopback or microphone audio to a temporary .wav file."""
    if not (MIN_DURATION_S <= duration_s <= MAX_DURATION_S):
        raise BackendError(f"duration_s must be between {MIN_DURATION_S} and {MAX_DURATION_S}.")
    if check is not None:
        check()

    target_dir = out_dir or default_audio_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    prune_old(target_dir)

    factory = pa_factory or _default_pa_factory
    frames: list[bytes] = []
    with factory() as pa:
        dev = _pick_device(pa, source, device)
        rate = max(8000, int(round(float(dev.get("defaultSampleRate") or 48000))))
        channels = max(1, int(dev.get("maxInputChannels") or 2))  # loopback takes no fewer
        chunk_frames = max(256, int(round(rate * CHUNK_S)))
        total_frames = max(chunk_frames, int(round(rate * duration_s)))
        frame_bytes = 2 * channels
        dev_name = str(dev.get("name", "Unknown device"))

        lock = threading.Lock()
        done = threading.Event()
        captured = 0

        def on_frame(
            in_data: bytes | None,
            frame_count: int,
            _time_info: Any,
            _status: int,
        ) -> tuple[None, int]:
            nonlocal captured
            if not in_data or done.is_set():
                return None, _PA_COMPLETE
            with lock:
                need = total_frames - captured
                if need <= 0:
                    done.set()
                    return None, _PA_COMPLETE
                take_bytes = min(len(in_data), need * frame_bytes)
                frames.append(in_data[:take_bytes])
                captured += take_bytes // frame_bytes
                if captured >= total_frames:
                    done.set()
                    return None, _PA_COMPLETE
            return None, _PA_CONTINUE

        try:
            stream = pa.open(
                format=_PA_INT16,
                channels=channels,
                rate=rate,
                input=True,
                input_device_index=int(dev["index"]),
                frames_per_buffer=chunk_frames,
                stream_callback=on_frame,
            )
        except OSError as exc:
            raise BackendError(f'Could not open "{dev_name}": {exc}') from None
        try:
            stream.start_stream()
            deadline = time.monotonic() + duration_s + DEADLINE_GRACE_S
            while not done.is_set():
                if check is not None:
                    check()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                done.wait(min(POLL_S, remaining))
        finally:
            done.set()
            try:
                stream.stop_stream()
            except OSError:
                pass  # the device is gone, say an unplugged microphone: keep what it sent
            finally:
                stream.close()

    pcm = b"".join(frames)
    if not pcm:
        raise BackendError(
            f'No audio frames received from "{dev_name}" within {duration_s:.1f}s '
            "(device may be idle or in exclusive/ASIO mode)."
        )
    peak = peak_level(pcm)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    out_path = target_dir / f"cua-{source}-{stamp}.wav"
    tmp_path = out_path.with_suffix(".wav.tmp")
    try:
        with wave.open(str(tmp_path), "wb") as wf:
            wf.setnchannels(channels)
            wf.setsampwidth(2)
            wf.setframerate(rate)
            wf.writeframes(pcm)
        os.replace(tmp_path, out_path)
    except OSError:
        tmp_path.unlink(missing_ok=True)
        raise
    actual_s = len(pcm) / (2 * channels * rate) if pcm else 0.0
    return AudioClip(
        path=out_path,
        device=dev_name,
        duration_s=actual_s,
        sample_rate=rate,
        channels=channels,
        peak=peak,
        silent=peak < SILENCE_PEAK,
    )
