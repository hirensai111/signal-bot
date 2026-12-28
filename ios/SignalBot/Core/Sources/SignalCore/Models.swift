import Foundation

// What the server's phone service (signal_bot/phone) sends. Every field is optional so a
// bot that is down, or an older server, never stops the app from decoding the rest; a
// field of an unexpected type is read as missing (see Lenient.swift).
// Money is in US dollars; the app shows rupees beside it at `usdInr`.

public struct Overview: Decodable, Sendable {
    public var generatedAt: String?
    public var usdInr: Double?
    public var nextDecision: String?
    public var bots: [Bot]?
    public var alerts: [Alert]?

    enum CodingKeys: String, CodingKey {
        case generatedAt = "generated_at", usdInr = "usd_inr", nextDecision = "next_decision", bots, alerts
    }

    public var rate: Double { usdInr ?? 85 }
    public var allBots: [Bot] { bots ?? [] }
    /// Alerts that mean something is wrong (the heartbeat left out).
    public var problems: [Alert] { (alerts ?? []).filter { !$0.isHeartbeat } }
    public var heartbeat: Alert? { (alerts ?? []).first { $0.isHeartbeat } }
    public var live: Bot? { allBots.first { $0.kind == "live" } }
    public func bot(_ n: Int) -> Bot? { allBots.first { $0.n == n } }
}

public struct BotState: Decodable, Sendable, Equatable {
    public var state: String?
    public var text: String?
    /// A plain sentence saying why (the server writes it).
    public var reason: String?
    public var since: String?
    /// When a pause ends by itself.
    public var until: String?

    /// The reason as a sentence. A server from before the reasons were written out
    /// sends a check's name ("portfolio_drawdown"); that is turned into words.
    public var sentence: String? {
        guard let reason, !reason.isEmpty else { return nil }
        if reason.contains(" ") { return reason }
        let words = reason.replacingOccurrences(of: "_", with: " ")
        return "Safety check: \(words)."
    }
}

/// Which strategy a bot runs. Bots send a small table; a plain name is read too.
public struct Strategy: Decodable, Sendable, Equatable {
    public var name: String?
    public var version: String?

    enum CodingKeys: String, CodingKey { case name, version }

    public init(from decoder: Decoder) throws {
        if let plain = try? decoder.singleValueContainer().decode(String.self) {
            name = plain
            return
        }
        let table = try decoder.container(keyedBy: CodingKeys.self)
        name = try table.decodeIfPresent(String.self, forKey: .name)
        version = try table.decodeIfPresent(String.self, forKey: .version)
    }
}

public struct Bot: Decodable, Sendable, Identifiable {
    public var n: Int
    public var name: String?
    public var kind: String?
    public var online: Bool?
    public var error: String?
    public var state: BotState?
    public var label: String?
    public var strategy: Strategy?
    public var venue: String?
    public var overall: String?
    public var balance: Double?
    public var initial: Double?
    public var openPnl: Double?
    public var today: Double?
    public var todayPct: Double?
    public var total: Double?
    public var totalPct: Double?
    public var other: Double?
    public var curve: [[Double]]?
    public var open: [Position]?
    public var closed: [Trade]?
    public var stats: Stats?
    public var limits: Limits?
    public var components: [Component]?
    public var orders: [Order]?
    public var audit: [AuditEntry]?
    /// Signals the strategy saw, newest first. Nil from a bot that doesn't report them yet.
    public var decisions: [Decision]?
    /// How far each coin is from opening a trade. Nil from a bot that doesn't report it yet.
    public var watch: Watch?

    enum CodingKeys: String, CodingKey {
        case n, name, kind, online, error, state, label, strategy, venue, overall, balance, initial
        case openPnl = "open_pnl", today, todayPct = "today_pct", total, totalPct = "total_pct", other
        case curve, open, closed, stats, limits, components, orders, audit, decisions, watch
    }

    public var id: Int { n }
    public var title: String { name ?? "Bot \(n)" }
    /// The name without its bracketed note: "Live (Old H)" is "Live".
    public var shortTitle: String { title.components(separatedBy: " (").first ?? title }
    public var isOnline: Bool { online ?? false }
    public var isLive: Bool { kind == "live" }
    public var stateName: String { state?.state ?? "offline" }
    public var stateText: String { state?.text ?? "Not reachable" }
    /// Holding new trades back by its own rule, for a set time (the pause after a run of
    /// losses). That is the bot working as designed, not a fault.
    public var isPlannedPause: Bool { stateName == "halted" && state?.until != nil }

