import Foundation

/// Money: rupees first (Indian grouping), dollars beside. The bots count in dollars and
/// Delta India converts at a fixed rate, so every rupee figure is dollars x rate.
public enum Money {
    public static func inr(_ usd: Double?, rate: Double, sign: Bool = false) -> String {
        guard let usd, usd.isFinite else { return "—" }
        let v = usd * rate
        let a = abs(v)
        let decimals = a > 0 && a < 100 ? 2 : 0
        let text = String(format: "%.\(decimals)f", a)
        let zero = String(format: "%.\(decimals)f", 0.0)
        let parts = text.split(separator: ".", omittingEmptySubsequences: false)
        var body = indianGrouping(String(parts[0]))
        if parts.count > 1 { body += "." + parts[1] }
        return prefix(v, sign: sign, isZero: text == zero) + "₹" + body
    }

    public static func usd(_ v: Double?, sign: Bool = false, price: Bool = false) -> String {
        guard let v, v.isFinite else { return "—" }
        let a = abs(v)
        let decimals = price && a > 0 && a < 1 ? 4 : 2
        let text = String(format: "%.\(decimals)f", a)
        let zero = String(format: "%.\(decimals)f", 0.0)
        let parts = text.split(separator: ".", omittingEmptySubsequences: false)
        let body = westernGrouping(String(parts[0])) + (parts.count > 1 ? "." + parts[1] : "")
        return prefix(v, sign: sign, isZero: text == zero) + "$" + body
    }

    /// For chart scales: ₹1.24L, ₹8.7k.
    public static func inrShort(_ usd: Double, rate: Double) -> String {
        let r = usd * rate
        switch abs(r) {
        case 1e7...: return "₹" + String(format: "%.2fCr", r / 1e7)
        case 1e5...: return "₹" + String(format: "%.2fL", r / 1e5)
        case 1e3...: return "₹" + String(format: "%.1fk", r / 1e3)
        default: return "₹" + String(format: "%.0f", r)
        }
    }

    public static func usdShort(_ v: Double) -> String {
        if abs(v) >= 1e4 { return "$" + String(format: "%.1fk", v / 1e3) }
        return "$" + westernGrouping(String(format: "%.0f", abs(v)))
    }

    public static func pct(_ v: Double?, sign: Bool = true) -> String {
        guard let v, v.isFinite else { return "—" }
        let text = String(format: "%.2f", abs(v))
        return prefix(v, sign: sign, isZero: text == "0.00") + text + "%"
    }

    public static func r(_ v: Double?) -> String {
        guard let v, v.isFinite else { return "—" }
        let text = String(format: "%.2f", abs(v))
        return (v < 0 && text != "0.00" ? "−" : "+") + text + "R"
    }

    static func prefix(_ v: Double, sign: Bool, isZero: Bool) -> String {
        if isZero { return "" }
        if v < 0 { return "−" }
        return sign ? "+" : ""
    }

    /// 1234567 -> 12,34,567
    public static func indianGrouping(_ digits: String) -> String {
        guard digits.count > 3 else { return digits }
        let tail = String(digits.suffix(3))
        var head = String(digits.dropLast(3))
        var groups: [String] = []
        while head.count > 2 {
            groups.insert(String(head.suffix(2)), at: 0)
            head = String(head.dropLast(2))
        }
        if !head.isEmpty { groups.insert(head, at: 0) }
        return (groups + [tail]).joined(separator: ",")
    }

    static func westernGrouping(_ digits: String) -> String {
        var out: [String] = []
        var rest = digits
        while rest.count > 3 {
            out.insert(String(rest.suffix(3)), at: 0)
            rest = String(rest.dropLast(3))
        }
        out.insert(rest, at: 0)
        return out.joined(separator: ",")
    }
}

/// Times, always shown in India time.
public enum Clock {
    public static let ist = TimeZone(identifier: "Asia/Kolkata") ?? TimeZone(secondsFromGMT: 19800)!

    /// Python's isoformat (with microseconds and an offset) or a plain ISO 8601 time.
    public static func parse(_ text: String?) -> Date? {
        guard var s = text, !s.isEmpty else { return nil }
        if let dot = s.firstIndex(of: ".") {
            var end = s.index(after: dot)
            while end < s.endIndex, s[end].isNumber { end = s.index(after: end) }
            s.removeSubrange(dot..<end)
        }
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        return f.date(from: s)
    }

