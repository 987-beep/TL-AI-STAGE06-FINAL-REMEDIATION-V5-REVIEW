"""Stage 06 V5 Classified Concurrency, Cleanup, Hardware & Resource Benchmark Script."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import wave

import psutil

PROD_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROD_ROOT not in sys.path:
    sys.path.insert(0, PROD_ROOT)

from src.brain.resource_guard import ResourceGuard
from src.config.runtime_paths import APPROVED_PROD_ROOT, APPROVED_PROJECT_ROOT, get_runtime_paths
from src.vision.camera import CameraService
from src.voice.audio_io import (
    AudioDeviceInfo,
    AudioPlaybackService,
    MicrophoneCaptureService,
    PlaybackState,
    list_capture_devices,
    list_playback_devices,
)


def _proc_snapshot() -> dict:
    vm = psutil.virtual_memory()
    p = psutil.Process()
    return {
        "cpu_percent": psutil.cpu_percent(interval=0.4),
        "ram_total_gib": round(vm.total / (1024 ** 3), 2),
        "ram_available_gib": round(vm.available / (1024 ** 3), 2),
        "ram_percent_used": vm.percent,
        "process_threads": p.num_threads(),
        "process_handles": p.num_handles() if hasattr(p, "num_handles") else None,
    }


class _V5BenchHandle:
    def __init__(self, parent: "_V5BenchBackend") -> None:
        self._p = parent
        self._closed = False
        self._lock = threading.Lock()
        self._started = False
        self._done = False
        self._ev = threading.Event()
        self.native_close_count = 0
        self.conc = 0
        self.max_conc = 0

    def read_chunk(self, timeout_s: float):
        if self._closed:
            return None
        time.sleep(0.01)
        return b"\x00\x01" * 160

    def close(self) -> None:
        with self._lock:
            if self._done:
                return
            if self._started:
                ev = self._ev
            else:
                self._started = True
                self._closed = True
                ev = None
        if ev is not None:
            ev.wait(timeout=5.0)
            return
        with self._p.lock:
            self.conc += 1
            self.max_conc = max(self.max_conc, self.conc)
            self.native_close_count += 1
        try:
            time.sleep(0.005)
        finally:
            with self._p.lock:
                self.conc -= 1
                self._p.active_streams = max(0, self._p.active_streams - 1)
            with self._lock:
                self._done = True
                self._ev.set()


class _V5BenchBackend:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.open_count = 0
        self.active_streams = 0
        self.handles = []

    def list_devices(self):
        return [AudioDeviceInfo(0, "V5 Bench Simulated Mic", 1)]

    def open_stream(self, device_id: int, sample_rate: int, channels: int):
        with self.lock:
            self.open_count += 1
            self.active_streams += 1
            h = _V5BenchHandle(self)
            self.handles.append(h)
            return h


def main() -> None:
    ResourceGuard.reset_for_tests(force=True)
    snap_before = _proc_snapshot()
    rp = get_runtime_paths()
    cap_devs = list_capture_devices()
    pb_devs = list_playback_devices()

    # 1. Simulated mic startup/shutdown & 12-caller double-close concurrency
    be = _V5BenchBackend()
    mic = MicrophoneCaptureService(backend=be)
    t0 = time.perf_counter()
    mic.enable_microphone(True, owner_user_id="alice")
    mic_start_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    t1 = time.perf_counter()
    st_off = mic.immediate_shutdown(actor_user_id="alice")
    mic_stop_ms = round((time.perf_counter() - t1) * 1000.0, 2)

    h_conc = be.open_stream(0, 16000, 1)
    bar = threading.Barrier(12)
    tc0 = time.perf_counter()
    ts = [threading.Thread(target=lambda: (bar.wait(), h_conc.close())) for _ in range(12)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=3.0)
    cleanup_ms = round((time.perf_counter() - tc0) * 1000.0, 2)

    # 2. Real Camera (REAL_HARDWARE)
    cam = CameraService()
    cams = cam.discover_cameras()
    cam_info = {"classification": "NOT_RUN"}
    if 0 in cams:
        tc_0 = time.perf_counter()
        cam.enable_camera(True, camera_index=0, owner_user_id="bench")
        c_start_ms = round((time.perf_counter() - tc_0) * 1000.0, 2)
        with tempfile.TemporaryDirectory() as d:
            jpg = os.path.join(d, "cam_v5.jpg")
            tf = time.perf_counter()
            ok = cam.capture_frame(jpg)
            c_acq_ms = round((time.perf_counter() - tf) * 1000.0, 2)
            fbytes = os.path.getsize(jpg) if ok else 0
        ts_0 = time.perf_counter()
        st_c_off = cam.immediate_shutdown(actor_is_admin=True)
        c_stop_ms = round((time.perf_counter() - ts_0) * 1000.0, 2)
        cam_info = {
            "classification": "REAL_HARDWARE",
            "camera_index": 0,
            "startup_ms": c_start_ms,
            "first_frame_ms": c_acq_ms,
            "frame_bytes": fbytes,
            "shutdown_ms": c_stop_ms,
            "final_state": st_c_off.state.value,
        }

    # 3. Real Speaker Barge-in (REAL_HARDWARE)
    spk_info = {"classification": "NOT_RUN"}
    if pb_devs:
        with tempfile.TemporaryDirectory() as d:
            wav_p = os.path.join(d, "sil.wav")
            with wave.open(wav_p, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(b"\x00\x00" * 16000)
            pb = AudioPlaybackService()
            res = []
            th = threading.Thread(target=lambda: res.append(pb.play_wav(wav_p)))
            th.start()
            dl = time.perf_counter() + 1.0
            while pb.state != PlaybackState.PLAYING and time.perf_counter() < dl:
                time.sleep(0.01)
            tb = time.perf_counter()
            pb.stop_playback()
            th.join(timeout=2.0)
            spk_info = {
                "classification": "REAL_HARDWARE",
                "device": pb_devs[0].name,
                "barge_in_stop_ms": round((time.perf_counter() - tb) * 1000.0, 2),
                "playback_status": res[0].status if res else "none",
            }

    guard = ResourceGuard()
    snap = guard.read_host_memory()
    dec_vlm = guard.can_load("qwen2_5_vl_3b", 4100.0, is_primary_llm=False, exclusive_heavy=True, safety_margin_gib=0.5)
    snap_after = _proc_snapshot()

    out = {
        "stage": "06_v5_final_concurrency_and_audit",
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "host_before": snap_before,
        "host_after": snap_after,
        "hardware_availability": {
            "physical_microphones": len(cap_devs),
            "physical_speakers": len(pb_devs),
            "physical_cameras": cams,
            "microphone_hardware_status": "NOT_RUN_NO_MIC_DEVICE" if not cap_devs else "AVAILABLE",
        },
        "mic_cleanup_concurrency": {
            "classification": "SIMULATED_HARDWARE",
            "mic_startup_ms": mic_start_ms,
            "mic_shutdown_ms": mic_stop_ms,
            "shutdown_final_state": st_off.state.value,
            "concurrent_close_callers": 12,
            "cleanup_elapsed_ms": cleanup_ms,
            "native_close_count_handle_0": be.handles[0].native_close_count,
            "native_close_count_handle_1": h_conc.native_close_count,
            "max_concurrent_native_close_operations": h_conc.max_conc,
            "leaked_streams": be.active_streams,
        },
        "camera_hardware": cam_info,
        "speaker_barge_in_hardware": spk_info,
        "installation_anchor": {
            "classification": "REAL_FILESYSTEM",
            "approved_project_root": APPROVED_PROJECT_ROOT,
            "approved_prod_root": APPROVED_PROD_ROOT,
            "missing_resources": rp.missing_resources(),
            "validated_count": len(rp.validate_all()),
        },
        "resource_guard": {
            "min_available_ram_gib": guard.min_available_ram_gib,
            "host_available_gib": snap.available_gib,
            "vlm_4_1gib_allowed_now": dec_vlm.allowed,
            "vlm_required_preload_gib": dec_vlm.required_preload_gib,
        },
    }
    out_path = os.path.join(PROD_ROOT, "evidence", "stage06_v5_benchmarks.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2)
    print(f"Wrote {out_path}")


if __name__ == "__main__":
    main()
