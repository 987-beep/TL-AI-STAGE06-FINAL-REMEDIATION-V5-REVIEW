"""Real CameraService with persistent capture worker, stderr drain, EOF monitoring & verified shutdown."""

from __future__ import annotations

import base64
import collections
import json
import os
import subprocess
import threading
import time
from dataclasses import dataclass
from enum import Enum
from typing import Deque, List, Optional, Tuple

from src.config.runtime_paths import get_runtime_paths


class CameraState(str, Enum):
    OFF = "OFF"
    STARTING = "STARTING"
    ACTIVE = "ACTIVE"
    STOPPING = "STOPPING"
    ERROR = "ERROR"


@dataclass(frozen=True)
class CapturedFrame:
    seq: int
    timestamp: float
    shape: Tuple[int, int, int]
    jpeg_bytes: bytes


@dataclass(frozen=True)
class CameraStatus:
    state: CameraState
    active: bool
    camera_index: int
    width: int
    height: int
    target_fps: float
    frames_captured: int = 0
    dropped_frames: int = 0
    worker_pid: Optional[int] = None
    owner_user_id: Optional[str] = None
    last_frame_ts: Optional[float] = None
    last_error: Optional[str] = None


_CAM_DISCOVER_CODE = r"""
import json, cv2
found = []
for idx in range(4):
    cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
    if not cap.isOpened():
        cap.release()
        cap = cv2.VideoCapture(idx)
    if cap.isOpened():
        found.append(idx)
    cap.release()
print(json.dumps({"cameras": found}))
"""

_PERSISTENT_CAM_WORKER = r"""
import base64, json, os, sys, threading, time
import cv2

idx = int(sys.argv[1])
req_w = int(sys.argv[2])
req_h = int(sys.argv[3])
fps = float(sys.argv[4])
interval = 1.0 / max(0.5, min(15.0, fps))

stop_ev = threading.Event()

def _stdin_watch():
    try:
        for line in sys.stdin:
            if line.strip().upper() == "STOP":
                stop_ev.set()
                break
    except Exception:
        pass
    stop_ev.set()

t = threading.Thread(target=_stdin_watch, daemon=True)
t.start()

cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
if not cap.isOpened():
    cap.release()
    cap = cv2.VideoCapture(idx)

if not cap.isOpened():
    print(json.dumps({"event": "error", "error": f"Camera index {idx} unavailable or busy"}), flush=True)
    sys.exit(2)

cap.set(cv2.CAP_PROP_FRAME_WIDTH, req_w)
cap.set(cv2.CAP_PROP_FRAME_HEIGHT, req_h)

ok, frame = cap.read()
if not ok or frame is None:
    cap.release()
    print(json.dumps({"event": "error", "error": f"Camera index {idx} opened but failed initial frame read"}), flush=True)
    sys.exit(3)

h, w = frame.shape[:2]
print(json.dumps({"event": "ready", "pid": os.getpid(), "width": int(w), "height": int(h)}), flush=True)

seq = 0
consecutive_failures = 0
try:
    while not stop_ev.is_set():
        loop_t0 = time.perf_counter()
        if seq > 0:
            ok, frame = cap.read()
        if not ok or frame is None:
            consecutive_failures += 1
            if consecutive_failures >= 5:
                print(json.dumps({"event": "error", "error": f"Camera index {idx} disconnected or read failed repeatedly"}), flush=True)
                break
            time.sleep(0.05)
            continue
        consecutive_failures = 0
        seq += 1
        enc_ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        if enc_ok:
            payload = base64.b64encode(buf.tobytes()).decode("ascii")
            print(json.dumps({
                "event": "frame",
                "seq": seq,
                "ts": time.time(),
                "shape": [int(v) for v in frame.shape],
                "jpeg_b64": payload,
            }), flush=True)
        elapsed = time.perf_counter() - loop_t0
        remain = interval - elapsed
        if remain > 0:
            stop_ev.wait(remain)
finally:
    cap.release()
    print(json.dumps({"event": "stopped", "pid": os.getpid()}), flush=True)
"""


