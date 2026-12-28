# Media Sessions and Worker Guardian

## Why Ephemeral Per-Viewer `go2rtc` Workers?

In `go2rtc 1.9.9` (bundled with Frigate 0.16.3), closing the WebSocket signaling transport does not immediately tear down the active WebRTC peer connection. To guarantee strict authorization revocation and bounded stream lifetimes without disturbing the main Frigate/`go2rtc` pipeline, `media_sessions` spawns an isolated ephemeral `go2rtc` worker per viewing session:

- Reads only an explicit local loopback RTSP substream (`rtsp://127.0.0.1:<port>/<stream>`).
- Never copies camera or Home Assistant credentials and never modifies the primary Frigate/`go2rtc` config.
- Enforces **video-only, H.264, `recvonly`** offers—rejecting H.265, VP8, audio, reverse publishing, and accidental CPU transcoding.

## Process Guardian (`worker_guardian.py`)

An independent guardian process owns the `go2rtc` child:
- Terminates the child (`SIGTERM`, escalating to `SIGKILL` after 1.5 s) when either the anonymous parent control pipe reaches EOF or the monotonic lease deadline expires (capped at 300 s).
- On Linux, sets `PR_SET_PDEATHSIG` before exec so the kernel reaps the child even if the guardian crashes.
- Runs with a narrowed environment so upstream API/Core tokens are never inherited by `go2rtc`.

## Controlled TURN Fallback & Diagnostics

- Negotiation starts at `generation=0` (direct/STUN only). When fallback is requested (`negotiation=1`), the old worker is reaped first; short-lived TURN credentials stay in memory only and are delivered over the authenticated loopback V2 WebSocket.
- `WorkerProbe` (`diagnostics.py`) polls only the worker's own `/api/streams?src=remote` (250 ms timeout, 256 KiB cap, max 1/s) and whitelists fields (`idle`, `blocked`, `signaling`, `connecting`, `sending`, `stalled`, `unconfirmed`) without leaking SDP, RTSP URLs, IPs, or passwords.
