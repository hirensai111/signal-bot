import Foundation
import Security
import SignalCore
import SwiftUI

/// Talks to the server's phone service and holds what the screens show.
@MainActor
final class Store: ObservableObject {
    @Published var overview: Overview?
    @Published var lastError: String?
    /// The server did answer, just not with something the app can use, so the network
    /// (Tailscale) is not what's wrong.
    @Published var serverAnswered = false
    @Published var fetchedAt: Date?
    @Published var tab: Tab = .home
    @Published var showSettings = false
    @Published var controlPicks: Set<Int> = []
    @Published private(set) var candles: [String: CandleState] = [:]
    @Published var address: String {
        didSet { UserDefaults.standard.set(address, forKey: "serverAddress") }
    }

    /// The operator token, kept in the Keychain only when the user asks to remember it.
    @Published var token: String
    @Published var rememberToken: Bool {
        didSet { if !rememberToken { Keychain.delete() } }
    }

    private var poller: Task<Void, Never>?
    private let session: URLSession = {
        let c = URLSessionConfiguration.default
        c.timeoutIntervalForRequest = 12
        c.requestCachePolicy = .reloadIgnoringLocalCacheData
        c.waitsForConnectivity = false
        return URLSession(configuration: c)
    }()

    init() {
        address = UserDefaults.standard.string(forKey: "serverAddress") ?? Server.defaultAddress
        let saved = Keychain.read()
        token = saved ?? ""
        rememberToken = saved != nil
    }

    var rate: Double { overview?.rate ?? 85 }

    // MARK: Refreshing

    func startPolling() {
        poller?.cancel()
        poller = Task { [weak self] in
            while !Task.isCancelled {
                await self?.refresh()
                try? await Task.sleep(nanoseconds: 15_000_000_000)
            }
        }
    }

    func stopPolling() {
        poller?.cancel()
        poller = nil
    }

    func refresh() async {
        guard let url = endpoint("/api/overview") else {
            lastError = "“\(address)” is not a web address. It should look like \(Server.defaultAddress)."
            return
        }
        do {
            let (data, response) = try await session.data(from: url)
            guard let http = response as? HTTPURLResponse else { throw URLError(.badServerResponse) }
            guard http.statusCode == 200 else {
                serverAnswered = true
                lastError = "The server answered with error \(http.statusCode). The phone app may not be running on it yet."
                return
            }
            overview = try Decoding.overview(data)
            fetchedAt = Date()
            lastError = nil
            serverAnswered = true
        } catch is DecodingError {
            serverAnswered = true
            lastError = "Something answered at this address, but not the phone app. Is the port right (8447)?"
        } catch {
            if (error as? URLError)?.code == .cancelled { return }
            serverAnswered = false
            lastError = error.localizedDescription
        }
    }

    func applyNewAddress() {
        overview = nil
        lastError = nil
        serverAnswered = false
        candles = [:]
        startPolling()
    }

    // MARK: Candles

    enum CandleState: Equatable {
        case loading
        case loaded([Candle])
        case failed
    }

    func candles(for symbol: String, resolution: String) -> CandleState? {
        candles["\(symbol)|\(resolution)"]
    }

    func loadCandles(symbol: String, resolution: String) async {
        let key = "\(symbol)|\(resolution)"
        if case .loaded = candles[key] { return }
        candles[key] = .loading
        let query = [URLQueryItem(name: "symbol", value: symbol), URLQueryItem(name: "resolution", value: resolution)]
        guard let url = endpoint("/api/candles", query: query) else { candles[key] = .failed; return }
        do {
            let (data, response) = try await session.data(from: url)
            guard (response as? HTTPURLResponse)?.statusCode == 200 else { candles[key] = .failed; return }
            let bars = try Decoding.candles(data).bars
            candles[key] = bars.count >= 2 ? .loaded(bars) : .failed
        } catch {
            candles[key] = .failed
        }
    }

    // MARK: Stop and restart

    struct Outcome: Identifiable {
        let id = UUID()
        let ok: Bool
        let text: String
    }

    func control(_ action: String, bots: [Int], reason: String) async -> [Outcome] {
        let token = token.trimmingCharacters(in: .whitespacesAndNewlines)
        if rememberToken { Keychain.save(token) } else { Keychain.delete() }
        var out: [Outcome] = []
        for n in bots {
            let name = overview?.bot(n)?.title ?? "Bot \(n)"
            guard let url = endpoint("/api/bots/\(n)/\(action)") else { continue }
            var request = URLRequest(url: url)
            request.httpMethod = "POST"
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
            var body: [String: String] = ["reason": reason]
            if action == "resume" { body["confirm"] = "RESUME" }
            request.httpBody = try? JSONSerialization.data(withJSONObject: body)
            do {
                let (data, response) = try await session.data(for: request)
                let status = (response as? HTTPURLResponse)?.statusCode ?? 0
                if (200..<300).contains(status) {
                    out.append(Outcome(ok: true, text: "\(name): \(action == "halt" ? "stopped" : "restarted")."))
                } else {
                    let said = (try? JSONDecoder().decode(ControlReply.self, from: data))?.error
                    let why: String
                    switch status {
                    case 401: why = "the bot refused the token"
                    case 429: why = "too many wrong tokens, try again in 5 minutes"
                    default: why = said ?? "error \(status)"
                    }
                    out.append(Outcome(ok: false, text: "\(name): \(why)."))
                }
            } catch {
                out.append(Outcome(ok: false, text: "\(name): no answer from the server."))
            }
        }
        await refresh()
        return out
    }

    // MARK: Helpers

    private func endpoint(_ path: String, query: [URLQueryItem] = []) -> URL? {
        let base = address.trimmingCharacters(in: .whitespacesAndNewlines)
        guard var parts = URLComponents(string: base), let scheme = parts.scheme?.lowercased(),
              scheme == "https" || scheme == "http", parts.host != nil
        else { return nil }
        let root = parts.path.hasSuffix("/") ? String(parts.path.dropLast()) : parts.path
        parts.path = root + path
        parts.queryItems = query.isEmpty ? nil : query
        return parts.url
    }
}

/// The operator token in the iPhone's Keychain, never in plain settings.
enum Keychain {
    private static let base: [String: Any] = [
        kSecClass as String: kSecClassGenericPassword,
        kSecAttrService as String: "com.signalbot.phone",
        kSecAttrAccount as String: "operator-token",
    ]

    static func read() -> String? {
        var query = base
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var item: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &item) == errSecSuccess,
              let data = item as? Data, let text = String(data: data, encoding: .utf8), !text.isEmpty
        else { return nil }
        return text
    }

    static func save(_ token: String) {
        delete()
        guard !token.isEmpty else { return }
        var query = base
        query[kSecValueData as String] = Data(token.utf8)
        query[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        SecItemAdd(query as CFDictionary, nil)
    }

    static func delete() {
        SecItemDelete(base as CFDictionary)
    }
}
