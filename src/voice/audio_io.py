"""Real Windows winmm.dll audio capture (microphone) and playback (speaker) with exclusive backend reservation."""

from __future__ import annotations

import collections
import ctypes
from ctypes import wintypes
import os
import threading
import time
import wave
from dataclasses import dataclass
from enum import Enum
from typing import Deque, List, Optional, Protocol

winmm = ctypes.windll.winmm

WAVE_FORMAT_PCM = 1
CALLBACK_NULL = 0x00000000
WHDR_DONE = 0x00000001
MMSYSERR_NOERROR = 0


class WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", wintypes.WORD),
        ("nChannels", wintypes.WORD),
        ("nSamplesPerSec", wintypes.DWORD),
        ("nAvgBytesPerSec", wintypes.DWORD),
        ("nBlockAlign", wintypes.WORD),
        ("wBitsPerSample", wintypes.WORD),
        ("cbSize", wintypes.WORD),
    ]


class WAVEHDR(ctypes.Structure):
    _fields_ = [
        ("lpData", ctypes.c_char_p),
        ("dwBufferLength", wintypes.DWORD),
        ("dwBytesRecorded", wintypes.DWORD),
        ("dwUser", ctypes.c_size_t),
        ("dwFlags", wintypes.DWORD),
        ("dwLoops", wintypes.DWORD),
        ("lpNext", ctypes.c_void_p),
        ("reserved", ctypes.c_size_t),
    ]


class WAVEINCAPSW(ctypes.Structure):
    _fields_ = [
        ("wMid", wintypes.WORD),
        ("wPid", wintypes.WORD),
        ("vDriverVersion", wintypes.UINT),
        ("szPname", wintypes.WCHAR * 32),
        ("dwFormats", wintypes.DWORD),
        ("wChannels", wintypes.WORD),
        ("wReserved1", wintypes.WORD),
    ]


class WAVEOUTCAPSW(ctypes.Structure):
    _fields_ = [
        ("wMid", wintypes.WORD),
        ("wPid", wintypes.WORD),
        ("vDriverVersion", wintypes.UINT),
        ("szPname", wintypes.WCHAR * 32),
        ("dwFormats", wintypes.DWORD),
        ("wChannels", wintypes.WORD),
        ("wReserved1", wintypes.WORD),
        ("dwSupport", wintypes.DWORD),
    ]


@dataclass(frozen=True)
class AudioDeviceInfo:
    device_id: int
    name: str
    channels: int


class MicState(str, Enum):
    OFF = "OFF"
    STARTING = "STARTING"
    ACTIVE = "ACTIVE"
    STOPPING = "STOPPING"
    ERROR = "ERROR"


class PlaybackState(str, Enum):
    IDLE = "IDLE"
    PLAYING = "PLAYING"
    STOPPING = "STOPPING"
    INTERRUPTED = "INTERRUPTED"
    ERROR = "ERROR"


def list_capture_devices() -> List[AudioDeviceInfo]:
    count = int(winmm.waveInGetNumDevs())
    out: List[AudioDeviceInfo] = []
    for i in range(count):
        caps = WAVEINCAPSW()
        if winmm.waveInGetDevCapsW(i, ctypes.byref(caps), ctypes.sizeof(caps)) == MMSYSERR_NOERROR:
            out.append(AudioDeviceInfo(device_id=i, name=caps.szPname, channels=int(caps.wChannels)))
    return out


def list_playback_devices() -> List[AudioDeviceInfo]:
    count = int(winmm.waveOutGetNumDevs())
    out: List[AudioDeviceInfo] = []
    for i in range(count):
        caps = WAVEOUTCAPSW()
        if winmm.waveOutGetDevCapsW(i, ctypes.byref(caps), ctypes.sizeof(caps)) == MMSYSERR_NOERROR:
            out.append(AudioDeviceInfo(device_id=i, name=caps.szPname, channels=int(caps.wChannels)))
    return out


