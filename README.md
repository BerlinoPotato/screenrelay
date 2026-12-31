# Screen Relay

View your iPhone or iPad screen and hear available app audio on a Windows laptop on the same private Wi-Fi.

[Download Screen Relay 0.3.0 for Windows x64](https://github.com/BerlinoPotato/screenrelay/releases/download/v0.3.0/ScreenRelay-0.3.0-windows-x64.zip) or [open the setup guide](https://berlinopotato.github.io/screenrelay/Guide.html#guide).

## With Windows and an iPhone or iPad

1. Extract the complete ZIP, run **Screen Relay.exe** and click **Open web viewer**.
2. Open Camera on the phone and scan the laptop QR. Copy the server URL from the phone page. In pocketScreen, choose **RTMP**, paste the URL and enter the four digits shown.
3. Choose **App audio** and tap **Start Broadcast**. Switch to the app you want to show. Click **Enable sound** on the laptop. **Full screen** keeps all four edges visible. A portrait device leaves space beside the picture on a wide monitor.

For a separate playback window sized to the device picture, click **Start receiver** when opening Screen Relay. Each new session has its own QR and four-digit key. Use a trusted private network because the local RTMP connection carries media without transport encryption. GitHub Pages hosts the setup instructions. The receiver and browser player run on the laptop. Apps can restrict capture of protected content.

## Native sender for iOS and iPadOS 27

The Swift project in `ios/` uses Apple's screen-sharing picker and streams the full display and available app audio to the same receiver. It supports an in-app QR scanner and manual pairing. The repository provides source and an unsigned build workflow. A physical device requires Apple signing, and there is currently no signed download or TestFlight invitation. Adding the Pages site to the Home Screen opens the project website.

[Native sender guide](https://berlinopotato.github.io/screenrelay/native-setup.html) | [Apple screen capture](https://developer.apple.com/documentation/screencapturekit/capturing-screen-content-on-ios)

## Development

The Windows controller and receiver live in `app/`. Tests and packaging tools live in `tests/` and `tools/`. The ZIP includes its runtime and component notices. For a Windows build, the packaging script expects 64-bit CPython 3.15.2, PySide6 6.12.1 and the pinned MediaMTX 1.23.0 Windows runtime in the local build cache. Tests for media and browser playback additionally use FFmpeg and headless Edge. See the GitHub release for the Windows download checksum.

The laptop viewer redeems a one-time invitation for a session cookie. Edge and Chrome can retain the spent invitation in browsing history. Replaying it is denied. An unopened invitation expires after one minute.