    /// The state in a word or two, for the narrow space of a list row.
    public var stateShort: String {
        switch stateName {
        case "halted": return "Paused"
        case "waiting": return "Waiting"
        case "degraded": return "Problem"
        default: return stateText
        }
    }
    public var positions: [Position] { open ?? [] }
    public var trades: [Trade] { closed ?? [] }
    public var points: [CurvePoint] {
        (curve ?? []).compactMap { $0.count >= 2 ? CurvePoint(time: $0[0] / 1000, value: $0[1]) : nil }
    }

    /// How the bot is doing, in three tones the screens colour by.
    public var health: Health {
        switch stateName {
        case "running", "waiting": return .ok
        case "offline", "failed": return .down
        default: return .warn
        }
    }

    /// "Real money", "Paper", "Demo".
    public var kindText: String {
        switch kind {
        case "live": return "Real money"
        case "demo": return "Demo"
        default: return "Paper"
        }
    }

    /// Money at risk if every open trade hit its stop now.
    public var riskNow: Double { positions.compactMap(\.risk).reduce(0, +) }
}

public enum Health: Sendable { case ok, warn, down }

public struct CurvePoint: Sendable, Equatable {
    public var time: Double // seconds since 1970
    public var value: Double
    public init(time: Double, value: Double) { self.time = time; self.value = value }
}

public struct Position: Decodable, Sendable, Identifiable, Hashable {
    public var id: String
    public var symbol: String?
    public var side: String?
    public var units: Double?
    public var entry: Double?
    public var mark: Double?
    /// False (or missing, from an older server): `mark` is the last 4-hour close.
    public var markLive: Bool?
    public var stop: Double?
    public var initialStop: Double?
    public var target: Double?
    public var pnl: Double?
    public var r: Double?
    public var pct: Double?
    public var value: Double?
    public var risk: Double?
    public var stopMode: String?
    public var protected: Bool?
    public var protective: String?
    public var stopUpdatedAt: String?
    public var timeStopAt: String?
    public var openedAt: String?
    /// The signal that opened it (the same id as its decision).
    public var signal: String?

    enum CodingKeys: String, CodingKey {
        case id, symbol, side, units, entry, mark, markLive = "mark_live"
        case stop, initialStop = "initial_stop", target, pnl, r, pct
        case value, risk, stopMode = "stop_mode", protected, protective
        case stopUpdatedAt = "stop_updated_at", timeStopAt = "time_stop_at", openedAt = "opened_at", signal
    }

    public var coin: String { symbol ?? "—" }
    public var isLong: Bool { (side ?? "Long") == "Long" }
    public var isProtected: Bool { protected ?? false }

    /// P&L if the trade closed at this price (same units as the position).
    public func pnl(at price: Double?) -> Double? {
        guard let price, let entry, let units else { return nil }
        return (price - entry) * units * (isLong ? 1 : -1)
    }
}

/// A closed trade: its result, and the plan it was opened with when the bot recorded it.
public struct Trade: Decodable, Sendable, Identifiable, Hashable {
    public var tradeID: String?
    public var symbol: String?
    public var side: String?
    public var entry: Double?
    public var exit: Double?
    /// Why it closed, in words: "stop loss hit", "target reached".
    public var why: String?
    /// target, stop, trail, time, manual, liquidation or other.
    public var exitKind: String?
    public var pnl: Double?
    public var fees: Double?
    public var r: Double?
    public var closedAt: String?
    public var openedAt: String?
    public var heldSeconds: Double?
    public var units: Double?
    public var initialStop: Double?
    public var finalStop: Double?
    public var target: Double?
    public var stopMode: String?
    public var gross: Double?
    public var funding: Double?
    /// Money put at risk: entry to the first stop on the whole size (1R).
    public var risk: Double?
    public var pct: Double?
    /// What filling away from the planned entry price cost (negative) or saved.
    public var slippage: Double?

    enum CodingKeys: String, CodingKey {
        case tradeID = "id", symbol, side, entry, exit, why, exitKind = "exit_kind", pnl, fees, r
        case closedAt = "closed_at", openedAt = "opened_at", heldSeconds = "held_seconds", units
        case initialStop = "initial_stop", finalStop = "final_stop", target, stopMode = "stop_mode"
        case gross, funding, risk, pct, slippage
    }

