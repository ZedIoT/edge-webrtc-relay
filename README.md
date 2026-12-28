# edge-webrtc-relay

Lightweight on-demand edge WebRTC media session manager (`go2rtc` ephemeral worker + process guardian) and restricted `coturn` TURN runtime, built by [ZedIoT](https://github.com/ZedIoT).

## Highlights

- **Ephemeral per-viewer `go2rtc` worker (`media_sessions/`)**:
  - Reads an existing local H.264 RTSP substream without modifying the primary Frigate/`go2rtc` instance or copying camera credentials.
  - Strict H.264 video-only `recvonly` SDP/ICE filtering—no accidental CPU transcoding or reverse publishing.
  - Independent `worker_guardian.py` enforces monotonic lease deadlines and parent-EOF / Linux `PR_SET_PDEATHSIG` teardown so streams always stop when authorization expires or the parent exits.
  - Controlled TURN fallback (in-memory short-lived credentials over authenticated loopback V2 WebSocket, never written to disk or logs).
  - Read-only `WorkerProbe` diagnostics (`diagnostics.py`) with strict field whitelisting.
- **Restricted `coturn` TURN service (`turn_service/`)**:
  - Generates hardened `coturn` 4.6.3 configurations with per-identity/total allocation limits, bandwidth caps, private/loopback/link-local/multicast peer denial, and disabled CLI/TCP peer relay.
  - Binary SHA-256 + version verification before spawning a lease-bounded local guardian.
  - Incremental client/peer byte usage ledger (`ledger.py`) without storing raw logs or usernames.
- **macOS OpenSSL 3 `coturn` build helper (`scripts/build-local-coturn-macos.sh`)**:
  - Reproducible local `coturn` 4.6.3 build against a single OpenSSL 3 toolchain for strict TURNS testing.

## Quick Start

```bash
# Preview a hardened coturn configuration (no secrets written)
python3 -m turn_service --profile /absolute/path/to/profile.json

# Run unit tests
pytest
```

## License

MIT
