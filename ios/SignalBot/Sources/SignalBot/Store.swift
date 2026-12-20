import Foundation
import Security
import SignalCore
import SwiftUI

/// Talks to the server's phone service and holds what the screens show.
@MainActor
final class Store: ObservableObject {
    @Published var overview: Overview?
    @Published var lastError: String?
    /// A fresh answer has arrived since the app opened. Until then the screens may be
    /// showing the numbers saved from last time.
    @Published var isLive = false
    /// The server did answer, just not with something the app can use, so the network
    /// (Tailscale) is not what's wrong.
    @Published var serverAnswered = false
    @Published var fetchedAt: Date?
    @Published var tab: Tab = .home
    @Published var showSettings = false
    @Published var controlPicks: Set<Int> = []
    /// Which bot the History tab shows (nil: every bot). Set from a bot's "See all".
    @Published var historyBot: Int?
    @Published var historyPicked = false
    @Published private(set) var candles: [String: CandleState] = [:]
    private var candleTimes: [String: Date] = [:]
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
        // open with the numbers saved last time; the banner says how old they are
        if let last = Saved.load() {
            overview = last.overview
            fetchedAt = last.at
        }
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
            isLive = true
            Saved.store(data)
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
        fetchedAt = nil
        isLive = false
        Saved.clear() // the saved numbers belong to the old address
        lastError = nil
        serverAnswered = false
        candles = [:]
        candleTimes = [:]
        startPolling()
    }

    // MARK: Candles

    enum CandleState: Equatable {
        case loading
        case loaded([Candle])
        case failed
    }

    private func candleKey(_ symbol: String, _ resolution: String, _ window: CandleWindow?) -> String {
        "\(symbol)|\(resolution)|\(window?.start ?? 0)|\(window?.end ?? 0)"
    }

    /// The latest candles of a coin.
    func candles(for symbol: String, resolution: String) -> CandleState? {
        candles[candleKey(symbol, resolution, nil)]
    }

    /// The candles of a past stretch of time (a closed trade).
    func candles(for symbol: String, window: CandleWindow) -> CandleState? {
        candles[candleKey(symbol, window.resolution, window)]
    }

    func loadCandles(symbol: String, resolution: String) async {
        await loadCandles(symbol: symbol, resolution: resolution, window: nil)
    }

    func loadCandles(symbol: String, window: CandleWindow) async {
        await loadCandles(symbol: symbol, resolution: window.resolution, window: window)
    }

    private func loadCandles(symbol: String, resolution: String, window: CandleWindow?) async {
        let key = candleKey(symbol, resolution, window)
        if case .loaded = candles[key] {
            // a past window never changes; the latest candles are fetched again after a minute
            if window != nil { return }
            if let at = candleTimes[key], Date().timeIntervalSince(at) < 60 { return }
        } else {
            candles[key] = .loading
        }
        var query = [URLQueryItem(name: "symbol", value: symbol), URLQueryItem(name: "resolution", value: resolution)]
        if let window {
            query.append(URLQueryItem(name: "start", value: String(window.start)))
            query.append(URLQueryItem(name: "end", value: String(window.end)))
        }
        let had = candles[key]
        func fail() { if case .loaded = had { return } else { candles[key] = .failed } }
        guard let url = endpoint("/api/candles", query: query) else { fail(); return }
        do {
            let (data, response) = try await session.data(from: url)
            guard (response as? HTTPURLResponse)?.statusCode == 200 else { fail(); return }
            var bars = try Decoding.candles(data).bars
            if let window {
                // a server from before past windows existed answers with the latest candles
                // instead: those are not this trade's, so they are not drawn
                let step = window.step
                bars = bars.filter { $0.time >= Double(window.start) - step && $0.time <= Double(window.end) + step }
            }
            if bars.count >= 2 {
                candles[key] = .loaded(bars)
                candleTimes[key] = Date()
            } else {
                fail()
            }
        } catch {
            fail()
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

/// The last answer from the server, kept on the phone so the app opens with numbers
/// (and says how old they are) when the server can't be reached. It holds what the
/// screens show: balances and trades. Never the operator token.
enum Saved {
    private static var file: URL? {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first?
            .appendingPathComponent("last-overview.json")
    }

    static func load() -> (overview: Overview, at: Date)? {
        guard let file, let data = try? Data(contentsOf: file), let overview = try? Decoding.overview(data) else { return nil }
        let written = (try? file.resourceValues(forKeys: [.contentModificationDateKey]))?.contentModificationDate
        return (overview, written ?? Clock.parse(overview.generatedAt) ?? Date())
    }

    static func store(_ data: Data) {
        guard let file else { return }
        try? FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? data.write(to: file, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }

    static func clear() {
        if let file { try? FileManager.default.removeItem(at: file) }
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
