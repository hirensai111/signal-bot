import Foundation

// How trades played out: the history's numbers, and one trade's path from entry to exit.
// All of it is plain arithmetic on what the server sends, so it is tested on Linux.

/// A closed trade together with the bot that took it.
public struct TradeRef: Identifiable, Sendable, Hashable {
    public var bot: Int
    public var trade: Trade
    public var id: String { "\(bot)|\(trade.id)" }

    public init(bot: Int, trade: Trade) {
        self.bot = bot
        self.trade = trade
    }
}

public enum ResultFilter: String, CaseIterable, Sendable {
    case all = "All", won = "Won", lost = "Lost"
}

/// The history's summary. A trade that made nothing counts as lost, as the bots count it.
public struct TradeStats: Sendable, Equatable {
    public var count = 0
    public var wins = 0
    public var losses = 0
    public var net = 0.0
    public var won = 0.0
    public var lost = 0.0
    public var fees = 0.0
    public var totalR = 0.0
    var rCount = 0
    var holdTotal = 0.0
    var holdCount = 0
    public var best: TradeRef?
    public var worst: TradeRef?
    public var longestWins = 0
    public var longestLosses = 0
    /// The run the history ends on: +3 is three wins in a row, −2 two losses.
    public var streak = 0

    public var winRate: Double? { count > 0 ? Double(wins) / Double(count) * 100 : nil }
    public var averageWin: Double? { wins > 0 ? won / Double(wins) : nil }
    public var averageLoss: Double? { losses > 0 ? lost / Double(losses) : nil }
    /// What one trade made on average, in units of the money it risked.
    public var averageR: Double? { rCount > 0 ? totalR / Double(rCount) : nil }
    /// Money won for every 1 lost.
    public var profitFactor: Double? { lost < 0 ? won / -lost : nil }
    public var averageHold: Double? { holdCount > 0 ? holdTotal / Double(holdCount) : nil }
}

public struct CoinStat: Identifiable, Sendable, Equatable {
    public var coin: String
    public var count = 0
    public var wins = 0
    public var net = 0.0
    public var totalR = 0.0
    public var id: String { coin }
}

public struct TradeMonth: Identifiable, Sendable {
    public var key: String
    public var title: String
    public var net = 0.0
    public var trades: [TradeRef] = []
    public var id: String { key }
}

/// Something a bot did lately: opened a trade that is still open, or closed one.
public struct Activity: Identifiable, Sendable {
    public enum Kind: Sendable { case opened, closed }
    public var kind: Kind
    public var bot: Int
    public var coin: String
    public var isLong: Bool
    public var at: Date
    public var position: Position?
    public var trade: TradeRef?
    public var id: String { "\(kind)|\(bot)|\(position?.id ?? trade?.id ?? "")" }
}

/// Which candles to ask the server for to draw one trade.
public struct CandleWindow: Sendable, Equatable {
    public var resolution: String
    public var start: Int
    public var end: Int
    public var step: Double { CandleWindow.steps.first { $0.name == resolution }?.seconds ?? 3600 }

    static let steps: [(name: String, seconds: Double)] = [("15m", 900), ("1h", 3600), ("4h", 14400), ("1d", 86400)]

    /// "15-minute", "Hourly", "4-hour", "Daily".
    public var name: String {
        switch resolution {
        case "15m": return "15-minute"
        case "1h": return "Hourly"
        case "4h": return "4-hour"
        default: return "Daily"
        }
    }
}

/// A point on a trade's way: the furthest it went for or against.
public struct Excursion: Sendable, Equatable {
    public var price: Double
    public var time: Double
    public var money: Double?
    public var r: Double?
}

public struct TradeStory: Sendable, Equatable {
    public var best: Excursion?
    public var worst: Excursion?
    /// How much of the best open profit the close kept, 0 to 1. Nil when there was none.
    public var kept: Double?
}