@dataclass(frozen=True)
class MicStatus:
    state: MicState
    active: bool
    device_id: int
    sample_rate: int
    channels: int
    generation_id: int = 0
    backend_reserved: bool = False
    owner_user_id: Optional[str] = None
    buffered_chunks: int = 0
    buffered_bytes: int = 0
    overflow_chunks: int = 0
    overflow_bytes: int = 0
    last_error: Optional[str] = None


class CaptureSessionHandle(Protocol):
    def read_chunk(self, timeout_s: float) -> Optional[bytes]: ...
    def close(self) -> None: ...


class AudioCaptureBackend(Protocol):
    def list_devices(self) -> List[AudioDeviceInfo]: ...
    def open_stream(self, device_id: int, sample_rate: int, channels: int) -> CaptureSessionHandle: ...


class _WinmmStreamHandle:
    def __init__(self, hwi: ctypes.c_void_p, chunk_bytes: int) -> None:
        self._hwi = hwi
        self._closed = False
        self._close_lock = threading.Lock()
        self._close_started = False
        self._close_completed = False
        self._close_error: Optional[str] = None
        self._close_done_ev = threading.Event()
        self._buffers = [ctypes.create_string_buffer(chunk_bytes) for _ in range(4)]
        self._headers = [
            WAVEHDR(lpData=ctypes.cast(b, ctypes.c_char_p), dwBufferLength=chunk_bytes) for b in self._buffers
        ]
        for hdr in self._headers:
            winmm.waveInPrepareHeader(hwi, ctypes.byref(hdr), ctypes.sizeof(hdr))
            winmm.waveInAddBuffer(hwi, ctypes.byref(hdr), ctypes.sizeof(hdr))
        winmm.waveInStart(hwi)

    def read_chunk(self, timeout_s: float) -> Optional[bytes]:
        deadline = time.perf_counter() + timeout_s
        while not self._closed:
            for hdr in self._headers:
                if hdr.dwFlags & WHDR_DONE:
                    data = ctypes.string_at(hdr.lpData, hdr.dwBytesRecorded) if hdr.dwBytesRecorded > 0 else b""
                    hdr.dwFlags &= ~WHDR_DONE
                    hdr.dwBytesRecorded = 0
                    if not self._closed:
                        winmm.waveInAddBuffer(self._hwi, ctypes.byref(hdr), ctypes.sizeof(hdr))
                    if data:
                        return data
            if time.perf_counter() >= deadline:
                return None
            time.sleep(0.02)
        return None

    def close(self) -> None:
        """Synchronized, idempotent, exactly-once native WinMM cleanup; concurrent callers wait."""
        with self._close_lock:
            if self._close_completed:
                if self._close_error:
                    raise RuntimeError(self._close_error)
                return
            if self._close_started:
                wait_ev = self._close_done_ev
            else:
                self._close_started = True
                self._closed = True
                wait_ev = None

        if wait_ev is not None:
            wait_ev.wait()
            with self._close_lock:
                if self._close_error:
                    raise RuntimeError(self._close_error)
            return

        err_parts: List[str] = []
        try:
            rc_stop = int(winmm.waveInStop(self._hwi))
            if rc_stop != MMSYSERR_NOERROR:
                err_parts.append(f"waveInStop={rc_stop}")
            rc_rst = int(winmm.waveInReset(self._hwi))
            if rc_rst != MMSYSERR_NOERROR:
                err_parts.append(f"waveInReset={rc_rst}")
            for hdr in self._headers:
                rc_unp = int(winmm.waveInUnprepareHeader(self._hwi, ctypes.byref(hdr), ctypes.sizeof(hdr)))
                if rc_unp != MMSYSERR_NOERROR:
                    err_parts.append(f"waveInUnprepareHeader={rc_unp}")
            rc_cls = int(winmm.waveInClose(self._hwi))
            if rc_cls != MMSYSERR_NOERROR:
                err_parts.append(f"waveInClose={rc_cls}")
        except Exception as exc:
            err_parts.append(str(exc))

        err_msg = "; ".join(err_parts) if err_parts else None
        with self._close_lock:
            self._close_error = err_msg
            self._close_completed = True
            self._close_done_ev.set()
        if err_msg:
            raise RuntimeError(f"WinMM stream cleanup failed: {err_msg}")


