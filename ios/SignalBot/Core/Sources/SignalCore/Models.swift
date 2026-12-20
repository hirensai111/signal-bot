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
    public var live: Bot? { allBots.first { $0.kind == "live" } }
    public func bot(_ n: Int) -> Bot? { allBots.first { $0.n == n } }
}

public struct BotState: Decodable, Sendable, Equatable {
    public var state: String?
    public var text: String?
    public var reason: String?
    public var since: String?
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

    enum CodingKeys: String, CodingKey {
        case n, name, kind, online, error, state, label, strategy, venue, overall, balance, initial
        case openPnl = "open_pnl", today, todayPct = "today_pct", total, totalPct = "total_pct", other
        case curve, open, closed, stats, limits, components, orders, audit
    }

    public var id: Int { n }
    public var title: String { name ?? "Bot \(n)" }
    public var isOnline: Bool { online ?? false }
    public var isLive: Bool { kind == "live" }
    public var stateName: String { state?.state ?? "offline" }
    public var stateText: String { state?.text ?? "Not reachable" }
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

    enum CodingKeys: String, CodingKey {
        case id, symbol, side, units, entry, mark, stop, initialStop = "initial_stop", target, pnl, r, pct
        case value, risk, stopMode = "stop_mode", protected, protective
        case stopUpdatedAt = "stop_updated_at", timeStopAt = "time_stop_at"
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

public struct Trade: Decodable, Sendable, Identifiable {
    public var symbol: String?
    public var side: String?
    public var entry: Double?
    public var exit: Double?
    public var why: String?
    public var pnl: Double?
    public var fees: Double?
    public var r: Double?
    public var closedAt: String?

    enum CodingKeys: String, CodingKey {
        case symbol, side, entry, exit, why, pnl, fees, r, closedAt = "closed_at"
    }

    public var id: String { "\(symbol ?? "")|\(closedAt ?? "")|\(pnl ?? 0)" }
    public var coin: String { symbol ?? "—" }
    public var isLong: Bool { (side ?? "Long") == "Long" }
    public var money: Double { pnl ?? 0 }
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

public struct Alert: Decodable, Sendable {
    public var name: String?
    public var bot: String?
    public var severity: String?
    public var summary: String?
    public var since: String?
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
