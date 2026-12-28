# Restricted TURN Service

## Hardened `coturn` Profile Generation

`turn_service` generates locked-down `coturn` 4.6.3 configurations and provides a loopback-only time-bounded local test runner:

```bash
# Preview generated config without secrets
python3 -m turn_service --profile /absolute/path/to/profile.json

# Run a bounded 30-second loopback fixture instance
python3 -m turn_service --profile /absolute/path/to/profile.json --run-local --seconds 30
```

Built-in hardening defaults:
- **TURN-over-TCP / TURNS** (`3478/TCP`, `5349/TLS`) for client connections while preserving UDP for media peers.
- Strict per-identity and global allocation limits, per-direction byte/s caps, and total bandwidth quotas.
- CLI and TCP peer relay disabled; private, loopback, link-local, and multicast peer ranges denied (loopback allowed only in explicit local test fixtures).
- Shared secrets are referenced via mode `0600` file (`secret_ref.file`) or environment variable (`secret_ref.env`), never embedded in templates or command-line arguments.

## Usage Ledger (`ledger.py`)

Parses incremental `coturn` client/peer usage lines to track bidirectional byte counters and allocation release states without retaining raw logs or usernames.

## macOS OpenSSL 3 Strict TURNS Build

On macOS, stock Homebrew `coturn` binaries can suffer OpenSSL version mismatches with `libevent_openssl`. Use `scripts/build-local-coturn-macos.sh` to build `coturn 4.6.3` cleanly against a single OpenSSL 3 toolchain:

```bash
./scripts/build-local-coturn-macos.sh /path/to/coturn-4.6.3.tar.gz /path/to/new-build-dir
```
