# TL AI SYSTEM — Stage 06 V3 Security Correction

**Workspace:** `A:\KAATYA TL BROS\TL AI SYSTEM\TL_AI_PRODUCTION`  
**Findings Addressed:** V3 Finding A (HIGH — Microphone startup race) & V3 Finding B (MEDIUM — Runtime project-root boundary)

## 1. Finding A — Atomic Microphone Startup (`src/voice/audio_io.py`)

- **Root Cause:** `MicrophoneCaptureService.enable_microphone()` previously called `list_devices()` and `open_stream()` before acquiring `self._lock` and lacked a `STARTING` reservation state or generation lifecycle token, allowing concurrent calls to open multiple streams/threads.
- **Fix:**
  - Added `MicState.STARTING` and `generation_id` lifecycle tokens to `MicrophoneCaptureService` and `MicStatus`.
  - `enable_microphone()` atomically reserves `OFF/ERROR -> STARTING` and increments `_generation_id` under `self._lock` **before** any blocking device/stream call.
  - Same-user concurrent calls during `STARTING` wait on `_startup_done_ev` outside `self._lock`; different-user calls are rejected with `PermissionError`.
  - Blocking `list_devices()` and `open_stream()` execute **outside** `self._lock`; post-open checks verify `_generation_id == my_gen` and `_stop_ev` is unset (closing any cancelled stream immediately).
  - `_capture_loop(..., my_gen)` checks `_generation_id == my_gen` on every iteration and exit, preventing stale workers from mutating newer sessions.
  - `immediate_shutdown()` increments `_generation_id`, transitions to `STOPPING`, and closes stream / joins thread outside `self._lock`.

## 2. Finding B — Immutable Runtime Workspace Boundary (`src/config/runtime_paths.py`, `config/runtime_paths.json`)

- **Root Cause:** `RuntimePathsConfig` previously trusted `project_root_relative_to_prod` from JSON and allowed `TL_AI_RUNTIME_PATHS_JSON` to load configs outside `TL_AI_PRODUCTION`.
- **Fix:**
  - Fixed `TRUSTED_PROD_ROOT` (`...\TL_AI_PRODUCTION`) and `IMMUTABLE_PROJECT_ROOT` (`A:\KAATYA TL BROS`) in `src/config/runtime_paths.py`, removing `project_root_relative_to_prod` from `config/runtime_paths.json` and rejecting any JSON key attempting to override `project_root`.
  - Confined `config_path` (including `TL_AI_RUNTIME_PATHS_JSON` overrides) strictly inside `TRUSTED_PROD_ROOT`.
  - Rejected absolute paths, drive-letter substitutions, UNC/network paths, `..` traversal escaping `IMMUTABLE_PROJECT_ROOT`, path-prefix confusion (`KAATYA TL BROS EVIL`), and Windows symlink/junction/reparse-point escapes (`FILE_ATTRIBUTE_REPARSE_POINT`).
  - Validated file vs directory type (`require_file`, `require_dir`) and failed closed on malformed JSON.