class WinmmCaptureBackend:
    """Real Windows winmm.dll waveIn audio capture backend."""

    def list_devices(self) -> List[AudioDeviceInfo]:
        return list_capture_devices()

    def open_stream(self, device_id: int, sample_rate: int, channels: int) -> CaptureSessionHandle:
        wfx = WAVEFORMATEX(
            wFormatTag=WAVE_FORMAT_PCM,
            nChannels=channels,
            nSamplesPerSec=sample_rate,
            nAvgBytesPerSec=sample_rate * channels * 2,
            nBlockAlign=channels * 2,
            wBitsPerSample=16,
            cbSize=0,
        )
        hwi = ctypes.c_void_p()
        rc = winmm.waveInOpen(ctypes.byref(hwi), device_id, ctypes.byref(wfx), 0, 0, CALLBACK_NULL)
        if rc != MMSYSERR_NOERROR:
            raise RuntimeError(f"waveInOpen failed with code {rc}")
        chunk_bytes = int(sample_rate * channels * 2 * 0.1)
        return _WinmmStreamHandle(hwi, chunk_bytes)


class MicrophoneCaptureService:
    """Exclusive-reservation microphone capture (at most 1 open_stream / active stream at any time)."""

    def __init__(
        self,
        backend: Optional[AudioCaptureBackend] = None,
        max_chunks: int = 300,
        max_bytes: int = 960_000,
    ) -> None:
        self._backend: AudioCaptureBackend = backend or WinmmCaptureBackend()
        self._lock = threading.Lock()
        self._state = MicState.OFF
        self._device_id = 0
        self._sample_rate = 16000
        self._channels = 1
        self._generation_id = 0
        self._owner_user_id: Optional[str] = None
        self._last_error: Optional[str] = None
        self._max_chunks = max(5, max_chunks)
        self._max_bytes = max(3200, max_bytes)
        self._chunks: Deque[bytes] = collections.deque()
        self._buffered_bytes = 0
        self._overflow_chunks = 0
        self._overflow_bytes = 0
        self._stream: Optional[CaptureSessionHandle] = None
        self._capture_thread: Optional[threading.Thread] = None
        self._stop_ev = threading.Event()
        # Exclusive backend reservation: _open_done_ev tracks in-flight open_stream();
        # _backend_idle_ev tracks complete backend release (OFF/ERROR).
        self._open_in_flight = False
        self._open_done_ev = threading.Event()
        self._open_done_ev.set()
        self._backend_reserved = False
        self._backend_idle_ev = threading.Event()
        self._backend_idle_ev.set()

    def _reconcile_worker_locked(self) -> None:
        if self._state == MicState.ACTIVE and (
            self._capture_thread is None or not self._capture_thread.is_alive()
        ):
            self._state = MicState.ERROR if self._last_error else MicState.OFF
            self._capture_thread = None
            if not self._backend_reserved:
                self._owner_user_id = None

    def _get_status_locked(self) -> MicStatus:
        self._reconcile_worker_locked()
        return MicStatus(
            state=self._state,
            active=(self._state == MicState.ACTIVE),
            device_id=self._device_id,
            sample_rate=self._sample_rate,
            channels=self._channels,
            generation_id=self._generation_id,
            backend_reserved=self._backend_reserved,
            owner_user_id=self._owner_user_id,
            buffered_chunks=len(self._chunks),
            buffered_bytes=self._buffered_bytes,
            overflow_chunks=self._overflow_chunks,
            overflow_bytes=self._overflow_bytes,
            last_error=self._last_error,
        )

    def get_status(self) -> MicStatus:
        with self._lock:
            return self._get_status_locked()

    def _check_ownership_locked(self, actor_user_id: Optional[str], actor_is_admin: bool) -> None:
        if (
            actor_user_id is not None
            and self._owner_user_id is not None
            and self._owner_user_id != actor_user_id
            and not actor_is_admin
        ):
            raise PermissionError(f"Microphone is owned by user '{self._owner_user_id}'")

    def _close_stream_safely(self, stream: Optional[CaptureSessionHandle]) -> Optional[str]:
        if stream is None:
            return None
        try:
            stream.close()
            return None
        except Exception as exc:
            return f"Stream close failed: {exc}"

    def enable_microphone(
        self,
        explicit_user_enable: bool,
        device_id: int = 0,
        sample_rate: int = 16000,
        channels: int = 1,
        owner_user_id: Optional[str] = None,
        actor_is_admin: bool = False,
        max_duration_s: float = 15.0,
        wait_timeout_s: float = 5.0,
    ) -> MicStatus:
        if not explicit_user_enable:
            raise PermissionError("Microphone cannot be enabled without explicit user permission")
        if sample_rate not in (8000, 16000, 24000, 44100, 48000) or channels not in (1, 2):
            raise ValueError(f"Unsupported audio format: {sample_rate} Hz, {channels} ch")

        deadline = time.perf_counter() + wait_timeout_s
        while True:
            need_shutdown = False
            wait_ev: Optional[threading.Event] = None
            with self._lock:
                self._reconcile_worker_locked()
                if self._state == MicState.ERROR and self._backend_reserved:
                    raise RuntimeError(
                        f"Previous microphone stream cleanup unresolved ({self._last_error or 'cleanup error'}); restart blocked"
                    )
                if self._state == MicState.STARTING:
                    self._check_ownership_locked(owner_user_id, actor_is_admin)
                    wait_ev = self._open_done_ev
                elif self._state == MicState.STOPPING or self._open_in_flight:
                    # Shutdown/cleanup is in flight: wait until backend is completely idle
                    wait_ev = self._backend_idle_ev
                elif self._state == MicState.ACTIVE:
                    self._check_ownership_locked(owner_user_id, actor_is_admin)
                    if self._device_id == device_id and self._sample_rate == sample_rate and self._channels == channels:
                        return self._get_status_locked()
                    need_shutdown = True
                else:
                    # Atomic reservation: OFF/ERROR -> STARTING; exclusive backend lock held until release
                    self._generation_id += 1
                    my_gen = self._generation_id
                    self._state = MicState.STARTING
                    self._open_in_flight = True
                    self._open_done_ev = threading.Event()
                    self._backend_reserved = True
                    self._backend_idle_ev = threading.Event()
                    self._device_id = device_id
                    self._sample_rate = sample_rate
                    self._channels = channels
                    self._owner_user_id = owner_user_id
                    self._last_error = None
                    self._chunks.clear()
                    self._buffered_bytes = 0
                    self._overflow_chunks = 0
                    self._overflow_bytes = 0
                    self._stop_ev.clear()
                    break

            if wait_ev is not None:
                rem = max(0.05, deadline - time.perf_counter())
                if not wait_ev.wait(timeout=rem):
                    raise RuntimeError("Microphone backend is busy with an in-progress open or shutdown")
                with self._lock:
                    if self._state == MicState.ACTIVE and (
                        owner_user_id is None or self._owner_user_id == owner_user_id or actor_is_admin
                    ):
                        if self._device_id == device_id and self._sample_rate == sample_rate and self._channels == channels:
                            return self._get_status_locked()
                continue

            if need_shutdown:
                self.immediate_shutdown(actor_user_id=owner_user_id, actor_is_admin=actor_is_admin)

        # Blocking device enumeration and stream opening OUTSIDE self._lock
        stream: Optional[CaptureSessionHandle] = None
        try:
            devices = self._backend.list_devices()
            if not devices or device_id < 0 or device_id >= len(devices):
                err = (
                    "No microphone capture device available"
                    if not devices
                    else f"Invalid microphone device_id={device_id}"
                )
                raise RuntimeError(err)
            stream = self._backend.open_stream(device_id, sample_rate, channels)
        except Exception as exc:
            with self._lock:
                self._open_in_flight = False
                self._open_done_ev.set()
                self._state = MicState.ERROR
                self._last_error = str(exc)
                self._owner_user_id = None
                self._stream = None
                self._backend_reserved = False
                self._backend_idle_ev.set()
            raise

        # Post-open check: was this generation cancelled while open_stream() was blocked?
        with self._lock:
            self._open_in_flight = False
            cancelled = self._generation_id != my_gen or self._state != MicState.STARTING or self._stop_ev.is_set()
            if not cancelled:
                self._stream = stream
                self._state = MicState.ACTIVE
                t = threading.Thread(
                    target=self._capture_loop,
                    args=(stream, max(0.5, min(30.0, max_duration_s)), my_gen),
                    daemon=True,
                    name=f"MicCapture-g{my_gen}",
                )
                self._capture_thread = t
                t.start()
                self._open_done_ev.set()
                return self._get_status_locked()

        # Cancelled during open_stream(): close stream outside lock BEFORE releasing backend reservation
        close_err = self._close_stream_safely(stream)
        with self._lock:
            if close_err:
                self._state = MicState.ERROR
                self._last_error = close_err
                self._stream = stream
                self._owner_user_id = None
                # Keep _backend_reserved=True so restart is blocked while cleanup is unresolved
                self._open_done_ev.set()
                self._backend_idle_ev.set()
                return self._get_status_locked()
            elif self._state == MicState.STOPPING:
                self._state = MicState.OFF
                self._last_error = None
            self._owner_user_id = None
            self._stream = None
            self._backend_reserved = False
            self._open_done_ev.set()
            self._backend_idle_ev.set()
            return self._get_status_locked()

    def _capture_loop(self, stream: CaptureSessionHandle, max_duration_s: float, my_gen: int) -> None:
        deadline = time.perf_counter() + max_duration_s
        err_msg: Optional[str] = None
        try:
            while not self._stop_ev.is_set() and time.perf_counter() < deadline:
                with self._lock:
                    if self._generation_id != my_gen or self._state != MicState.ACTIVE:
                        break
                data = stream.read_chunk(0.05)
                if data:
                    with self._lock:
                        if self._generation_id != my_gen or self._state != MicState.ACTIVE:
                            break
                        while len(self._chunks) >= self._max_chunks or (
                            self._buffered_bytes + len(data) > self._max_bytes and self._chunks
                        ):
                            old = self._chunks.popleft()
                            self._buffered_bytes -= len(old)
                            self._overflow_chunks += 1
                            self._overflow_bytes += len(old)
                        self._chunks.append(data)
                        self._buffered_bytes += len(data)
        except Exception as exc:
            err_msg = str(exc)
        finally:
            close_err = self._close_stream_safely(stream)
            if close_err and not err_msg:
                err_msg = close_err
            with self._lock:
                if self._generation_id == my_gen:
                    if err_msg:
                        self._last_error = err_msg
                        self._state = MicState.ERROR
                    elif self._state == MicState.ACTIVE:
                        self._state = MicState.OFF
                    if close_err:
                        # Unresolved stream cleanup: keep reservation & stream handle to block restart
                        self._state = MicState.ERROR
                        self._last_error = close_err
                    else:
                        if self._stream is stream:
                            self._stream = None
                        if self._state != MicState.STOPPING:
                            self._owner_user_id = None
                            self._backend_reserved = False
                            self._backend_idle_ev.set()

    def drain_pcm(self, actor_user_id: Optional[str] = None, actor_is_admin: bool = False) -> bytes:
        with self._lock:
            self._check_ownership_locked(actor_user_id, actor_is_admin)
            out = b"".join(self._chunks)
            self._chunks.clear()
            self._buffered_bytes = 0
            return out

    def immediate_shutdown(
        self,
        actor_user_id: Optional[str] = None,
        actor_is_admin: bool = False,
        timeout_s: float = 2.0,
    ) -> MicStatus:
        wait_open_ev: Optional[threading.Event] = None
        with self._lock:
            self._reconcile_worker_locked()
            if self._state in (MicState.STARTING, MicState.ACTIVE, MicState.STOPPING) or self._backend_reserved:
                self._check_ownership_locked(actor_user_id, actor_is_admin)

            if (
                self._state == MicState.OFF
                and not self._backend_reserved
                and self._capture_thread is None
                and self._stream is None
            ):
                self._chunks.clear()
                self._buffered_bytes = 0
                self._owner_user_id = None
                return self._get_status_locked()

            was_starting = self._state == MicState.STARTING or (self._backend_reserved and self._stream is None)
            self._generation_id += 1
            self._state = MicState.STOPPING
            self._stop_ev.set()
            t = self._capture_thread
            stream = self._stream
            if was_starting:
                wait_open_ev = self._backend_idle_ev

        # If an open_stream() call is still blocked in another thread, wait for it to return & clean up
        if wait_open_ev is not None:
            if not wait_open_ev.wait(timeout=timeout_s):
                with self._lock:
                    self._last_error = "Microphone shutdown waiting on blocked backend open; not restart-ready"
                    return self._get_status_locked()
            return self.get_status()

        close_err = self._close_stream_safely(stream)
        if t is not None and t.is_alive():
            t.join(timeout=timeout_s)

        with self._lock:
            self._chunks.clear()
            self._buffered_bytes = 0
            if t is not None and t.is_alive():
                self._state = MicState.ERROR
                self._last_error = close_err or "Microphone capture thread failed to stop"
                # Keep backend reserved while orphan thread is still alive
                return self._get_status_locked()
            if close_err:
                self._capture_thread = None
                self._owner_user_id = None
                self._state = MicState.ERROR
                self._last_error = close_err
                # Keep _backend_reserved=True and _stream so unresolved cleanup blocks restart
                self._backend_idle_ev.set()
                return self._get_status_locked()

            self._capture_thread = None
            self._stream = None
            self._owner_user_id = None
            self._state = MicState.OFF
            self._last_error = None
            self._backend_reserved = False
            self._backend_idle_ev.set()
            return self._get_status_locked()


