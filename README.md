# Screen Relay

Mirror an iPhone or iPad screen from Safari to a Windows laptop over private Wi-Fi. The Safari sender shares picture only.

[Download Windows 0.4.2](https://github.com/BerlinoPotato/screenrelay/releases/download/v0.4.2/ScreenRelay-0.4.2-windows-x64.zip) | [Safari setup guide](https://berlinopotato.github.io/screenrelay/safari-setup.html)

Extract the entire ZIP, open **Screen Relay.exe** and click **Open web viewer**. Scan the laptop QR with Camera on iOS or iPadOS 27. Tap **Open sender in Safari**, then **Share screen** and approve. Switch to the app you want to show. Use **Full screen** on Windows to fit the entire picture.

The LAN pairing page passes connection details to the HTTPS sender on GitHub Pages. Picture travels directly between the browsers over WebRTC. Windows must permit inbound connections on the selected private network. **Other senders** opens the existing RTMP viewer.

## Native sender for iOS and iPadOS 27

The Swift project in `ios/` uses Apple's screen-sharing picker and streams the full display and available app audio to the same receiver. It supports an in-app QR scanner and manual pairing. The repository provides source and an unsigned build workflow. A physical device requires Apple signing, and there is currently no signed download or TestFlight invitation. Adding the Pages site to the Home Screen opens the project website.

[Native sender guide](https://berlinopotato.github.io/screenrelay/native-setup.html) | [Apple screen capture](https://developer.apple.com/documentation/screencapturekit/capturing-screen-content-on-ios)

## Development

The Windows controller and receiver live in `app/`. Tests and packaging tools live in `tests/` and `tools/`. The ZIP includes its runtime and component notices. For a Windows build, the packaging script expects 64-bit CPython 3.15.2, PySide6 6.12.1 and the pinned MediaMTX 1.23.0 Windows runtime in the local build cache. Tests for media and browser playback additionally use FFmpeg and headless Edge. See the GitHub release for the Windows download checksum.

The laptop viewer redeems a one-time invitation for a session cookie. Edge and Chrome can retain the spent invitation in browsing history. Replaying it is denied. An unopened invitation expires after one minute.
