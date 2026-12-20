"""Audio capture/playback abstraction backed by `sounddevice` (P4-01)."""

from __future__ import annotations

import queue
from collections.abc import Sequence
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel


class AudioDevice(BaseModel):
    """Metadata describing an audio input or output device."""

    index: int
    name: str
    max_input_channels: int = 0
    max_output_channels: int = 0
    default_samplerate: float = 16_000.0


@runtime_checkable
class AudioInput(Protocol):
    """Protocol for streaming mono float32 microphone frames."""

    def start(self) -> None: ...
    def read(self, timeout: float | None = None) -> list[float] | None: ...
    def stop(self) -> None: ...


@runtime_checkable
class AudioOutput(Protocol):
    """Protocol for playing mono float32 audio frames."""

    def play(self, samples: Sequence[float], sample_rate: int = 16_000) -> None: ...
    def stop(self) -> None: ...


def _load_sounddevice(sd_module: Any = None) -> Any:
    if sd_module is not None:
        return sd_module
    try:
        import sounddevice as sd
    except ImportError as exc:
        raise RuntimeError(
            "sounddevice is not installed. Install with: uv sync --extra voice"
        ) from exc
    return sd


def list_audio_devices(*, sd_module: Any = None) -> list[AudioDevice]:
    """List available audio devices via `sounddevice.query_devices()`."""
    sd = _load_sounddevice(sd_module)
    raw_devices = sd.query_devices()
    devices: list[AudioDevice] = []
    for idx, entry in enumerate(raw_devices):
        devices.append(
            AudioDevice(
                index=idx,
                name=str(entry.get("name", f"Device {idx}")),
                max_input_channels=int(entry.get("max_input_channels", 0)),
                max_output_channels=int(entry.get("max_output_channels", 0)),
                default_samplerate=float(entry.get("default_samplerate", 16_000.0)),
            )
        )
    return devices


def select_audio_device(
    device: int | str | None = None,
    *,
    kind: Literal["input", "output"] = "input",
    sd_module: Any = None,
) -> AudioDevice | None:
    """Resolve an audio device by index or case-insensitive name substring.

    Returns `None` when `device is None` (meaning: use system default).
    """
    if device is None:
        return None
    devices = list_audio_devices(sd_module=sd_module)
    chan_field = "max_input_channels" if kind == "input" else "max_output_channels"
    eligible = [d for d in devices if getattr(d, chan_field) > 0]

    if isinstance(device, int):
        for d in eligible:
            if d.index == device:
                return d
        raise ValueError(f"Audio {kind} device index not found or unsupported: {device}")

    needle = device.strip().lower()
    if not needle:
        return None
    for d in eligible:
        if needle in d.name.lower():
            return d
    raise ValueError(f"Audio {kind} device matching {device!r} not found")


class SoundDeviceInput:
    """Microphone capture stream backed by `sounddevice.InputStream`."""

    def __init__(
        self,
        *,
        sample_rate: int = 16_000,
        channels: int = 1,
        frame_ms: int = 32,
        device: int | str | None = None,
        sd_module: Any = None,
    ) -> None:
        if sample_rate <= 0 or frame_ms <= 0:
            raise ValueError("sample_rate and frame_ms must be positive")
        self.sample_rate = sample_rate
        self.channels = channels
        self.blocksize = max(1, int(sample_rate * frame_ms / 1000))
        self.device = device
        self._sd_module = sd_module
        self._queue: queue.Queue[list[float]] = queue.Queue()
        self._stream: Any = None

    def _callback(self, indata: Any, frames: int, time_info: Any, status: Any) -> None:
        del frames, time_info, status
        mono = [float(row[0]) if hasattr(row, "__getitem__") else float(row) for row in indata]
        self._queue.put(mono)

    def start(self) -> None:
        if self._stream is not None:
            return
        sd = _load_sounddevice(self._sd_module)
        selected = select_audio_device(self.device, kind="input", sd_module=sd)
        dev_idx = selected.index if selected is not None else None
        self._stream = sd.InputStream(
            samplerate=self.sample_rate,
            channels=self.channels,
            dtype="float32",
            blocksize=self.blocksize,
            device=dev_idx,
            callback=self._callback,
        )
        self._stream.start()

    def read(self, timeout: float | None = 0.5) -> list[float] | None:
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def stop(self) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None

    def __enter__(self) -> SoundDeviceInput:
        self.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.stop()


class SoundDeviceOutput:
    """Speaker playback controller backed by `sounddevice.play` / `stop`."""

    def __init__(
        self,
        *,
        sample_rate: int = 16_000,
        device: int | str | None = None,
        sd_module: Any = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.device = device
        self._sd_module = sd_module

    def play(self, samples: Sequence[float], sample_rate: int | None = None) -> None:
        sd = _load_sounddevice(self._sd_module)
        selected = select_audio_device(self.device, kind="output", sd_module=sd)
        dev_idx = selected.index if selected is not None else None
        sd.play(list(samples), samplerate=sample_rate or self.sample_rate, device=dev_idx)

    def stop(self) -> None:
        sd = _load_sounddevice(self._sd_module)
        if hasattr(sd, "get_stream"):
            try:
                sd.get_stream().abort()
            except Exception:
                pass
        sd.stop()
