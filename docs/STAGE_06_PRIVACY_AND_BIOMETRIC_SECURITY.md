# TL AI SYSTEM — Stage 06 Privacy & Biometric Security

**Workspace:** `A:\KAATYA TL BROS\TL AI SYSTEM\TL_AI_PRODUCTION`  
**Stage:** 06 — Final Remediation

## 1. Encrypted BiometricVault (`src/vision/biometric_vault.py`)

- **Schema (`bio_templates_v2`):** `(user_id, modality, key_ver, nonce, ct, consent_ts, revoked)` with `PRIMARY KEY (user_id, modality)` supporting `"face"` and `"speaker"` profiles across restarts.
- **Key Protection & Encryption:** 256-bit DEK protected at rest with Windows DPAPI (`dpapi_protect` / `dpapi_unprotect`) and atomic `os.replace` writes. Templates encrypted with **AES-256-GCM** (random 12-byte nonce per write, AAD bound to `f"{user_id}|{modality}|v{key_ver}"`).
- **Key Rotation (`rotate_key()`):** Re-encrypts all active templates atomically under a new 256-bit DEK and increments `key_ver`.
- **Ownership & Consent:** `enroll()` requires `explicit_consent=True`; `enroll()`, `get_consent_record()`, and `revoke_and_delete()` enforce `actor_user_id == user_id or actor_is_admin`.
- **Fail-Closed Tamper Handling:** Corrupted ciphertext or mismatched AAD raises `RuntimeError` immediately rather than returning partial vectors.
- **Authenticated API (`/api/v1/biometrics/status`, `/api/v1/biometrics/revoke`):** Returns consent metadata only; raw embeddings are never logged or returned.

## 2. Honest Limits of SQLite `secure_delete` on SSDs

`BiometricVault` sets `PRAGMA secure_delete = ON`, `PRAGMA journal_mode = WAL`, and executes `PRAGMA wal_checkpoint(TRUNCATE)` on deletion. However, on modern wear-leveled SSDs/NTFS, physical flash block erasure is controlled by the SSD controller (TRIM/garbage collection) and cannot be guaranteed immediately by SQLite overwrite alone. Keeping templates encrypted with AES-256-GCM + DPAPI ensures deleted/unreferenced pages remain cryptographically unreadable.
