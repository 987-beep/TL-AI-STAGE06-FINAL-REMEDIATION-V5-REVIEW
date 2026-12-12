# TL AI SYSTEM — Stage 06 V4 Security Correction

**Workspace:** `A:\KAATYA TL BROS\TL AI SYSTEM\TL_AI_PRODUCTION`  
**Findings Addressed:** V4 Finding A (HIGH — Microphone shutdown/startup race) & V4 Finding B (MEDIUM — Immutable installation-root boundary)

## 1. Finding A — Exclusive Microphone Backend Reservation (`src/voice/audio_io.py`)

- **Root Cause:** In V3, `immediate_shutdown()` returned `OFF` while a blocked `open_stream()` was still running, allowing a second caller to enter `open_stream()` concurrently.
- **State Machine & Exclusive Reservation:**
  - `MicState`: `OFF`, `STARTING`, `ACTIVE`, `STOPPING`, `ERROR`.
  - `_open_in_flight`, `_open_done_ev`, `_backend_reserved`, and `_backend_idle_ev` enforce that **at most one `open_stream()` and one active stream** can exist at any time.
  - `immediate_shutdown()` during `STARTING` transitions to `STOPPING` (never `OFF`) and waits on `_backend_idle_ev`. If `open_stream()` is still blocked past `timeout_s`, it stays `STOPPING` with `_backend_reserved=True` so no second startup can enter `open_stream()`.
  - When a cancelled `open_stream()` returns, its stream is closed immediately outside `self._lock` before `_backend_reserved` is cleared and `_backend_idle_ev` is set.
  - If `stream.close()` raises an exception, `MicState.ERROR` is recorded (never a false `OFF`).
  - **Limitation:** Python cannot forcibly terminate an arbitrary blocked native Win32 C call inside `winmm.waveInOpen` if the OS driver never returns; the service fails closed in `STOPPING` rather than permitting concurrent opens.

## 2. Finding B — Code-Anchored Installation Boundary (`src/config/runtime_paths.py`)

- **Root Cause:** V3 derived `TRUSTED_PROD_ROOT` and `IMMUTABLE_PROJECT_ROOT` from `__file__`, allowing a copied source tree to silently shift the boundary.
- **Fix:**
  - Defined explicit code-anchored constants `APPROVED_PROJECT_ROOT = os.path.realpath(r"A:\KAATYA TL BROS")` and `APPROVED_PROD_ROOT = os.path.realpath(r"A:\KAATYA TL BROS\TL AI SYSTEM\TL_AI_PRODUCTION")`.
  - `verify_approved_installation_anchor()` verifies that the executing code resides strictly inside `APPROVED_PROD_ROOT` without symlinks/junctions/reparse points (`FILE_ATTRIBUTE_REPARSE_POINT`). Relocating or copying the source tree to another folder, drive, or prefix-confused sibling fails closed (`RuntimePathError`).
  - Fake marker/config files in unapproved directories are rejected regardless of contents.
- **Trust-Anchor Limitation (Honest Disclosure):** Because this local Python deployment is not signed with OS Authenticode or TPM-measured boot attestation, `APPROVED_PROD_ROOT` is a **code-anchored fail-closed boundary** (not a hardware-rooted cryptographic attestation): a local administrator with write access to Python source files could modify the constant, whereas relocated copies, env overrides, JSON overrides, traversal, and junction escapes are all blocked fail-closed.
