import Foundation
import Security
import SignalCore
import SwiftUI
import UIKit
import UserNotifications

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
            Task { await loadInbox() }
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

    // MARK: Notifications

    enum PushState: Equatable {
        /// Not looked at yet.
        case unknown
        /// Never asked for.
        case off
        /// Switched off for this app in iPhone Settings.
        case denied
        case registering
        /// Apple gave this iPhone an address and the server has it.
        case on
        /// Apple would not register this copy of the app.
        case failed(String)
    }

    @Published var pushState: PushState = .unknown
    @Published var notifyPrefs = NotifyPrefs()
    /// The server has Apple's push key. Nil until the server has said.
    @Published var notifyConfigured: Bool?
    /// Something about notifications the user should read.
    @Published var notifyNote: String?
    @Published var inbox: [NotifyEvent] = []
    /// False when the server has no notifier at all (before its update).
    @Published var inboxAvailable: Bool?
    @Published var inboxSeenAt: String = UserDefaults.standard.string(forKey: "inboxSeenAt") ?? "" {
        didSet { UserDefaults.standard.set(inboxSeenAt, forKey: "inboxSeenAt") }
    }
    /// The pages open on the Home tab; set to open the page a notification is about.
    @Published var homePath: [Route] = []
    private var pushToken: String? = UserDefaults.standard.string(forKey: "pushToken")

    var unread: Int { inbox.filter { ($0.at ?? "") > inboxSeenAt }.count }
    var isRegistered: Bool { pushToken != nil }

    func markInboxSeen() {
        if let newest = inbox.first?.at, newest > inboxSeenAt { inboxSeenAt = newest }
    }

    /// One request to the server's notifier, through the phone service.
    private func notify(_ method: String, _ what: String, query: [URLQueryItem] = [],
                        body: [String: Any]? = nil) async -> (status: Int, reply: NotifyReply?) {
        guard let url = endpoint("/api/notify/\(what)", query: query) else { return (0, nil) }
        var request = URLRequest(url: url)
        request.httpMethod = method
        if let body {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = try? JSONSerialization.data(withJSONObject: body)
        }
        guard let (data, response) = try? await session.data(for: request) else { return (0, nil) }
        return ((response as? HTTPURLResponse)?.statusCode ?? 0, try? Decoding.notify(data))
    }

    func loadInbox() async {
        let (status, reply) = await notify("GET", "inbox", query: [URLQueryItem(name: "limit", value: "80")])
        if status == 200, let events = reply?.events {
            inbox = events
            inboxAvailable = true
            notifyConfigured = reply?.configured
        } else if status == 503 || status == 404 {
            inboxAvailable = false
        }
    }

    /// What iOS allows now. When it allows notifications, ask Apple for this iPhone's
    /// address again: it can change, and the server needs the current one.
    func checkPush() async {
        let settings = await UNUserNotificationCenter.current().notificationSettings()
        switch settings.authorizationStatus {
        case .notDetermined:
            pushState = .off
        case .denied:
            pushState = .denied
        default:
            if pushState != .on { pushState = .registering }
            UIApplication.shared.registerForRemoteNotifications()
        }
    }

    /// The user tapped "Turn on notifications": iOS asks them, then Apple is asked.
    func enablePush() async {
        let allowed = (try? await UNUserNotificationCenter.current()
            .requestAuthorization(options: [.alert, .sound, .badge])) ?? false
        if allowed {
            pushState = .registering
            UIApplication.shared.registerForRemoteNotifications()
        } else {
            pushState = .denied
        }
    }

    /// Apple answered: an address for this iPhone, or why this copy of the app has none.
    func pushRegistered(_ result: Result<String, Error>) async {
        switch result {
        case .failure(let error):
            pushState = .failed(error.localizedDescription)
        case .success(let token):
            pushToken = token
            UserDefaults.standard.set(token, forKey: "pushToken")
            let (status, reply) = await notify("POST", "register", body: ["token": token])
            pushState = .on
            if status == 200, let reply {
                notifyPrefs = reply.prefs ?? notifyPrefs
                notifyConfigured = reply.configured
                notifyNote = nil
            } else if status == 503 || status == 404 {
                inboxAvailable = false
                notifyNote = "Your server does not send notifications yet. They start once it has the update."
            } else {
                notifyNote = reply?.error.map { "The server did not take this iPhone: \($0)." }
                    ?? "The server could not be reached to register this iPhone. It is tried again when the app opens."
            }
        }
    }

    func savePrefs() async {
        guard let token = pushToken, let data = try? JSONEncoder().encode(notifyPrefs),
              let prefs = try? JSONSerialization.jsonObject(with: data) else { return }
        let (status, reply) = await notify("PUT", "prefs", body: ["token": token, "prefs": prefs])
        if status == 200, let saved = reply?.prefs {
            if saved != notifyPrefs { notifyPrefs = saved }
            notifyNote = nil
        } else {
            notifyNote = "These settings could not be saved on the server. Check the connection and change one again."
        }
    }

    /// Asks the server for a test notification and says how it went.
    func sendTest() async -> (ok: Bool, text: String) {
        guard let token = pushToken else { return (false, "This iPhone is not registered yet.") }
        let (status, reply) = await notify("POST", "test", body: ["token": token])
        if status == 200, reply?.ok == true { return (true, "Sent. It should arrive within a few seconds.") }
        if let reason = reply?.reason, !reason.isEmpty { return (false, "Not sent: \(reason).") }
        return (false, reply?.error.map { "Not sent: \($0)." } ?? "The server did not answer.")
    }

    /// The page a notification is about, when it is a page (not a tab).
    func page(for route: NotifyRoute) -> Route? {
        switch route.kind {
        case "trade": if let bot = route.bot, let id = route.id { return .trade(bot: bot, id: id) }
        case "position": if let bot = route.bot, let id = route.id { return .position(bot: bot, id: id) }
        case "bot": if let bot = route.bot { return .bot(bot) }
        case "decisions": if let bot = route.bot { return .decisions(bot) }
        case "inbox": return .inbox
        default: break
        }
        return nil
    }

    /// Go where a tapped notification points.
    func open(_ route: NotifyRoute) {
        showSettings = false
        if let page = page(for: route) {
            tab = .home
            homePath = [page]
        } else if route.kind == "health" {
            tab = .health
        } else {
            tab = .home
            homePath = []
        }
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