extension Insights {
    /// Binance says BTCUSDT, Delta BTCUSD: the same coin.
    public static func coinKey(_ symbol: String?) -> String {
        guard var coin = symbol, !coin.isEmpty else { return "—" }
        if coin.hasSuffix("USDT") { coin.removeLast() }
        return coin
    }

    /// Closed trades, newest first, narrowed to a bot, a coin or a result.
    public static func trades(_ overview: Overview, bot: Int? = nil, coin: String? = nil,
                              result: ResultFilter = .all) -> [TradeRef] {
        overview.allBots
            .filter { bot == nil || $0.n == bot }
            .flatMap { b in b.trades.map { TradeRef(bot: b.n, trade: $0) } }
            .filter { coin == nil || coinKey($0.trade.symbol) == coin }
            .filter { ref in
                switch result {
                case .all: return true
                case .won: return ref.trade.won
                case .lost: return !ref.trade.won
                }
            }
            .sorted { ($0.trade.closedAt ?? "") > ($1.trade.closedAt ?? "") }
    }

    public static func stats(_ trades: [TradeRef]) -> TradeStats {
        var s = TradeStats()
        var run = 0
        for ref in trades.sorted(by: { ($0.trade.closedAt ?? "") < ($1.trade.closedAt ?? "") }) {
            let t = ref.trade
            s.count += 1
            s.net += t.money
            s.fees += t.fees ?? 0
            if let r = t.r { s.totalR += r; s.rCount += 1 }
            if let held = t.heldSeconds { s.holdTotal += held; s.holdCount += 1 }
            if t.won {
                s.wins += 1
                s.won += t.money
                run = run > 0 ? run + 1 : 1
                s.longestWins = max(s.longestWins, run)
            } else {
                s.losses += 1
                s.lost += t.money
                run = run < 0 ? run - 1 : -1
                s.longestLosses = max(s.longestLosses, -run)
            }
            if s.best == nil || t.money > (s.best?.trade.money ?? 0) { s.best = ref }
            if s.worst == nil || t.money < (s.worst?.trade.money ?? 0) { s.worst = ref }
        }
        s.streak = run
        return s
    }

    /// Results coin by coin, the best earner first.
    public static func byCoin(_ trades: [TradeRef]) -> [CoinStat] {
        var byKey: [String: CoinStat] = [:]
        for ref in trades {
            let key = coinKey(ref.trade.symbol)
            var c = byKey[key] ?? CoinStat(coin: key)
            c.count += 1
            c.net += ref.trade.money
            c.totalR += ref.trade.r ?? 0
            if ref.trade.won { c.wins += 1 }
            byKey[key] = c
        }
        return byKey.values.sorted { $0.net != $1.net ? $0.net > $1.net : $0.coin < $1.coin }
    }

    /// Trades month by month (India time), the newest month first.
    public static func months(_ trades: [TradeRef]) -> [TradeMonth] {
        var order: [String] = []
        var byKey: [String: TradeMonth] = [:]
        for ref in trades {
            let label = Clock.parse(ref.trade.closedAt).map(Clock.month) ?? (key: "", title: "Date not recorded")
            if byKey[label.key] == nil {
                byKey[label.key] = TradeMonth(key: label.key, title: label.title)
                order.append(label.key)
            }
            byKey[label.key]?.net += ref.trade.money
            byKey[label.key]?.trades.append(ref)
        }
        return order.sorted(by: >).compactMap { byKey[$0] }
    }

    /// The latest opens (of trades still open) and closes across every bot, newest first.
    public static func activity(_ overview: Overview, limit: Int = 6) -> [Activity] {
        var out: [Activity] = []
        for b in overview.allBots {
            for p in b.positions {
                guard let at = Clock.parse(p.openedAt) else { continue }
                out.append(Activity(kind: .opened, bot: b.n, coin: coinKey(p.symbol), isLong: p.isLong, at: at, position: p))
            }
            for t in b.trades.prefix(limit) {
                guard let at = Clock.parse(t.closedAt) else { continue }
                out.append(Activity(kind: .closed, bot: b.n, coin: coinKey(t.symbol), isLong: t.isLong, at: at,
                                    trade: TradeRef(bot: b.n, trade: t)))
            }
        }
        return Array(out.sorted { $0.at != $1.at ? $0.at > $1.at : $0.id < $1.id }.prefix(limit))
    }

