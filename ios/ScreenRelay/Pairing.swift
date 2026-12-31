import Foundation

enum PairError: LocalizedError {
    case link, key, expired, wifi, receiver

    var errorDescription: String? {
        switch self {
        case .link: return "Use the setup link from the laptop viewer."
        case .key: return "Enter the four digits shown on the laptop."
        case .expired: return "This session is unavailable. Scan the current laptop QR."
        case .wifi: return "Connect both devices to the same private Wi-Fi."
        case .receiver: return "Check the receiver and allow Local Network in Settings."
        }
    }
}

struct SetupLink {
    let url: URL
    let address: UInt32

    init(_ raw: String) throws {
        let address = sr_endpoint(raw, raw.utf8.count, false)
        guard address != 0, let url = URL(string: raw) else { throw PairError.link }
        self.url = url
        self.address = address
    }
}

struct Destination {
    let name: String
    let server: URL
    let key: String
    let address: UInt32

    init(data: Data, link: SetupLink, manualKey: String?) throws {
        struct Document: Decodable {
            let version: Int
            let name, serverURL, streamKey: String
        }
        guard data.count <= 4096, let doc = try? JSONDecoder().decode(Document.self, from: data),
              doc.version == 1, sr_endpoint(doc.serverURL, doc.serverURL.utf8.count, true) == link.address,
              let url = URL(string: doc.serverURL), sr_key(doc.streamKey, doc.streamKey.utf8.count)
        else { throw PairError.expired }
        if let manualKey, manualKey != doc.streamKey { throw PairError.key }
        let displayName = doc.name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !displayName.isEmpty, displayName.count <= 128,
              displayName.rangeOfCharacter(from: .controlCharacters) == nil else { throw PairError.expired }
        name = displayName
        server = url
        key = doc.streamKey
        address = link.address
    }
}

private final class NoRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) { completionHandler(nil) }
}

enum Pairing {
    static func fetch(_ link: SetupLink, key: String?) async throws -> Destination {
        if let key, !sr_key(key, key.utf8.count) { throw PairError.key }
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 8
        config.timeoutIntervalForResource = 10
        config.allowsCellularAccess = false
        config.httpShouldSetCookies = false
        config.urlCache = nil
        config.urlCredentialStorage = nil
        config.connectionProxyDictionary = [:]
        let session = URLSession(configuration: config, delegate: NoRedirects(), delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        var request = URLRequest(url: link.url, cachePolicy: .reloadIgnoringLocalCacheData)
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        do {
            let (bytes, response) = try await session.bytes(for: request)
            guard let http = response as? HTTPURLResponse, http.statusCode == 200,
                  http.mimeType == "application/json", http.expectedContentLength <= 4096
            else { throw PairError.expired }
            var body = Data()
            for try await byte in bytes {
                guard body.count < 4096 else { throw PairError.expired }
                body.append(byte)
            }
            return try Destination(data: body, link: link, manualKey: key)
        } catch let error as PairError {
            throw error
        } catch {
            throw PairError.receiver
        }
    }
}
