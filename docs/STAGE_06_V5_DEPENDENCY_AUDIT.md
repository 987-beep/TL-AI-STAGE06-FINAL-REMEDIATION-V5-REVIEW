# TL AI SYSTEM — Stage 06 V5 Historical Stage 03 Dependency Audit

**Audit Scope:** All 14 entries in `config/runtime_paths.json` inside `A:\KAATYA TL BROS\TL AI SYSTEM`.

| Resource Key | Resolved Location | Classification | Rationale & Future Installer Plan |
|---|---|---|---|
| `voice_python` | `_stage03_remediation\python_env\Scripts\python.exe` | **1. Required production runtime dependency** | Isolated Python env with `onnxruntime`, `faster-whisper`, `vosk`, `soundfile`. Installer will bundle a dedicated `runtime/voice_env/`. |
| `vision_python`, `crypto_python` | `_stage03d\python_env\Scripts\python.exe` | **1. Required production runtime dependency** | Isolated Python env with `opencv-python`, `mediapipe`, `cryptography`. Installer will bundle `runtime/vision_env/`. |
| `silero_vad_onnx`, `wespeaker_onnx` | `_stage03e\models\*.onnx` | **1. Required production runtime dependency** | Active VAD and Speaker ID ONNX weights. Installer will copy to `models/voice/`. |
| `fw_download_root`, `vosk_hi_dir` | `_stage03_remediation\models\*` | **1. Required production runtime dependency** | Faster-Whisper tiny int8 & Vosk Hindi 0.22 STT models. Installer will copy to `models/stt/`. |
| `whisper_cli`, `whisper_tiny_bin`, `piper_exe`, `piper_en_model` | `_stage03b\bin\*`, `_stage03b\models\*`, `_stage03b\voice\*` | **1. Required production runtime dependency** | Whisper.cpp CLI fallback & Piper EN TTS binary/voice. Installer will bundle under `bin/` and `models/tts/`. |
| `yunet_onnx`, `sface_onnx`, `mediapipe_face_landmarker` | `_stage03d\models\*` | **1. Required production runtime dependency** | YuNet, SFace, and MediaPipe FaceLandmarker weights. Installer will copy to `models/vision/`. |

*Note:* Historical `_stage03*` directories were preserved untouched per Stage 06 rules; all paths are confined inside `APPROVED_PROJECT_ROOT` (`A:\KAATYA TL BROS`).