    // MARK: One trade's path

    /// The candles that show a trade whole: some room before the entry and after the
    /// exit, in the finest size that keeps the chart readable.
    public static func window(opened: Date?, closed: Date, now: Date) -> CandleWindow {
        let close = closed.timeIntervalSince1970
        let limit = now.timeIntervalSince1970
        func snap(_ resolution: String, _ step: Double, _ from: Double, _ to: Double) -> CandleWindow {
            let start = (from / step).rounded(.down) * step
            // never past the candle that is forming now, and the same answer all through it
            let latest = max((limit / step).rounded(.down) * step + step, (close / step).rounded(.up) * step)
            let end = min((to / step).rounded(.up) * step, latest)
            return CandleWindow(resolution: resolution, start: Int(start), end: Int(end))
        }
        guard let open = opened?.timeIntervalSince1970, open < close else {
            // when it opened is unknown: the eight days up to the close, in 4-hour candles
            return snap("4h", 14400, close - 50 * 14400, close + 10 * 14400)
        }
        let held = close - open
        for (name, step) in CandleWindow.steps {
            let pad = max(held * 0.35, 8 * step)
            if (held + 2 * pad) / step <= 160 || name == "1d" {
                return snap(name, step, max(open - pad, close - 420 * step), close + pad)
            }
        }
        return snap("1d", 86400, open, close)
    }

    /// The furthest a trade went for and against between two times, read off candles.
    ///
    /// A candle that straddles the entry or the exit also holds prices from outside the
    /// trade, so the reading is clamped to what could have happened while it was open:
    /// never past the target (it would have closed there) nor past the widest stop.
    public static func story(isLong: Bool, entry: Double, units: Double?, risk: Double?,
                             opened: Double, closed: Double, exit: Double?,
                             target: Double?, stop: Double?,
                             candles: [Candle], step: Double) -> TradeStory {
        let sign: Double = isLong ? 1 : -1
        func gain(_ price: Double) -> Double { (price - entry) * sign }
        func point(_ price: Double, _ time: Double) -> Excursion {
            let money = units.map { gain(price) * $0 }
            let r: Double? = {
                guard let money, let risk, risk > 0 else { return nil }
                return money / risk
            }()
            return Excursion(price: price, time: time, money: money, r: r)
        }
        var best = point(entry, opened)
        var worst = best
        func consider(_ price: Double, _ time: Double) {
            var p = price
            if let target, gain(p) > gain(target) { p = target }
            if let stop, gain(p) < gain(stop) { p = stop }
            if gain(p) > gain(best.price) { best = point(p, time) }
            if gain(p) < gain(worst.price) { worst = point(p, time) }
        }
        var seen = false
        for c in candles where c.time + step > opened && c.time < closed {
            seen = true
            let at = min(max(c.time + step / 2, opened), closed)
            consider(isLong ? c.high : c.low, at)
            consider(isLong ? c.low : c.high, at)
        }
        guard seen else { return TradeStory() }
        if let exit {
            if gain(exit) > gain(best.price) { best = point(exit, closed) }
            if gain(exit) < gain(worst.price) { worst = point(exit, closed) }
        }
        var kept: Double?
        if let exit, gain(best.price) > abs(entry) * 1e-6 {
            kept = min(1, max(0, gain(exit) / gain(best.price)))
        }
        return TradeStory(best: best, worst: worst, kept: kept)
    }