@dataclass(frozen=True)
class PlaybackResult:
    status: str  # played | interrupted | device_unavailable | error
    device_id: int
    device_name: str
    duration_s: float
    generation_id: int
    error: Optional[str] = None


class AudioPlaybackService:
    """Real Windows winmm waveOut playback with device selection, bounded state & immediate stop."""

    def __init__(self, device_id: int = 0) -> None:
        self._lock = threading.RLock()
        self._hwo_lock = threading.Lock()
        self._device_id = device_id
        self._state = PlaybackState.IDLE
        self._generation_id = 0
        self._active_hwo: Optional[ctypes.c_void_p] = None
        self._stop_ev = threading.Event()

    @property
    def state(self) -> PlaybackState:
        with self._lock:
            return self._state

    @property
    def generation_id(self) -> int:
        with self._lock:
            return self._generation_id

    def stop_playback(self) -> bool:
        with self._lock:
            self._generation_id += 1
            self._stop_ev.set()
            was_playing = self._state == PlaybackState.PLAYING
            if was_playing:
                self._state = PlaybackState.STOPPING
        with self._hwo_lock:
            hwo = self._active_hwo
            if hwo is not None and hwo.value:
                try:
                    winmm.waveOutReset(hwo)
                except Exception:
                    pass
        return was_playing

    def play_wav(
        self,
        wav_path: str,
        device_id: Optional[int] = None,
        expected_generation: Optional[int] = None,
        max_duration_s: float = 30.0,
    ) -> PlaybackResult:
        dev_id = self._device_id if device_id is None else device_id
        devices = list_playback_devices()
        if not devices or dev_id < 0 or dev_id >= len(devices):
            with self._lock:
                self._state = PlaybackState.ERROR
            return PlaybackResult(
                status="device_unavailable",
                device_id=dev_id,
                device_name="none",
                duration_s=0.0,
                generation_id=self.generation_id,
                error="No playback audio device available" if not devices else f"Invalid playback device_id={dev_id}",
            )

        if not os.path.isfile(wav_path):
            return PlaybackResult(
                status="error",
                device_id=dev_id,
                device_name=devices[dev_id].name,
                duration_s=0.0,
                generation_id=self.generation_id,
                error=f"WAV file not found: {wav_path}",
            )

        with wave.open(wav_path, "rb") as wf:
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            pcm_data = wf.readframes(wf.getnframes())

        if not pcm_data:
            return PlaybackResult("error", dev_id, devices[dev_id].name, 0.0, self.generation_id, "Empty WAV")

        with self._lock:
            if expected_generation is not None and expected_generation != self._generation_id:
                return PlaybackResult("interrupted", dev_id, devices[dev_id].name, 0.0, self._generation_id)
            self._stop_ev.clear()
            my_gen = self._generation_id
            wfx = WAVEFORMATEX(
                wFormatTag=WAVE_FORMAT_PCM,
                nChannels=channels,
                nSamplesPerSec=framerate,
                nAvgBytesPerSec=framerate * channels * sampwidth,
                nBlockAlign=channels * sampwidth,
                wBitsPerSample=sampwidth * 8,
                cbSize=0,
            )
            hwo = ctypes.c_void_p()
            rc = winmm.waveOutOpen(ctypes.byref(hwo), dev_id, ctypes.byref(wfx), 0, 0, CALLBACK_NULL)
            if rc != MMSYSERR_NOERROR:
                self._state = PlaybackState.ERROR
                return PlaybackResult(
                    status="error",
                    device_id=dev_id,
                    device_name=devices[dev_id].name,
                    duration_s=0.0,
                    generation_id=my_gen,
                    error=f"waveOutOpen failed with code {rc}",
                )
            self._active_hwo = hwo
            self._state = PlaybackState.PLAYING

        t0 = time.perf_counter()
        buf = ctypes.create_string_buffer(pcm_data, len(pcm_data))
        hdr = WAVEHDR(lpData=ctypes.cast(buf, ctypes.c_char_p), dwBufferLength=len(pcm_data))
        interrupted = False
        try:
            rc_prep = winmm.waveOutPrepareHeader(hwo, ctypes.byref(hdr), ctypes.sizeof(hdr))
            if rc_prep != MMSYSERR_NOERROR:
                raise RuntimeError(f"waveOutPrepareHeader failed: {rc_prep}")
            rc_write = winmm.waveOutWrite(hwo, ctypes.byref(hdr), ctypes.sizeof(hdr))
            if rc_write != MMSYSERR_NOERROR:
                raise RuntimeError(f"waveOutWrite failed: {rc_write}")

            deadline = time.perf_counter() + max_duration_s
            while not (hdr.dwFlags & WHDR_DONE):
                if self._stop_ev.is_set() or self.generation_id != my_gen:
                    interrupted = True
                    winmm.waveOutReset(hwo)
                    break
                if time.perf_counter() >= deadline:
                    interrupted = True
                    winmm.waveOutReset(hwo)
                    break
                time.sleep(0.01)
        except Exception as exc:
            with self._lock:
                self._state = PlaybackState.ERROR
                self._active_hwo = None
            try:
                winmm.waveOutReset(hwo)
                winmm.waveOutUnprepareHeader(hwo, ctypes.byref(hdr), ctypes.sizeof(hdr))
                winmm.waveOutClose(hwo)
            except Exception:
                pass
            return PlaybackResult("error", dev_id, devices[dev_id].name, round(time.perf_counter() - t0, 3), my_gen, str(exc))

        with self._hwo_lock:
            self._active_hwo = None
            try:
                winmm.waveOutUnprepareHeader(hwo, ctypes.byref(hdr), ctypes.sizeof(hdr))
                winmm.waveOutClose(hwo)
            except Exception:
                pass

        with self._lock:
            self._state = PlaybackState.INTERRUPTED if interrupted else PlaybackState.IDLE

        return PlaybackResult(
            status="interrupted" if interrupted else "played",
            device_id=dev_id,
            device_name=devices[dev_id].name,
            duration_s=round(time.perf_counter() - t0, 3),
            generation_id=my_gen,
        )
