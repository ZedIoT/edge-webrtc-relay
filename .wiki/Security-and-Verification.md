# Security and Verification

## Binary & Config Hygiene

- Configuration JSON files must be regular, non-symlink files with mode `0600` (no group/other permissions) and size <= 64 KiB.
- Both `media_sessions` (`go2rtc 1.9.9`) and `turn_service` (`coturn 4.6.3`) verify the target binary is non-symlink, non-group/world-writable, matches an explicit **SHA-256** digest, and reports the expected version before execution.

## Running Tests

```bash
# Install runtime dependency for WebSocket adapter & relay tests
pip install -e .

# Run full unit test suite
pytest -q

# Optional native coturn TLS/allocation tests (opt-in)
ZAI_TURN_NATIVE_BINARY=/path/to/turnserver pytest -q tests/test_turn_native.py
```