    public static func story(_ trade: Trade, candles: [Candle], step: Double) -> TradeStory? {
        guard let entry = trade.entry, let opened = Clock.parse(trade.openedAt),
              let closed = Clock.parse(trade.closedAt) else { return nil }
        let stops = [trade.initialStop, trade.finalStop].compactMap { $0 }
        let widest = trade.isLong ? stops.min() : stops.max()
        let story = Insights.story(isLong: trade.isLong, entry: entry, units: trade.units, risk: trade.risk,
                                   opened: opened.timeIntervalSince1970, closed: closed.timeIntervalSince1970,
                                   exit: trade.exit, target: trade.target, stop: widest,
                                   candles: candles, step: step)
        return story.best == nil ? nil : story
    }

    /// The same for a trade that is still open, up to now.
    public static func story(_ position: Position, candles: [Candle], step: Double, now: Date) -> TradeStory? {
        guard let entry = position.entry, let opened = Clock.parse(position.openedAt),
              let first = candles.first, first.time <= opened.timeIntervalSince1970 else { return nil }
        let stops = [position.initialStop, position.stop].compactMap { $0 }
        let widest = position.isLong ? stops.min() : stops.max()
        let risk: Double? = {
            guard let stop = position.initialStop, let units = position.units else { return nil }
            return abs(entry - stop) * units
        }()
        let story = Insights.story(isLong: position.isLong, entry: entry, units: position.units, risk: risk,
                                   opened: opened.timeIntervalSince1970, closed: now.timeIntervalSince1970,
                                   exit: position.mark, target: position.target, stop: widest,
                                   candles: candles, step: step)
        return story.best == nil ? nil : story
    }

    /// One or two plain sentences on how a closed trade went.
    public static func verdict(_ trade: Trade, story: TradeStory?) -> String {
        let after = trade.heldSeconds.map { " after \(Clock.spanWords($0))" } ?? ""
        var first: String
        switch trade.exitKind {
        case "target": first = "Reached its target\(after)."
        case "stop": first = "Stopped out\(after)."
        case "trail": first = "The trailing stop closed it\(trade.won ? " in profit" : "")\(after)."
        case "time": first = "Closed at its time limit\(after)."
        case "manual": first = "Closed by hand\(after)."
        case "liquidation": first = "Liquidated by the exchange\(after)."
        default: first = "Closed\(after)."
        }
        guard let story else { return first }
        if trade.won {
            if trade.exitKind == "trail", let kept = story.kept, let best = story.best?.r, best >= 0.3 {
                first += " It kept \(Int((kept * 100).rounded()))% of its best open profit (\(Money.r(best)))."
            } else if let worst = story.worst?.r {
                first += worst <= -0.3
                    ? " It was down \(Money.r(worst)) at its worst before coming good."
                    : " It hardly went against the trade: \(Money.r(worst)) at its worst."
            }
        } else if let best = story.best?.r {
            first += best >= 0.3
                ? " It was up \(Money.r(best)) at its best before turning back."
                : " It never got going: \(Money.r(best)) was the best it reached."
        }
        return first
    }
}

// MARK: - Comparing bots

/// One bot's balance as percent change, for drawing several bots on one scale.
public struct CompareSeries: Identifiable, Sendable {
    public var bot: Int
    public var name: String
    public var isLive: Bool
    /// Time, and percent change since `since`.
    public var points: [CurvePoint]
    /// When this bot's line starts: the range's start, or later if the bot is newer.
    public var since: Double
    public var change: Double
    /// The biggest fall from a high inside the range, in percent (negative).
    public var dip: Double
    public var stats: TradeStats
    public var id: Int { bot }
}

// MARK: - Calendar

/// One day's closed trades.
public struct DayResult: Identifiable, Sendable, Equatable {
    public var key: String
    public var day: Int
    public var net = 0.0
    public var count = 0
    public var wins = 0
    public var id: String { key }
}

