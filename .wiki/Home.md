# edge-webrtc-relay Wiki

Welcome to the **edge-webrtc-relay** Wiki. This repository provides an on-demand ephemeral `go2rtc` WebRTC worker guardian (`media_sessions/`) and a hardened local/staging `coturn` TURN service (`turn_service/`).

## Pages

- [[Media-Sessions-and-Worker-Guardian]] — Ephemeral `go2rtc` lifecycle, H.264 SDP/ICE filtering, TURN fallback, and `WorkerProbe` diagnostics.
- [[Restricted-TURN-Service]] — Hardened `coturn` 4.6.3 profile generation, byte ledger, and macOS OpenSSL 3 build instructions.
- [[Security-and-Verification]] — Binary SHA-256 verification, lease enforcement, and test suite guide.
