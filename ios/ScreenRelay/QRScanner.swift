import SwiftUI
import VisionKit

struct QRScanner: UIViewControllerRepresentable {
    let didRead: (String) -> Void
    let unavailable: () -> Void

    final class Delegate: NSObject, DataScannerViewControllerDelegate {
        var finished = false
        let parent: QRScanner
        init(_ parent: QRScanner) { self.parent = parent }

        func dataScanner(_ dataScanner: DataScannerViewController, didAdd addedItems: [RecognizedItem],
                         allItems: [RecognizedItem]) {
            for item in addedItems {
                if case .barcode(let code) = item, let text = code.payloadStringValue, !finished {
                    finished = true
                    dataScanner.stopScanning()
                    parent.didRead(text)
                    return
                }
            }
        }
        func dataScanner(_ dataScanner: DataScannerViewController,
                         becameUnavailableWithError error: DataScannerViewController.ScanningUnavailable) {
            guard !finished else { return }
            finished = true
            parent.unavailable()
        }
    }
    func makeCoordinator() -> Delegate { Delegate(self) }

    func makeUIViewController(context: Context) -> DataScannerViewController {
        let controller = DataScannerViewController(recognizedDataTypes: [.barcode(symbologies: [.qr])],
            qualityLevel: .balanced, recognizesMultipleItems: false, isHighFrameRateTrackingEnabled: false,
            isPinchToZoomEnabled: true, isGuidanceEnabled: true, isHighlightingEnabled: true)
        controller.delegate = context.coordinator
        return controller
    }

    func updateUIViewController(_ controller: DataScannerViewController, context: Context) {
        guard !controller.isScanning, !context.coordinator.finished else { return }
        do { try controller.startScanning() } catch {
            context.coordinator.finished = true
            Task { @MainActor in unavailable() }
        }
    }

    static func dismantleUIViewController(_ controller: DataScannerViewController, coordinator: Delegate) {
        coordinator.finished = true
        controller.stopScanning()
        controller.delegate = nil
    }
}