    public var id: String { tradeID ?? "\(symbol ?? "")|\(closedAt ?? "")|\(pnl ?? 0)" }
    public var coin: String { symbol ?? "—" }
    public var isLong: Bool { (side ?? "Long") == "Long" }
    public var money: Double { pnl ?? 0 }
    public var won: Bool { money > 0 }
    /// The stop that was in force at the close (a trailed stop, else the first one).
    public var lastStop: Double? { finalStop ?? initialStop }
    public var stopMoved: Bool {
        guard let a = initialStop, let b = finalStop else { return false }
        return abs(a - b) > abs(a) * 1e-9
    }

    /// P&L if the whole size had closed at this price.
    public func pnl(at price: Double?) -> Double? {
        guard let price, let entry, let units else { return nil }
        return (price - entry) * units * (isLong ? 1 : -1)
    }

    /// The same, in units of the money risked.
    public func r(at price: Double?) -> Double? {
        guard let money = pnl(at: price), let risk, risk > 0 else { return nil }
        return money / risk
    }
}

/// One signal the strategy saw at a 4-hour close, and what the bot did with it.
public struct Decision: Decodable, Sendable, Identifiable, Hashable {
    public var decisionID: String?
    public var symbol: String?
    public var side: String?
    /// The 4-hour close it was decided at.
    public var at: String?
    /// taken, refused (the bot's own rules said no) or missed (the order went out, no trade came of it).
    public var outcome: String?
    /// For a taken one: placing, open, closed or checking.
    public var state: String?
    /// Why it was refused or missed, to finish the sentence "Passed on it: ...".
    public var why: String?
    public var rank: Int?
    public var of: Int?
    public var riskPct: Double?
    public var entry: Double?
    public var stop: Double?
    public var target: Double?

    enum CodingKeys: String, CodingKey {
        case decisionID = "id", symbol, side, at, outcome, state, why, rank, of, riskPct = "risk_pct", entry, stop, target
    }

    public var id: String { decisionID ?? "\(symbol ?? "")|\(at ?? "")|\(side ?? "")" }
    public var isLong: Bool { (side ?? "Long") == "Long" }
    public var wasTaken: Bool { outcome == "taken" }
}

/// Each coin's distance from the price that would open a trade, nearest first.
public struct Watch: Decodable, Sendable {
    /// The 4-hour close the prices are from.
    public var asOf: String?
    /// When set, a breakout also needs this many times the usual volume.
    public var volumeMult: Double?
    public var lookback: Int?
    public var coins: [WatchCoin]?

    enum CodingKeys: String, CodingKey { case asOf = "as_of", volumeMult = "volume_mult", lookback, coins }
    public var all: [WatchCoin] { coins ?? [] }
}

public struct WatchCoin: Decodable, Sendable, Identifiable, Hashable {
    public var symbol: String?
    public var close: Double?
    /// A close above this opens a long.
    public var longAt: Double?
    /// A close below this opens a short. Nil when the strategy takes no shorts.
    public var shortAt: Double?
    public var longGapPct: Double?
    public var shortGapPct: Double?
    /// The smaller of the two gaps, and which side it is.
    public var gapPct: Double?
    public var side: String?
    public var ready: Bool?
    /// The bot is already in a trade on this coin, so it won't open another.
    public var held: Bool?

    enum CodingKeys: String, CodingKey {
        case symbol, close, longAt = "long_at", shortAt = "short_at", longGapPct = "long_gap_pct"
        case shortGapPct = "short_gap_pct", gapPct = "gap_pct", side, ready, held
    }

    public var id: String { symbol ?? "coin" }
    public var isReady: Bool { ready ?? false }
    public var isHeld: Bool { held ?? false }
    public var nearestIsLong: Bool { (side ?? "Long") == "Long" }
    /// The price the next close has to pass, on the nearer side.
    public var trigger: Double? { nearestIsLong ? longAt : shortAt }
}

public struct Stats: Decodable, Sendable {
    public var count: Int?
    public var wins: Int?
    public var losses: Int?
    public var winRate: Double?
    public var won: Double?
    public var lost: Double?
    public var avgWin: Double?
    public var avgLoss: Double?
    public var net: Double?
    public var fees: Double?
    public var totalR: Double?

