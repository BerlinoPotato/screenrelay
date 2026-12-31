import Darwin
import Network

// Keep the admission check on the same Wi-Fi interface that Network.framework reports.
struct WiFiNetwork {
    private let subnets: [(address: UInt32, mask: UInt32)]

    init(_ path: NWPath) {
        var found: [(UInt32, UInt32)] = []
        let names = Set(path.availableInterfaces.filter { $0.type == .wifi }.map(\.name))
        var first: UnsafeMutablePointer<ifaddrs>?
        if path.status == .satisfied && path.usesInterfaceType(.wifi) && getifaddrs(&first) == 0 {
            defer { freeifaddrs(first) }
            var cursor = first
            while let item = cursor?.pointee {
                cursor = item.ifa_next
                guard names.contains(String(cString: item.ifa_name)), let ip = item.ifa_addr,
                      ip.pointee.sa_family == UInt8(AF_INET), let mask = item.ifa_netmask else { continue }
                func value(_ socket: UnsafeMutablePointer<sockaddr>) -> UInt32 {
                    socket.withMemoryRebound(to: sockaddr_in.self, capacity: 1) {
                        UInt32(bigEndian: $0.pointee.sin_addr.s_addr)
                    }
                }
                found.append((value(ip), value(mask)))
            }
        }
        subnets = found
    }

    func contains(_ target: UInt32) -> Bool {
        subnets.contains { address, mask in
            guard mask != 0, address != target, address & mask == target & mask else { return false }
            return mask >= 0xfffffffe || (target & ~mask != 0 && target & ~mask != ~mask)
        }
    }
}
