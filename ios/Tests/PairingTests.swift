import Foundation

@main
enum PairingTests {
    static func main() throws {
        let link = try SetupLink("http://192.168.1.7:1936/setup/example-token")
        let server = "rtmp://192.168.1.7:1935/live/example-route"
        func document(_ destination: String, _ key: String, version: Int = 1) throws -> Data {
            try JSONSerialization.data(withJSONObject: [
                "version": version, "name": "Studio Laptop", "serverURL": destination, "streamKey": key
            ])
        }
        let data = try document(server, "0007")
        let session = try Destination(data: data, link: link, manualKey: "0007")
        precondition(session.name == "Studio Laptop" && session.key == "0007")
        let scan = try Destination(data: data, link: link, manualKey: nil)
        precondition(scan.server.absoluteString == server)
        let wrongHost = try document("rtmp://192.168.1.8:1935/live/example-route", "0007")
        let wrongVersion = try document(server, "0007", version: 2)
        let invalidKey = try document(server, "0007\u{0000}suffix")
        for (payload, key) in [(data, "007"), (data, "0008"), (wrongHost, "0007"),
                               (wrongVersion, "0007"), (invalidKey, "0007")] {
            precondition((try? Destination(data: payload, link: link, manualKey: key)) == nil)
        }
        print("Session JSON, QR pairing, manual keys and same-host checks passed.")
    }
}