    enum CodingKeys: String, CodingKey {
        case count, wins, losses, winRate = "win_rate", won, lost, avgWin = "avg_win", avgLoss = "avg_loss"
        case net, fees, totalR = "total_r"
    }
}

public struct Limits: Decodable, Sendable {
    public var openRiskPct: Double?
    public var maxOpenRiskPct: Double?
    public var positions: Int?
    public var maxPositions: Int?
    public var lossStreak: Int?
    public var lossPauseAfter: Int?
    public var lossPauseHours: Double?
    public var lossPauseUntil: String?
    public var drawdownPct: Double?
    public var drawdownReducePct: Double?
    public var drawdownHaltPct: Double?
    public var peakEquity: Double?
    public var entriesAllowed: Bool?

    enum CodingKeys: String, CodingKey {
        case openRiskPct = "open_risk_pct", maxOpenRiskPct = "max_open_risk_pct", positions
        case maxPositions = "max_positions", lossStreak = "loss_streak", lossPauseAfter = "loss_pause_after"
        case lossPauseHours = "loss_pause_hours", lossPauseUntil = "loss_pause_until"
        case drawdownPct = "drawdown_pct", drawdownReducePct = "drawdown_reduce_pct"
        case drawdownHaltPct = "drawdown_halt_pct", peakEquity = "peak_equity", entriesAllowed = "entries_allowed"
    }
}

public struct Component: Decodable, Sendable, Identifiable {
    public var name: String?
    public var status: String?
    public var detail: String?
    public var id: String { name ?? "component" }
    public var isHealthy: Bool { status == "healthy" }
}

public struct Order: Decodable, Sendable, Identifiable {
    public var orderID: String?
    public var symbol: String?
    public var side: String?
    public var state: String?
    public var price: Double?
    public var reason: String?
    public var at: String?

    enum CodingKeys: String, CodingKey { case orderID = "id", symbol, side, state, price, reason, at }
    public var id: String { "\(orderID ?? "")|\(at ?? "")|\(state ?? "")" }
}

public struct AuditEntry: Decodable, Sendable {
    public var at: String?
    public var actor: String?
    public var action: String?
    public var reason: String?
    public var succeeded: Bool?

    /// "stopped", "restarted" or the raw action.
    public var verb: String {
        switch action {
        case "halt": return "stopped"
        case "resume": return "restarted"
        default: return (action ?? "changed").replacingOccurrences(of: "_", with: " ")
        }
    }
}

public struct Alert: Decodable, Sendable, Identifiable {
    public var id: String { "\(name ?? "")|\(bot ?? "")|\(since ?? "")" }
    public var name: String?
    public var bot: String?
    public var botN: Int?
    public var severity: String?
    public var summary: String?
    /// What to do about it, from the alert rule.
    public var action: String?
    public var since: String?
    public var heartbeat: Bool?

    enum CodingKeys: String, CodingKey {
        case name, bot, botN = "bot_n", severity, summary, action, since, heartbeat
    }

    /// The always-on "alerting is alive" signal: proof the alerts work, not a problem.
    public var isHeartbeat: Bool { heartbeat ?? (severity == "none") }
}

public struct Candle: Sendable, Equatable {
    public var time: Double
    public var open: Double
    public var high: Double
    public var low: Double
    public var close: Double

    public init(time: Double, open: Double, high: Double, low: Double, close: Double) {
        self.time = time; self.open = open; self.high = high; self.low = low; self.close = close
    }
}

public struct CandleReply: Decodable, Sendable {
    public var symbol: String?
    public var resolution: String?
    public var candles: [[Double]]?
    public var error: String?

    public var bars: [Candle] {
        (candles ?? []).compactMap { c in
            c.count >= 5 ? Candle(time: c[0], open: c[1], high: c[2], low: c[3], close: c[4]) : nil
        }
    }
}

/// The answer from Stop or Restart for one bot.
public struct ControlReply: Decodable, Sendable {
    public var error: String?
}

public enum Decoding {
    public static func overview(_ data: Data) throws -> Overview {
        try JSONDecoder().decode(Overview.self, from: data)
    }

    public static func candles(_ data: Data) throws -> CandleReply {
        try JSONDecoder().decode(CandleReply.self, from: data)
    }
}

// MARK: - Notifications (the server's notifier, reached through /api/notify)

