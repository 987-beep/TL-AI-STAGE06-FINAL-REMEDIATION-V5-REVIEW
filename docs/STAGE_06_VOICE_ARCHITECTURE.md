# TL AI SYSTEM — Stage 06 Voice Architecture

**Workspace:** `A:\KAATYA TL BROS\TL AI SYSTEM\TL_AI_PRODUCTION`  
**Stage:** 06 — Final Remediation

## 1. Audio I/O Layer (`src/voice/audio_io.py`)

Uses Windows `winmm.dll` via `ctypes` (zero external pip installs):
- **`MicrophoneCaptureService`**: OFF by default (`MicState`: `OFF`, `ACTIVE`, `STOPPING`, `ERROR`). Requires `explicit_user_enable=True`, captures 16 kHz mono 16-bit PCM into a bounded `deque(maxlen=max_chunks)`, enforces bounded `max_duration_s`, and supports `immediate_shutdown()`. If `waveInGetNumDevs() == 0`, transitions to `MicState.ERROR` and raises `RuntimeError("No microphone capture device available")`.
- **`AudioPlaybackService`**: Opens selected `waveOut` device (`Speakers (Realtek High Definition Audio)`), tracks `PlaybackState` (`IDLE`, `PLAYING`, `STOPPING`, `INTERRUPTED`, `ERROR`), and halts active audio output immediately via `winmm.waveOutReset()` when `stop_playback()` is called.

## 2. Voice Pipeline Components

1. **VAD (`src/voice/vad.py`)**: Silero VAD v5 (`_stage03e\models\silero_vad.onnx`) in isolated `_stage03_remediation` worker.
2. **STT (`src/voice/stt.py`)**:
   - `en`: `faster_whisper_tiny_int8` (`whisper-cli.exe` fallback).
   - `hi`: `vosk_small_hi_0.22`.
   - `hinglish`: `whisper_cpp_tiny` explicitly flagged `degraded_local=True`.
3. **Speaker ID (`src/voice/speaker.py`)**:
   - WeSpeaker ResNet34-LM (`voxceleb_resnet34_LM.onnx`) with true Mel-scale 80-bin log-mel filterbank (`2595 * log10(1 + f/700)`).
   - Persists 256-dim templates in encrypted `BiometricVault(..., modality="speaker")` across restarts.
   - `is_authentication` is always `False`.
4. **TTS & Playback (`src/voice/tts.py`)**:
   - `en`: Piper (`piper.exe` + `en_US-lessac-medium.onnx`) with optional live playback via `AudioPlaybackService` (`play_audio=True`).
   - `hi` / `hinglish`: Honestly returns `status="unsupported_language"` locally.
5. **Turn Manager (`src/voice/turn_manager.py`)**:
   - Generation-ID (`_generation_id`) + `barge_in()` immediately halts active `AudioPlaybackService` playback and aborts pending turn stages without audio overlap.

## 3. Authenticated Voice API (`src/interface/api.py` v1.6.0)

- `GET /api/v1/voice/status` — turn state, playback state, mic status, enumerated devices
- `POST /api/v1/voice/mic/enable` & `POST /api/v1/voice/mic/shutdown`
- `POST /api/v1/voice/audio/transcribe` — base64 RIFF/WAV bounded to `<= 2 MiB` (no arbitrary filesystem paths)
- `POST /api/v1/voice/tts/speak` & `POST /api/v1/voice/tts/stop` (barge-in)
- `POST /api/v1/voice/shutdown`
