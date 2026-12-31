import AVFoundation
import HaishinKit
import Logboard
import Network
import RTMPHaishinKit
import SwiftUI
import VisionKit

@MainActor
final class Sender: ObservableObject {
    enum Page { case connect, manual, pairing, ready, picker, starting, sharing, stopping }
    @Published private(set) var page = Page.connect
    @Published private(set) var laptop = ""
    @Published var message: String?
    @Published var scanner = false
    private let monitor = NWPathMonitor()
    private var wifi: WiFiNetwork?
    private var destination: Destination?
    private var attempt: Broadcast?
    private var request: Task<Void, Never>?
    private var generation = UUID()

    init() {
        monitor.pathUpdateHandler = { [weak self] path in
            let network = WiFiNetwork(path)
            Task { @MainActor in
                guard let self else { return }
                self.wifi = network
                if let paired = self.destination, !network.contains(paired.address) {
                    self.destination = nil
                    self.laptop = ""
                    if let share = self.attempt {
                        share.finish(PairError.wifi.localizedDescription)
                    } else {
                        self.reset()
                        self.message = PairError.wifi.localizedDescription
                    }
                }
            }
        }
        monitor.start(queue: DispatchQueue(label: "ScreenRelay.wifi"))
    }
    deinit { monitor.cancel() }

    func reset() {
        generation = UUID()
        request?.cancel()
        request = nil
        destination = nil
        laptop = ""
        scanner = false
        message = nil
        page = .connect
    }

    func manual() {
        reset()
        page = .manual
    }

    func scan() {
        message = nil
        let current = UUID()
        generation = current
        Task {
            guard DataScannerViewController.isSupported else { cameraUnavailable(); return }
            let allowed = await AVCaptureDevice.requestAccess(for: .video)
            guard generation == current, page == .connect else { return }
            guard allowed, DataScannerViewController.isAvailable else { cameraUnavailable(); return }
            scanner = true
        }
    }

    func cameraUnavailable() {
        scanner = false
        message = "Camera is unavailable. Enter the setup link and four-digit key, or allow Camera in Settings."
    }

    func pair(_ raw: String, key: String?) {
        guard page == .connect || page == .manual else { return }
        scanner = false
        message = nil
        let previous = page
        let current = UUID()
        generation = current
        page = .pairing
        request = Task {
            do {
                let link = try SetupLink(raw.trimmingCharacters(in: .whitespacesAndNewlines))
                guard wifi?.contains(link.address) == true else { throw PairError.wifi }
                let result = try await Pairing.fetch(link, key: key)
                guard generation == current else { return }
                guard wifi?.contains(result.address) == true else { throw PairError.wifi }
                destination = result
                laptop = result.name
                page = .ready
            } catch {
                guard generation == current else { return }
                page = previous
                message = error.localizedDescription
            }
        }
    }

    func share() {
        guard page == .ready, let destination else { return }
        guard wifi?.contains(destination.address) == true else {
            reset()
            message = PairError.wifi.localizedDescription
            return
        }
        message = nil
        let share = Broadcast(destination, onStage: { [weak self] stage in
            switch stage {
            case .picker: self?.page = .picker
            case .starting: self?.page = .starting
            case .sharing: self?.page = .sharing
            case .stopping: self?.page = .stopping
            }
        }, onEnd: { [weak self] message in
            guard let self else { return }
            self.attempt = nil
            self.page = self.destination == nil ? .connect : .ready
            self.message = message
        })
        attempt = share
        share.present()
    }

    func stop() { attempt?.finish(nil) }
}

@main
struct ScreenRelayApp: App {
    init() {
        for identifier in [kHaishinKitIdentifier, kRTMPHaishinKitIdentifier] {
            let logger = LBLogger.with(identifier)
            logger.appender = NullAppender.shared
            logger.level = .error
        }
    }
    var body: some Scene {
        WindowGroup { SenderView() }
    }
}

private struct SenderView: View {
    @StateObject private var sender = Sender()
    @State private var link = ""
    @State private var key = ""

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    switch sender.page {
                    case .connect:
                        Text("Connect to a laptop").font(.title2)
                        Text("Use the same Wi-Fi as your laptop.").foregroundStyle(.secondary)
                        Button("Scan laptop QR", action: sender.scan)
                        Button("Enter manually", action: sender.manual)
                    case .manual:
                        Text("Enter connection details").font(.title2)
                        TextField("Setup link", text: $link).keyboardType(.URL)
                            .textInputAutocapitalization(.never).autocorrectionDisabled().privacySensitive()
                        SecureField("Four-digit key", text: $key).keyboardType(.numberPad)
                        Button("Connect") { sender.pair(link, key: key) }
                            .disabled(link.isEmpty || !sr_key(key, key.utf8.count))
                        Button("Back", action: sender.reset)
                    case .pairing:
                        ProgressView("Connecting to laptop")
                        Button("Cancel", action: sender.reset)
                    case .ready:
                        Text(sender.laptop).font(.title2)
                        Text("Ready to share the full display and available app audio.").foregroundStyle(.secondary)
                        Button("Share screen", action: sender.share)
                        Button("Change laptop", action: sender.reset)
                    case .picker, .starting:
                        ProgressView(sender.page == .picker ? "Waiting for screen sharing permission" : "Starting the stream")
                        Button("Cancel", action: sender.stop)
                    case .sharing:
                        Text("Sharing to \(sender.laptop)").font(.title2)
                        Text("Your display and available app audio are being shared.").foregroundStyle(.secondary)
                        Button("Stop sharing", role: .destructive, action: sender.stop)
                    case .stopping:
                        ProgressView("Stopping sharing")
                    }
                }
                if let message = sender.message {
                    Section { Text(message).accessibilityAddTraits(.isStaticText) }
                }
            }
            .navigationTitle("Screen Relay")
        }
        .onChange(of: sender.page) { _, next in
            if next == .connect || next == .ready { link = ""; key = "" }
        }
        .sheet(isPresented: $sender.scanner) {
            NavigationStack {
                QRScanner(didRead: { sender.pair($0, key: nil) }, unavailable: sender.cameraUnavailable)
                    .navigationTitle("Scan laptop QR").navigationBarTitleDisplayMode(.inline)
                    .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { sender.scanner = false } } }
            }
        }
    }
}