/// Where a notification leads when it is tapped.
public struct NotifyRoute: Decodable, Sendable, Equatable, Hashable {
    /// trade, position, bot, decisions, inbox, health or home.
    public var kind: String?
    public var bot: Int?
    public var id: String?

    public init(kind: String?, bot: Int? = nil, id: String? = nil) {
        self.kind = kind
        self.bot = bot
        self.id = id
    }

    /// From a push notification's own data (`userInfo["route"]`).
    public init?(payload: Any?) {
        guard let dict = payload as? [String: Any], let kind = dict["kind"] as? String else { return nil }
        self.kind = kind
        bot = (dict["bot"] as? Int) ?? (dict["bot"] as? NSNumber)?.intValue
        id = dict["id"] as? String
    }
}

/// One notification the server sent, as the app's inbox lists it.
public struct NotifyEvent: Decodable, Sendable, Identifiable, Hashable {
    public var id: String
    public var kind: String?
    public var bot: Int?
    public var title: String?
    public var body: String?
    public var at: String?
    public var safety: Bool?
    public var route: NotifyRoute?

    public var isSafety: Bool { safety ?? false }
}

/// What this phone wants to be told. The same names and defaults as the server's.
public struct NotifyPrefs: Codable, Sendable, Equatable {
    public var liveOpened = true
    public var liveClosed = true
    public var liveMissed = true
    public var livePassed = false
    public var paperTrades = false
    public var dailySummary = true
    public var summaryTime = "21:00"
    public var quiet = true
    public var quietFrom = "23:00"
    public var quietTo = "07:00"

    enum CodingKeys: String, CodingKey {
        case liveOpened = "live_opened", liveClosed = "live_closed", liveMissed = "live_missed"
        case livePassed = "live_passed", paperTrades = "paper_trades", dailySummary = "daily_summary"
        case summaryTime = "summary_time", quiet, quietFrom = "quiet_from", quietTo = "quiet_to"
    }

    public init() {}

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let d = NotifyPrefs()
        liveOpened = try c.decodeIfPresent(Bool.self, forKey: .liveOpened) ?? d.liveOpened
        liveClosed = try c.decodeIfPresent(Bool.self, forKey: .liveClosed) ?? d.liveClosed
        liveMissed = try c.decodeIfPresent(Bool.self, forKey: .liveMissed) ?? d.liveMissed
        livePassed = try c.decodeIfPresent(Bool.self, forKey: .livePassed) ?? d.livePassed
        paperTrades = try c.decodeIfPresent(Bool.self, forKey: .paperTrades) ?? d.paperTrades
        dailySummary = try c.decodeIfPresent(Bool.self, forKey: .dailySummary) ?? d.dailySummary
        summaryTime = try c.decodeIfPresent(String.self, forKey: .summaryTime) ?? d.summaryTime
        quiet = try c.decodeIfPresent(Bool.self, forKey: .quiet) ?? d.quiet
        quietFrom = try c.decodeIfPresent(String.self, forKey: .quietFrom) ?? d.quietFrom
        quietTo = try c.decodeIfPresent(String.self, forKey: .quietTo) ?? d.quietTo
    }
}

/// Any answer from the notifier: each request fills the parts it is about.
public struct NotifyReply: Decodable, Sendable {
    public var prefs: NotifyPrefs?
    /// The server has Apple's push key, so it can send.
    public var configured: Bool?
    public var devices: Int?
    public var lastError: String?
    public var events: [NotifyEvent]?
    public var ok: Bool?
    public var reason: String?
    public var error: String?

    enum CodingKeys: String, CodingKey {
        case prefs, configured, devices, lastError = "last_error", events, ok, reason, error
    }
}

extension Decoding {
    public static func notify(_ data: Data) throws -> NotifyReply {
        try JSONDecoder().decode(NotifyReply.self, from: data)
    }
}

extension Clock {
    /// "21:00" as hours and minutes, or nil if it is not a time of day.
    public static func clockParts(_ text: String) -> (hour: Int, minute: Int)? {
        let parts = text.split(separator: ":").compactMap { Int($0) }
        guard parts.count == 2, (0..<24).contains(parts[0]), (0..<60).contains(parts[1]) else { return nil }
        return (parts[0], parts[1])
    }

    public static func clockText(hour: Int, minute: Int) -> String {
        String(format: "%02d:%02d", hour, minute)
    }
}