    private static func format(_ date: Date, _ pattern: String) -> String {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_GB")
        f.timeZone = ist
        f.dateFormat = pattern
        return f.string(from: date)
    }

    /// "20 Dec, 23:08" or "20 Dec".
    public static func when(_ text: String?, time: Bool = true) -> String {
        guard let d = parse(text) else { return "—" }
        return when(d, time: time)
    }

    public static func when(_ date: Date, time: Bool = true) -> String {
        format(date, time ? "d MMM, HH:mm" : "d MMM")
    }

    /// "23:08"
    public static func time(_ text: String?) -> String {
        guard let d = parse(text) else { return "—" }
        return format(d, "HH:mm")
    }

    public static func time(_ date: Date) -> String { format(date, "HH:mm") }
}

/// The time ranges the balance chart offers.
public enum ChartRange: String, CaseIterable, Sendable {
    case day = "1D", week = "1W", month = "1M", all = "All"

    var seconds: Double? {
        switch self {
        case .day: return 86400
        case .week: return 7 * 86400
        case .month: return 30 * 86400
        case .all: return nil
        }
    }

    /// The part of the curve inside this range, starting from the value it had at the range's start.
    public func cut(_ points: [CurvePoint]) -> [CurvePoint] {
        guard let span = seconds, let last = points.last else { return points }
        let from = last.time - span
        let inside = points.filter { $0.time >= from }
        if let before = points.last(where: { $0.time < from }) {
            return [CurvePoint(time: from, value: before.value)] + inside
        }
        return inside
    }
}

public enum Insights {
    /// The biggest fall from a high, in dollars (negative) and percent.
    public static func biggestDip(_ points: [CurvePoint]) -> (amount: Double, pct: Double) {
        var peak = -Double.infinity
        var worst = 0.0
        var worstPct = 0.0
        for p in points {
            peak = max(peak, p.value)
            if peak > 0, p.value - peak < worst {
                worst = p.value - peak
                worstPct = (p.value / peak - 1) * 100
            }
        }
        return (worst, worstPct)
    }

    public struct Holder: Sendable {
        public var bot: Int
        public var position: Position
    }

    /// Open positions across bots, one row per coin and side, the live bot's first.
    public struct Group: Identifiable, Sendable {
        public var coin: String
        public var isLong: Bool
        public var holders: [Holder]
        public var id: String { "\(coin)|\(isLong)" }
        public var lead: Holder { holders[0] }
    }

    public static func groups(_ overview: Overview) -> [Group] {
        var byKey: [String: Group] = [:]
        let liveN = overview.live?.n
        for b in overview.allBots {
            for p in b.positions {
                var coin = p.coin // Binance says BTCUSDT, Delta BTCUSD: the same coin
                if coin.hasSuffix("USDT") { coin.removeLast() }
                let key = "\(coin)|\(p.isLong)"
                var g = byKey[key] ?? Group(coin: p.coin, isLong: p.isLong, holders: [])
                g.holders.append(Holder(bot: b.n, position: p))
                byKey[key] = g
            }
        }
        return byKey.values
            .map { g -> Group in
                var g = g
                g.holders.sort { a, b in
                    if (a.bot == liveN) != (b.bot == liveN) { return a.bot == liveN }
                    return a.bot < b.bot
                }
                return g
            }
            .sorted { $0.coin < $1.coin }
    }

    /// Closed trades of the chosen bot (nil: every bot), newest first.
    public static func trades(_ overview: Overview, bot: Int?) -> [Trade] {
        overview.allBots
            .filter { bot == nil || $0.n == bot }
            .flatMap(\.trades)
            .sorted { ($0.closedAt ?? "") > ($1.closedAt ?? "") }
    }

    /// Bots not running normally plus firing alerts.
    public static func problemCount(_ overview: Overview) -> Int {
        overview.allBots.filter { $0.health != .ok }.count + (overview.alerts?.count ?? 0)
    }

    public struct AuditRow: Sendable {
        public var bot: String
        public var entry: AuditEntry
    }

    /// Everyone's stops and restarts, newest first.
    public static func audit(_ overview: Overview) -> [AuditRow] {
        overview.allBots
            .flatMap { b in (b.audit ?? []).map { AuditRow(bot: b.title, entry: $0) } }
            .sorted { ($0.entry.at ?? "") > ($1.entry.at ?? "") }
    }
}