class CameraService:
    """Concurrency-safe persistent camera manager (OFF by default; truthful worker-exit monitoring)."""

    def __init__(self, worker_python: Optional[str] = None, max_queue_size: int = 2) -> None:
        self.worker_python = worker_python or get_runtime_paths().get("vision_python")
        self._lock = threading.RLock()
        self._state: CameraState = CameraState.OFF
        self._camera_index: int = 0
        self._width: int = 640
        self._height: int = 480
        self._target_fps: float = 2.0
        self._owner_user_id: Optional[str] = None
        self._last_error: Optional[str] = None
        self._frames_captured: int = 0
        self._dropped_frames: int = 0
        self._last_frame_ts: Optional[float] = None
        self._max_queue_size = max(1, max_queue_size)
        self._frame_queue: Deque[CapturedFrame] = collections.deque(maxlen=self._max_queue_size)
        self._stderr_tail: Deque[str] = collections.deque(maxlen=20)
        self._proc: Optional[subprocess.Popen[str]] = None
        self._reader_thread: Optional[threading.Thread] = None
        self._stderr_thread: Optional[threading.Thread] = None
        self._ready_event = threading.Event()

    def _reconcile_worker_liveness_locked(self) -> None:
        """Never report ACTIVE when the worker process has died."""
        if self._state in (CameraState.ACTIVE, CameraState.STARTING):
            if self._proc is None or self._proc.poll() is not None:
                rc = self._proc.poll() if self._proc is not None else None
                tail = " | ".join(self._stderr_tail).strip()
                if not self._last_error:
                    self._last_error = tail or f"Camera worker exited unexpectedly (code={rc})"
                self._state = CameraState.ERROR
                self._frame_queue.clear()
                self._cleanup_dead_worker_locked()

    @property
    def is_active(self) -> bool:
        with self._lock:
            self._reconcile_worker_liveness_locked()
            return self._state == CameraState.ACTIVE

    @property
    def state(self) -> CameraState:
        with self._lock:
            self._reconcile_worker_liveness_locked()
            return self._state

    def get_status(self) -> CameraStatus:
        with self._lock:
            self._reconcile_worker_liveness_locked()
            pid = self._proc.pid if (self._proc is not None and self._proc.poll() is None) else None
            return CameraStatus(
                state=self._state,
                active=(self._state == CameraState.ACTIVE),
                camera_index=self._camera_index,
                width=self._width,
                height=self._height,
                target_fps=self._target_fps,
                frames_captured=self._frames_captured,
                dropped_frames=self._dropped_frames,
                worker_pid=pid,
                owner_user_id=self._owner_user_id,
                last_frame_ts=self._last_frame_ts,
                last_error=self._last_error,
            )

    def discover_cameras(self) -> List[int]:
        if not os.path.isfile(self.worker_python):
            raise FileNotFoundError(f"Configured vision_python missing: {self.worker_python}")
        p = subprocess.run(
            [self.worker_python, "-c", _CAM_DISCOVER_CODE],
            capture_output=True,
            text=True,
            timeout=15.0,
        )
        if p.returncode != 0 or not p.stdout.strip():
            return []
        return list(json.loads(p.stdout.strip().splitlines()[-1]).get("cameras", []))

    def _stderr_drain_loop(self, proc: subprocess.Popen[str]) -> None:
        if proc.stderr is None:
            return
        try:
            for line in proc.stderr:
                txt = line.strip()
                if txt:
                    with self._lock:
                        if self._proc is proc:
                            self._stderr_tail.append(txt[:200])
        except Exception:
            pass

    def _reader_loop(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stdout is not None
        saw_stopped = False
        try:
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue
                ev = msg.get("event")
                if ev == "ready":
                    with self._lock:
                        if self._proc is proc and self._state == CameraState.STARTING:
                            self._width = int(msg.get("width", self._width))
                            self._height = int(msg.get("height", self._height))
                            self._state = CameraState.ACTIVE
                            self._last_error = None
                    self._ready_event.set()
                elif ev == "frame":
                    try:
                        jpg = base64.b64decode(msg["jpeg_b64"])
                        shp = tuple(int(v) for v in msg["shape"])
                        cf = CapturedFrame(
                            seq=int(msg["seq"]),
                            timestamp=float(msg["ts"]),
                            shape=(shp[0], shp[1], shp[2] if len(shp) > 2 else 3),
                            jpeg_bytes=jpg,
                        )
                    except Exception:
                        continue
                    with self._lock:
                        if self._proc is proc and self._state in (CameraState.ACTIVE, CameraState.STARTING):
                            if len(self._frame_queue) >= self._max_queue_size:
                                self._dropped_frames += 1
                            self._frame_queue.append(cf)
                            self._frames_captured += 1
                            self._last_frame_ts = cf.timestamp
                elif ev == "error":
                    with self._lock:
                        if self._proc is proc:
                            self._last_error = str(msg.get("error", "Camera worker error"))
                            if self._state != CameraState.STOPPING:
                                self._state = CameraState.ERROR
                            self._frame_queue.clear()
                    self._ready_event.set()
                elif ev == "stopped":
                    saw_stopped = True
                    break
        finally:
            with self._lock:
                if self._proc is proc and self._state in (CameraState.ACTIVE, CameraState.STARTING):
                    if not saw_stopped or self._state == CameraState.STARTING:
                        tail = " | ".join(self._stderr_tail).strip()
                        if not self._last_error:
                            self._last_error = tail or "Camera worker terminated unexpectedly (EOF)"
                        self._state = CameraState.ERROR
                    else:
                        self._state = CameraState.OFF
                    self._frame_queue.clear()
            self._ready_event.set()

    def enable_camera(
        self,
        explicit_user_enable: bool,
        camera_index: int = 0,
        width: int = 640,
        height: int = 480,
        target_fps: float = 2.0,
        owner_user_id: Optional[str] = None,
        startup_timeout_s: float = 10.0,
    ) -> CameraStatus:
        if not explicit_user_enable:
            raise PermissionError("Camera cannot be enabled without explicit user activation")
        if not os.path.isfile(self.worker_python):
            raise FileNotFoundError(f"Configured vision_python missing: {self.worker_python}")

        while True:
            need_shutdown = False
            wait_ready = False
            with self._lock:
                self._reconcile_worker_liveness_locked()
                if self._state == CameraState.STARTING:
                    if self._owner_user_id and owner_user_id and self._owner_user_id != owner_user_id:
                        raise PermissionError(f"Camera is currently starting under user '{self._owner_user_id}'")
                    wait_ready = True
                elif self._state == CameraState.ACTIVE and self._proc is not None and self._proc.poll() is None:
                    if self._owner_user_id and owner_user_id and self._owner_user_id != owner_user_id:
                        raise PermissionError(f"Camera is currently active under user '{self._owner_user_id}'")
                    if self._camera_index == camera_index:
                        return self.get_status()
                    need_shutdown = True
                elif self._proc is not None:
                    need_shutdown = True
                else:
                    break

            if wait_ready:
                self._ready_event.wait(timeout=startup_timeout_s)
                continue
            if need_shutdown:
                self.immediate_shutdown()

        with self._lock:
            self._state = CameraState.STARTING
            self._camera_index = camera_index
            self._width = width
            self._height = height
            self._target_fps = max(0.5, min(10.0, target_fps))
            self._owner_user_id = owner_user_id
            self._last_error = None
            self._frames_captured = 0
            self._dropped_frames = 0
            self._last_frame_ts = None
            self._frame_queue.clear()
            self._stderr_tail.clear()
            self._ready_event.clear()

            proc = subprocess.Popen(
                [
                    self.worker_python,
                    "-c",
                    _PERSISTENT_CAM_WORKER,
                    str(self._camera_index),
                    str(self._width),
                    str(self._height),
                    str(self._target_fps),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            self._proc = proc
            t_out = threading.Thread(target=self._reader_loop, args=(proc,), daemon=True, name="CameraReader")
            t_err = threading.Thread(target=self._stderr_drain_loop, args=(proc,), daemon=True, name="CameraStderr")
            self._reader_thread = t_out
            self._stderr_thread = t_err
            t_out.start()
            t_err.start()

        if not self._ready_event.wait(timeout=startup_timeout_s):
            self.immediate_shutdown()
            with self._lock:
                self._state = CameraState.ERROR
                self._last_error = f"Camera index {camera_index} startup timed out after {startup_timeout_s}s"
            return self.get_status()

        with self._lock:
            self._reconcile_worker_liveness_locked()
            return self.get_status()

    def _cleanup_dead_worker_locked(self) -> None:
        proc = self._proc
        if proc is not None:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
            self._proc = None
        self._reader_thread = None
        self._stderr_thread = None

    def get_latest_frame(self, authorized: bool = True, max_wait_s: float = 1.5) -> Optional[CapturedFrame]:
        if not authorized:
            raise PermissionError("Unauthorized frame access")
        deadline = time.perf_counter() + max_wait_s
        while True:
            with self._lock:
                self._reconcile_worker_liveness_locked()
                if self._state != CameraState.ACTIVE:
                    raise PermissionError("Camera is OFF or unavailable; cannot access frames")
                if self._frame_queue:
                    return self._frame_queue[-1]
            if time.perf_counter() >= deadline:
                return None
            time.sleep(0.03)

    def capture_frame(self, out_path: str, authorized: bool = True, max_wait_s: float = 2.0) -> bool:
        if not authorized:
            raise PermissionError("Unauthorized frame capture")
        with self._lock:
            self._reconcile_worker_liveness_locked()
            if self._state != CameraState.ACTIVE:
                if self._state == CameraState.ERROR:
                    return False
                raise PermissionError("Camera is OFF; enable explicitly before capturing frames")
        frame = self.get_latest_frame(authorized=True, max_wait_s=max_wait_s)
        if frame is None:
            with self._lock:
                if not self._last_error:
                    self._last_error = "Timed out waiting for frame from camera worker"
            return False
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, "wb") as f:
            f.write(frame.jpeg_bytes)
        return True

    def immediate_shutdown(
        self,
        actor_user_id: Optional[str] = None,
        actor_is_admin: bool = False,
        timeout_s: float = 3.0,
    ) -> CameraStatus:
        with self._lock:
            if (
                actor_user_id is not None
                and self._state in (CameraState.ACTIVE, CameraState.STARTING)
                and self._owner_user_id is not None
                and self._owner_user_id != actor_user_id
                and not actor_is_admin
            ):
                raise PermissionError(f"Only camera owner '{self._owner_user_id}' or admin can shut down active camera")

            if self._state == CameraState.OFF and self._proc is None:
                self._frame_queue.clear()
                self._owner_user_id = None
                return self.get_status()
            self._state = CameraState.STOPPING
            proc = self._proc
            reader = self._reader_thread
            err_t = self._stderr_thread
            self._frame_queue.clear()

        if proc is not None:
            try:
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.write("STOP\n")
                    proc.stdin.flush()
                    proc.stdin.close()
            except Exception:
                pass

            try:
                proc.wait(timeout=max(0.5, timeout_s * 0.5))
            except subprocess.TimeoutExpired:
                try:
                    proc.terminate()
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    try:
                        proc.kill()
                        proc.wait(timeout=1.0)
                    except Exception:
                        pass

        if reader is not None and reader.is_alive():
            reader.join(timeout=1.5)
        if err_t is not None and err_t.is_alive():
            err_t.join(timeout=0.5)

        with self._lock:
            worker_still_running = proc is not None and proc.poll() is None
            thread_still_alive = reader is not None and reader.is_alive()
            if worker_still_running or thread_still_alive:
                self._state = CameraState.ERROR
                self._last_error = "Emergency shutdown failed: camera worker still active"
                return self.get_status()

            self._cleanup_dead_worker_locked()
            self._frame_queue.clear()
            self._owner_user_id = None
            self._state = CameraState.OFF
            self._last_error = None
            return self.get_status()
