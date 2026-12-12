# TL AI SYSTEM — Stage 06 V5 Test Report

**Log File:** `logs/stage06_v5_tests.log`  
**Command:** `A:\KAATYA TL BROS\TL AI SYSTEM\_stage03b\python_env\Scripts\python.exe -m unittest discover -s tests -t . -v`

## 1. Summary

- **Total Tests Executed:** `85` (Stage 04 + Stage 05 + Stage 06)
- **Passed:** `84`
- **Skipped:** `1` (`test_e2e_authenticated_message_real_llama_server_and_persistence`: `Insufficient host RAM for real Qwen3-0.6B-tools E2E: 4.16 GiB < 4.17 GiB` — `ResourceGuard` enforced the `3.00 GiB` safety floor)
- **Failed:** `0`
- **Errors:** `0`
- **Duration:** `145.166s`
- **Exit Code:** `0` (`OK`)

## 2. New V5 Stream Cleanup Concurrency Tests (`tests/integration/test_stage06_v5_stream_cleanup_concurrency.py` — `5` tests covering A–P)

1. `test_v5_shutdown_and_worker_finally_close_simultaneously_blocking` (`SIMULATED_HARDWARE`): `native_close_count=1`, `max_concurrent_native_close_operations=1`, shutdown waits until native cleanup completes, `active_streams=0`.
2. `test_v5_twelve_concurrent_close_callers_execute_native_cleanup_once` (`SIMULATED_HARDWARE`): `12` concurrent callers on `Barrier(12)`; `0` return before cleanup finishes; `native_close_count=1`, `max_concurrent_native_close_operations=1`.
3. `test_v5_close_failure_and_native_error_block_restart` (`SIMULATED_HARDWARE`): Exception and native `waveInClose=8` both transition to `MicState.ERROR` with `backend_reserved=True` and reject restart (`RuntimeError`).
4. `test_v5_worker_crash_simultaneous_shutdowns_restart_and_ownership` (`SIMULATED_HARDWARE`): Cross-user `PermissionError`, `4` simultaneous shutdowns (`native_close_count=1`), idempotent repeat shutdown, clean restart (`gen2 > gen1`), admin override on worker crash.
5. `test_v5_startup_cancellation_and_active_shutdown_no_interference` (`SIMULATED_HARDWARE`): Startup cancellation and subsequent active shutdown both close cleanly (`native_close_count=1`, `active_streams=0`).
