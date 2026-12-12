# TL AI SYSTEM — Stage 06 Vision Architecture

**Workspace:** `A:\KAATYA TL BROS\TL AI SYSTEM\TL_AI_PRODUCTION`  
**Stage:** 06 — Final Remediation

## 1. Persistent CameraService (`src/vision/camera.py`)

- **Lifecycle States (`CameraState`):** `OFF` (startup default), `STARTING`, `ACTIVE`, `STOPPING`, `ERROR`.
- **Persistent Capture Worker:** Spawns a single managed `_PERSISTENT_CAM_WORKER` in `_stage03d\python_env` opening `cv2.VideoCapture(idx, cv2.CAP_DSHOW)` (with fallback to `cv2.CAP_ANY`).
- **Bounded Queue:** `collections.deque(maxlen=2)` keeps only the freshest JPEG frames in memory and counts `dropped_frames` rather than accumulating unbounded frames or writing raw footage to disk.
- **Concurrency & Ownership:** Re-entrant `RLock` prevents competing workers; `api.py` binds `owner_user_id=principal.user_id` so non-owners cannot hijack or shut down another user's active camera (admins may override).
- **Verified `immediate_shutdown()`:** Sets `STOPPING`, sends `STOP` to worker `stdin`, waits/terminates/kills within bounded timeout, joins reader thread, clears pending frames, and verifies `proc.poll() is not None` before setting `CameraState.OFF`. Reports `CameraState.ERROR` if termination cannot be confirmed.

## 2. Multi-Person Perception (`src/vision/pipeline.py`)

1. **YuNet (`face_detection_yunet_2023mar.onnx`)**: Detects faces; enforces `quality_ok = (min(w, h) >= 32.0 and not low_light)` (`mean_luma < 65.0`).
2. **Ephemeral Tracking (`FaceTrackingService`)**: Maintains temporary `track_N` IDs via bbox IoU (`0.30`) with a `max_missed_frames=3` reacquisition window. Track IDs never grant permanent identity.
3. **SFace (`face_recognition_sface_2021dec.onnx`)**: Cosine similarity against consented templates in `BiometricVault(modality="face")` (`matched >= 0.45` and `quality_ok`, `uncertain >= 0.363`, else `unknown`).
4. **MediaPipe (`face_landmarker.task`)**: 478 landmarks + non-diagnostic cues (`visible_smile_cue`, `eye_closure_cue`, `brow_raise_cue`).