/// A month laid out Monday to Sunday; nil cells are the days of other months.
public struct MonthGrid: Sendable {
    public var key: String
    public var title: String
    public var weeks: [[DayResult?]]
    public var net: Double
    public var count: Int
    public var wins: Int
    /// The largest day result in the month, either way: the scale for the colours.
    public var largest: Double
    public func weekNet(_ week: Int) -> Double { weeks[week].compactMap { $0?.net }.reduce(0, +) }
    public func weekCount(_ week: Int) -> Int { weeks[week].compactMap { $0?.count }.reduce(0, +) }
}

// MARK: - Decisions

/// What a bot did at one 4-hour close.
public struct DecisionBar: Identifiable, Sendable {
    public var key: String
    public var at: Date?
    public var decisions: [Decision]
    /// Closes after this one, up to the next listed (or now), at which no coin broke out.
    public var quietAfter: Int
    public var id: String { key }
}

extension Insights {
    /// Every bot's balance as percent change over the range, each from the range's
    /// start or from its own first reading if it is newer than that.
    public static func compare(_ overview: Overview, range: ChartRange) -> [CompareSeries] {
        overview.allBots.compactMap { bot in
            let cut = range.cut(bot.points)
            guard cut.count >= 2, let base = cut.first?.value, base > 0 else { return nil }
            let points = cut.map { CurvePoint(time: $0.time, value: ($0.value / base - 1) * 100) }
            let since = cut[0].time
            let inRange = bot.trades
                .filter { (Clock.parse($0.closedAt)?.timeIntervalSince1970 ?? -1) >= since }
                .map { TradeRef(bot: bot.n, trade: $0) }
            return CompareSeries(bot: bot.n, name: bot.shortTitle, isLive: bot.isLive, points: points, since: since,
                                 change: points.last?.value ?? 0, dip: biggestDip(cut).pct, stats: stats(inRange))
        }
    }

