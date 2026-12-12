# TL AI SYSTEM — Stage 06 V5 Classified Benchmark & Resource Report

**Script:** `evidence/benchmark_stage06_v5.py`  
**Raw Evidence:** `evidence/stage06_v5_benchmarks.json`  
**Timestamp (UTC):** `2026-12-12T13:13:39Z`

- **Host Before -> After:** `4.02 GiB` -> `4.03 GiB` available (`15.88 GiB` total); process threads `4 -> 4`; handles `139 -> 197`
- **ResourceGuard Floor:** `3.00 GiB` enforced (`qwen2_5_vl_3b` `4.1 GiB` denied at `4.03 GiB < 7.51 GiB`)

| Check | Classification | Measured Outcome |
|---|---|---|
| **Mic Cleanup Concurrency (12 callers)** | `SIMULATED_HARDWARE` | Startup `0.5 ms`, shutdown `6.35 ms` (`OFF`), 12-caller cleanup `8.3 ms`, `native_close_count=1` per handle, `max_concurrent_native_close_operations=1`, `leaked_streams=0` |
| **Physical Mic (`Headset (Redmi Buds 4 Active Ha`)** | `REAL_HARDWARE` | `waveInOpen` + `waveInStart` `29.26 ms` (`ACTIVE`), `immediate_shutdown` `309.39 ms` (`OFF`), `pcm_bytes=0` over `0.5s` on Bluetooth HFP (no live speech transcription claimed) |
| **Camera (`Lenovo EasyCamera`, idx 0)** | `REAL_HARDWARE` | Startup `2012.49 ms`, first frame `32.16 ms` (`5796` bytes), shutdown `320.77 ms` (`OFF`) |
| **Speaker Barge-In (`Headphones (Redmi Buds 4 Active`)** | `REAL_HARDWARE` | `waveOutReset` stop `7.75 ms`, `playback_status=interrupted` |
| **Installation Anchor** | `REAL_FILESYSTEM` | `14/14` validated inside `A:\KAATYA TL BROS`, `missing_resources=[]` |
