# Screen Relay

Mirror an iPhone or iPad to a Windows laptop on the same private Wi-Fi network.

[Download Screen Relay 0.2.0 for Windows x64](https://github.com/BerlinoPotato/screenrelay/releases/download/v0.2.0/ScreenRelay-0.2.0-windows-x64.zip) or [open the setup guide](https://berlinopotato.github.io/screenrelay/Guide.html#guide).

Extract the complete ZIP and run **Screen Relay.exe**. Select **Start receiver** and follow the QR instructions in the window. The Windows 0.2.0 release uses the pocketScreen broadcast app on iOS and iPadOS. It receives video and available app audio and sizes the playback window to the device picture. Use a trusted private network because the RTMP connection carries media without transport encryption.

The [web viewer design](https://berlinopotato.github.io/screenrelay/superpowers/specs/2026-12-31-wifi-receiver.html) is an interactive simulation. Opening the review does not share a real screen.

## Source and release

The Windows controller and receiver live in `app/`. Verification and packaging tools live in `tests/` and `tools/`. The package includes its runtime and component notices. For development, the packaging script expects 64-bit CPython 3.15.2, PySide6 6.12.1 and the pinned MediaMTX 1.23.0 Windows runtime in the local build cache. The release ZIP runs without a development environment.

The ZIP has SHA-256 `f2b424542f65d051870a2e5c9f0af913c221c106cf6be234a98bad6137cfd49e`. Device and Wi-Fi behavior should be checked on the intended hardware.
