# TL AI SYSTEM — Stage 06 V5 Concurrency Remediation

**Target:** `src/voice/audio_io.py` (`_WinmmStreamHandle`, `MicrophoneCaptureService`, `AudioPlaybackService`)

## 1. Root Cause of V4 Active-Stream Double-Close Race

1. `_WinmmStreamHandle.close()` used an unsynchronized `if self._closed: return; self._closed = True` check-and-set. Concurrent calls from `immediate_shutdown()` and `_capture_loop()`'s `finally` block could both pass `if self._closed` and execute duplicate `winmm.waveInStop/Reset/UnprepareHeader/Close` calls, and swallowed WinMM return codes.
2. A second caller arriving while native cleanup was in progress could return prematurely before cleanup finished.
3. When `close()` failed, `immediate_shutdown()` released `_backend_reserved = False`, allowing a restart while cleanup remained unresolved.
4. `AudioPlaybackService.stop_playback()` accessed `self._active_hwo` without synchronizing against `waveOutClose(hwo)` in `play_wav()`.

## 2. Synchronized Exactly-Once Cleanup Design

- **`_WinmmStreamHandle.close()`:**
  - Protected by `self._close_lock` (`threading.Lock`) + `self._close_started`, `self._close_completed`, `self._close_error`, and `self._close_done_ev` (`threading.Event`).
  - Only the first thread sets `_close_started = True` and executes WinMM cleanup outside `_close_lock`, checking `MMSYSERR_NOERROR` on `waveInStop`, `waveInReset`, `waveInUnprepareHeader`, and `waveInClose`.
  - Concurrent callers see `_close_started == True` and block on `_close_done_ev.wait()` until native cleanup completes, then return or re-raise `_close_error`.
- **`MicrophoneCaptureService`:**
  - If `close_err` occurs during `immediate_shutdown()` or `_capture_loop()`, `_state` transitions to `MicState.ERROR` and `_backend_reserved` stays `True` (refusing `enable_microphone()` restarts with `RuntimeError`).
- **`AudioPlaybackService`:**
  - Added `self._hwo_lock` synchronizing `waveOutReset(hwo)` in `stop_playback()` with `waveOutClose(hwo)` in `play_wav()`.