    private static var indiaCalendar: Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = Clock.ist
        calendar.firstWeekday = 2 // Monday
        return calendar
    }

    /// The months a calendar can show: from the first trade's month to this month, newest first.
    public static func calendarMonths(_ trades: [TradeRef], now: Date) -> [String] {
        let calendar = indiaCalendar
        let dates = trades.compactMap { Clock.parse($0.trade.closedAt) }
        var month = calendar.dateInterval(of: .month, for: now)?.start ?? now
        let first = dates.min().flatMap { calendar.dateInterval(of: .month, for: $0)?.start } ?? month
        var out: [String] = []
        while month >= first, out.count < 120 {
            out.append(Clock.month(month).key)
            guard let earlier = calendar.date(byAdding: .month, value: -1, to: month) else { break }
            month = earlier
        }
        return out
    }

    /// One month ("2026-12") of closed trades, day by day in India time.
    public static func month(_ trades: [TradeRef], key: String) -> MonthGrid? {
        let calendar = indiaCalendar
        let parts = key.split(separator: "-").compactMap { Int($0) }
        guard parts.count == 2,
              let start = calendar.date(from: DateComponents(year: parts[0], month: parts[1], day: 1)),
              let days = calendar.range(of: .day, in: .month, for: start)?.count else { return nil }
        var byDay: [Int: DayResult] = [:]
        for day in 1...days {
            byDay[day] = DayResult(key: key + "-" + String(format: "%02d", day), day: day)
        }
        for ref in trades {
            guard let closed = Clock.parse(ref.trade.closedAt), Clock.month(closed).key == key else { continue }
            let day = calendar.component(.day, from: closed)
            byDay[day]?.net += ref.trade.money
            byDay[day]?.count += 1
            if ref.trade.won { byDay[day]?.wins += 1 }
        }
        // Monday = 0 ... Sunday = 6
        let lead = (calendar.component(.weekday, from: start) + 5) % 7
        var cells: [DayResult?] = Array(repeating: nil, count: lead) + (1...days).map { byDay[$0] }
        while cells.count % 7 != 0 { cells.append(nil) }
        let weeks = stride(from: 0, to: cells.count, by: 7).map { Array(cells[$0..<$0 + 7]) }
        let all = byDay.values
        return MonthGrid(key: key, title: Clock.month(start).title, weeks: weeks,
                         net: all.reduce(0) { $0 + $1.net }, count: all.reduce(0) { $0 + $1.count },
                         wins: all.reduce(0) { $0 + $1.wins }, largest: all.map { abs($0.net) }.max() ?? 0)
    }

    /// The trades that closed on one India-time day ("2026-12-20"), newest first.
    public static func trades(_ trades: [TradeRef], onDay key: String) -> [TradeRef] {
        trades.filter { Clock.parse($0.trade.closedAt).map(Clock.dayKey) == key }
    }

    // MARK: Export

    /// Closed trades as a spreadsheet (CSV), one row each, newest first. Money is in US
    /// dollars as the bots count it, with the result also in rupees at `rate`.
    public static func csv(_ trades: [TradeRef], names: [Int: String], rate: Double) -> String {
        func cell(_ text: String) -> String {
            text.contains(where: { ",\"\n\r".contains($0) }) ? "\"" + text.replacingOccurrences(of: "\"", with: "\"\"") + "\"" : text
        }
        func number(_ v: Double?, _ places: Int = 2) -> String {
            guard let v, v.isFinite else { return "" }
            return String(format: "%.\(places)f", v)
        }
        func price(_ v: Double?) -> String {
            guard let v, v.isFinite else { return "" }
            return String(format: abs(v) < 1 ? "%.6f" : "%.4f", v)
        }
        let header = ["Bot", "Coin", "Side", "Opened (IST)", "Closed (IST)", "Hours held", "Entry price (USD)",
                      "Exit price (USD)", "Units", "First stop (USD)", "Target (USD)", "Why it closed",
                      "Before fees (USD)", "Fees (USD)", "Funding (USD)", "Result (USD)", "Result (INR)", "Result (R)"]
        var lines = [header.map(cell).joined(separator: ",")]
        for ref in trades {
            let t = ref.trade
            let row: [String] = [
                names[ref.bot] ?? "Bot \(ref.bot)", coinKey(t.symbol), t.isLong ? "Long" : "Short",
                Clock.stamp(t.openedAt), Clock.stamp(t.closedAt), number(t.heldSeconds.map { $0 / 3600 }, 1),
                price(t.entry), price(t.exit), number(t.units, 4), price(t.initialStop), price(t.target),
                t.why ?? "", number(t.gross), number(t.fees), number(t.funding), number(t.pnl),
                number(t.pnl.map { $0 * rate }), number(t.r),
            ]
            lines.append(row.map(cell).joined(separator: ","))
        }
        return lines.joined(separator: "\r\n") + "\r\n"
    }

    // MARK: Decisions

    /// Decisions grouped by the 4-hour close they were made at, newest first, with the
    /// number of closes in between at which nothing broke out.
    public static func decisionBars(_ decisions: [Decision], now: Date) -> [DecisionBar] {
        var order: [String] = []
        var byKey: [String: DecisionBar] = [:]
        for d in decisions {
            let at = Clock.parse(d.at)
            // decisions of one close share its time to the second
            let key = at.map { String(Int($0.timeIntervalSince1970)) } ?? "unknown"
            if byKey[key] == nil {
                byKey[key] = DecisionBar(key: key, at: at, decisions: [], quietAfter: 0)
                order.append(key)
            }
            byKey[key]?.decisions.append(d)
        }
        var bars = order.compactMap { byKey[$0] }.sorted { ($0.at ?? .distantPast) > ($1.at ?? .distantPast) }
        let step = 14400.0
        var newer = (now.timeIntervalSince1970 / step).rounded(.down) * step + step // the close still to come
        for i in bars.indices {
            guard let at = bars[i].at?.timeIntervalSince1970 else { continue }
            bars[i].quietAfter = max(0, Int(((newer - at) / step).rounded()) - 1)
            bars[i].decisions.sort { ($0.rank ?? 99) < ($1.rank ?? 99) }
            newer = at
        }
        return bars
    }
}
