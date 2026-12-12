# TL AI SYSTEM — Stage 06 Remaining Limitations & Explicit Exceptions

**Stage:** 06 — Final Remediation  
**Host:** Intel Core i3-6100T (2C/4T), 15.88 GiB RAM, CPU-only

1. **No Physical Microphone Hardware (`NOT_RUN_NO_MIC_DEVICE`):**
   - `winmm.waveInGetNumDevs()` returned `0` on this PC (`AudioEndpoint` has Speakers only, no capture device). `MicrophoneCaptureService` is implemented and tested for permission rejection and honest `MicState.ERROR` reporting, while live human microphone capture remains **NOT RUN** until a physical microphone is connected.
2. **Hinglish Local STT Degradation:**
   - `whisper_cpp_tiny` on `hinglish_raw_16k.wav` took `23.126 s` with phonetic garble (`degraded_local=True`). Accurate Hinglish STT requires explicit user-consented cloud STT or larger hardware.
3. **Local Hindi / Hinglish Neural TTS Unavailable:**
   - `SpeechSynthesisService` honestly returns `status="unsupported_language"` for local `hi`/`hinglish` (Piper HI crashed `0xC0000409`; Sherpa 2.0.4 lacks Devanagari frontend; Kokoro is 13–14x RTF on CPU).
4. **No Hardware 3D Anti-Spoofing / Liveness:**
   - 2D RGB `Lenovo EasyCamera` + YuNet + SFace + MediaPipe cannot defeat photo/video replay spoofing. Face and speaker recognition remain strictly non-authentication context signals (`is_authentication=False`).
5. **SSD `secure_delete` Physical Block Limits:**
   - SQLite `PRAGMA secure_delete = ON` + `wal_checkpoint(TRUNCATE)` overwrites SQLite pages logically, but wear-leveled SSD controllers govern physical flash erasure. AES-256-GCM + DPAPI encryption protects deleted content cryptographically.
