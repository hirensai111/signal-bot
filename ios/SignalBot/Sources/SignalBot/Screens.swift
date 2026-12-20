import SignalCore
import SwiftUI

// MARK: - Pieces shared by screens

struct BalanceHead<Extra: View>: View {
    @EnvironmentObject private var store: Store
    let bot: Bot
    var size: CGFloat = 38
    let tagline: String
    let extra: Extra

    init(bot: Bot, size: CGFloat = 38, tagline: String, @ViewBuilder extra: () -> Extra) {
        self.bot = bot
        self.size = size
        self.tagline = tagline
        self.extra = extra()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 8) {
                Text(Money.inr(bot.balance, rate: store.rate))
                    .font(.system(size: size, weight: .bold))
                    .monospacedDigit()
                    .minimumScaleFactor(0.6)
                    .lineLimit(1)
                KindTag(kind: bot.kind)
            }
            (Text(Money.usd(bot.balance)).font(.system(size: 15, weight: .medium))
                + Text(" · \(tagline)").font(.system(size: 13)))
                .foregroundStyle(Theme.muted)
                .monospacedDigit()
            VStack(alignment: .leading, spacing: 6) {
                change(bot.todayPct, bot.today, "today")
                change(bot.totalPct, bot.total, "since the start")
                extra
            }
            .padding(.top, 8)
        }
        .foregroundStyle(Theme.text)
        .padding(.horizontal, 16)
        .padding(.top, 14)
    }

    @ViewBuilder private func change(_ pct: Double?, _ usd: Double?, _ word: String) -> some View {
        if let usd {
            HStack(spacing: 8) {
                ChangePill(text: Money.pct(pct), up: usd >= 0)
                Text(Money.inr(usd, rate: store.rate, sign: true)).fontWeight(.semibold).foregroundStyle(Theme.tone(usd))
                Text(Money.usd(usd, sign: true)).foregroundStyle(Theme.muted)
                Text(word).foregroundStyle(Theme.muted)
            }
            .font(.system(size: 13))
            .monospacedDigit()
        }
    }
}

extension BalanceHead where Extra == EmptyView {
    init(bot: Bot, size: CGFloat = 38, tagline: String) {
        self.init(bot: bot, size: size, tagline: tagline) { EmptyView() }
    }
}

struct StateBanner: View {
    let bot: Bot

    var body: some View {
        let st = bot.state
        switch bot.stateName {
        case "waiting":
            Banner(title: "Waiting to start",
                   message: "Signed in and checking the account. It takes no trade before \(Clock.when(st?.since)) IST, then starts on its own.",
                   tone: .info)
        case "stopped":
            Banner(title: "Stopped since \(Clock.when(st?.since))",
                   message: "\(st?.reason.map { "\($0). " } ?? "")No new trades until it is restarted. Open trades keep their stops on the exchange.")
        case "offline":
            Banner(title: "\(bot.title) is not reachable",
                   message: "The server gets no answer from this bot (\(bot.error ?? "no answer")). Any open trade keeps its stop on the exchange.")
        case "halted", "failed", "degraded":
            Banner(title: bot.stateText, message: st?.reason ?? "See Health for details.")
        default:
            EmptyView()
        }
    }
}

struct ChartBlock: View {
    let points: [CurvePoint]
    @Binding var range: ChartRange

    var body: some View {
        VStack(spacing: 10) {
            BalanceChart(points: range.cut(points))
            Picker("Range", selection: $range) {
                ForEach(ChartRange.allCases, id: \.self) { Text($0.rawValue).tag($0) }
            }
            .pickerStyle(.segmented)
        }
        .padding(.horizontal, 16)
        .padding(.top, 14)
    }
}

struct BotRow: View {
    let bot: Bot

    var body: some View {
        HStack(spacing: 10) {
            BotBadge(n: bot.n, live: bot.isLive)
            VStack(alignment: .leading, spacing: 5) {
                Text(bot.title).font(.system(size: 15, weight: .bold)).lineLimit(1)
                HStack(spacing: 6) {
                    KindTag(kind: bot.kind)
                    if bot.health == .ok, bot.stateName != "waiting", let pct = bot.todayPct, let today = bot.today {
                        ChangePill(text: Money.pct(pct), up: today >= 0)
                    } else {
                        StatusLabel(text: bot.stateText, health: bot.health)
                    }
                }
            }
            Spacer(minLength: 4)
            if bot.isOnline {
                Sparkline(points: bot.points).frame(width: 40, height: 26)
                MoneyText(usd: bot.balance, size: 15, weight: .bold, align: .trailing).frame(width: 92, alignment: .trailing)
            }
            Image(systemName: "chevron.right").font(.system(size: 12, weight: .semibold)).foregroundStyle(Theme.muted)
        }
        .foregroundStyle(Theme.text)
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .frame(minHeight: 64)
        .contentShape(Rectangle())
    }
}

struct PositionRow: View {
    let position: Position
    var bots: [Int] = []
    var liveN: Int? = nil
    let detail: Text

    var body: some View {
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    Text(position.coin).font(.system(size: 15, weight: .bold))
                    SideTag(isLong: position.isLong)
                    ForEach(bots, id: \.self) { BotBadge(n: $0, live: $0 == liveN, small: true) }
                }
                detail.font(.system(size: 12)).foregroundStyle(Theme.muted).monospacedDigit().lineLimit(1)
            }
            Spacer()
            Text(Money.r(position.r)).font(.system(size: 15, weight: .bold)).foregroundStyle(Theme.tone(position.r))
        }
        .foregroundStyle(Theme.text)
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .frame(minHeight: 56)
        .contentShape(Rectangle())
    }
}

struct TradeRow: View {
    let trade: Trade

    var body: some View {
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    Text(trade.coin).font(.system(size: 15, weight: .bold))
                    SideTag(isLong: trade.isLong)
                    Text(Money.r(trade.r)).font(.system(size: 12, weight: .semibold)).foregroundStyle(Theme.tone(trade.r))
                }
                Text("\(Clock.when(trade.closedAt)) · \(trade.why ?? "closed")")
                    .font(.system(size: 12))
                    .foregroundStyle(Theme.muted)
            }
            Spacer()
            MoneyText(usd: trade.money, size: 15, weight: .bold, signed: true, align: .trailing)
        }
        .foregroundStyle(Theme.text)
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .frame(minHeight: 58)
    }
}

struct PositionCard: View {
    let bot: Bot
    let position: Position

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 6) {
                        Text(position.coin).font(.system(size: 16, weight: .bold))
                        SideTag(isLong: position.isLong)
                    }
                    HStack(spacing: 6) {
                        BotBadge(n: bot.n, live: bot.isLive, small: true)
                        Text("\(bot.title) · \(units(position.units))").font(.system(size: 12)).foregroundStyle(Theme.muted)
                    }
                }
                Spacer()
                VStack(alignment: .trailing, spacing: 2) {
                    MoneyText(usd: position.pnl, size: 18, weight: .bold, signed: true, align: .trailing)
                    Text("\(Money.r(position.r)) · \(Money.pct(position.pct))")
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(Theme.tone(position.r))
                }
            }
            HStack(alignment: .top, spacing: 8) {
                KeyValue("Entry price") { MoneyText(usd: position.entry, price: true) }
                KeyValue("Price now") { MoneyText(usd: position.mark, price: true) }
                KeyValue("Position value") { MoneyText(usd: position.value) }
            }
            .padding(.top, 14)
            RangeBar(position: position)
            Hairline().padding(.top, 12)
            HStack {
                if position.isProtected {
                    StatusLabel(text: "Stop and target are on the exchange", health: .ok)
                } else {
                    StatusLabel(text: "Protection: \(position.protective ?? "unknown")", health: .warn)
                }
                Spacer()
                Image(systemName: "chevron.right").font(.system(size: 12, weight: .semibold)).foregroundStyle(Theme.muted)
            }
            .padding(.top, 10)
        }
        .foregroundStyle(Theme.text)
        .card()
    }
}

func units(_ u: Double?) -> String {
    guard let u else { return "" }
    if u >= 100 { return String(format: "%.0f units", u) }
    var text = String(format: "%.4f", u)
    while text.contains("."), text.hasSuffix("0") { text.removeLast() }
    if text.hasSuffix(".") { text.removeLast() }
    return text + " units"
}

// MARK: - Home

struct HomeScreen: View {
    @EnvironmentObject private var store: Store
    @State private var range: ChartRange = .month

    var body: some View {
        Screen {
            if let o = store.overview {
                if let live = o.live {
                    if live.isOnline {
                        BalanceHead(bot: live, tagline: "your real money on Delta India")
                        StateBanner(bot: live)
                        ChartBlock(points: live.points, range: $range)
                        liveStats(live)
                    } else {
                        StateBanner(bot: live)
                    }
                }
                Block("Bots", trailing: { Text("Today · balance").font(.system(size: 12)).foregroundStyle(Theme.muted) }) {
                    VStack(spacing: 0) {
                        ForEach(Array(o.allBots.enumerated()), id: \.element.id) { i, b in
                            if i > 0 { Hairline() }
                            NavigationLink(value: Route.bot(b.n)) { BotRow(bot: b) }.buttonStyle(.plain)
                        }
                    }
                    .listCard()
                }
                openPositions(o)
                nextDecision(o)
            }
        }
        .toolbar {
            ToolbarItem(placement: .topBarLeading) {
                HStack(spacing: 9) {
                    LogoMark(size: 30)
                    Text("Signal Bot").font(.system(size: 18, weight: .bold))
                }
            }
            ToolbarItem(placement: .topBarTrailing) { issues }
        }
        .navigationBarTitleDisplayMode(.inline)
    }

    private var issues: some View {
        let count = store.overview.map(Insights.problemCount) ?? 0
        return Button {
            store.tab = .health
        } label: {
            Label(count == 0 ? "All OK" : "\(count) \(count == 1 ? "issue" : "issues")",
                  systemImage: count == 0 ? "checkmark.circle" : "exclamationmark.triangle")
                .labelStyle(.titleAndIcon)
                .font(.system(size: 13, weight: .semibold))
                .foregroundStyle(count == 0 ? Theme.up : Theme.warn)
        }
    }

    private func liveStats(_ live: Bot) -> some View {
        let risk = live.riskNow
        var note = ""
        if let bal = live.balance, bal > 0 {
            note = String(format: "%.1f%% of balance", risk / bal * 100)
            if let cap = live.limits?.maxOpenRiskPct { note += String(format: ", limit %.0f%%", cap) }
        }
        let s = live.stats
        return HStack(alignment: .top, spacing: 8) {
            KeyValue("Open P&L") { MoneyText(usd: live.openPnl, signed: true) }
            KeyValue("At risk in trades", note: note) { MoneyText(usd: risk) }
            KeyValue("Win rate", note: "\(s?.wins ?? 0) of \(s?.count ?? 0) trades") {
                Text(s?.winRate.map { String(format: "%.0f%%", $0) } ?? "—").font(.system(size: 14, weight: .semibold))
            }
        }
        .foregroundStyle(Theme.text)
        .card(padding: 12)
        .padding(.horizontal, 16)
        .padding(.top, 12)
    }

    private func openPositions(_ o: Overview) -> some View {
        let groups = Insights.groups(o)
        let total = groups.reduce(0) { $0 + $1.holders.count }
        return Block("Open positions · \(total)", trailing: {
            if total > 0 {
                Button("See all") { store.tab = .positions }.font(.system(size: 13, weight: .semibold))
            }
        }) {
            if groups.isEmpty {
                Text("No open positions on any bot.")
                    .font(.system(size: 13)).foregroundStyle(Theme.muted).card()
            } else {
                VStack(spacing: 0) {
                    ForEach(Array(groups.enumerated()), id: \.element.id) { i, g in
                        if i > 0 { Hairline() }
                        groupRow(g, o)
                    }
                }
                .listCard()
            }
        }
    }

    private func groupRow(_ g: Insights.Group, _ o: Overview) -> some View {
        let lead = g.lead
        let who = o.bot(lead.bot)
        let label = who?.isLive == true ? "On Live" : (who?.title ?? "Bot \(lead.bot)")
        return NavigationLink(value: Route.position(bot: lead.bot, id: lead.position.id)) {
            PositionRow(position: lead.position, bots: g.holders.map(\.bot), liveN: o.live?.n,
                        detail: Text("\(label): ") + inlineMoney(lead.position.pnl, rate: store.rate, signed: true))
        }
        .buttonStyle(.plain)
    }

    private func nextDecision(_ o: Overview) -> some View {
        HStack(spacing: 10) {
            Image(systemName: "clock").foregroundStyle(Theme.muted)
            Text("Next decision when the 4-hour candle closes").font(.system(size: 13)).foregroundStyle(Theme.muted)
            Spacer()
            Text("\(Clock.time(o.nextDecision)) IST").font(.system(size: 15, weight: .bold)).monospacedDigit()
        }
        .foregroundStyle(Theme.text)
        .card(padding: 12)
        .padding(.horizontal, 16)
        .padding(.top, 14)
    }
}

// MARK: - Positions

struct PositionsScreen: View {
    @EnvironmentObject private var store: Store
    @State private var picked: Int?
    @State private var didPick = false

    private struct Row: Identifiable {
        let bot: Bot
        let position: Position
        var id: String { "\(bot.n)|\(position.id)" }
    }

    var body: some View {
        Screen {
            if let o = store.overview {
                let counts = Dictionary(uniqueKeysWithValues: o.allBots.map { ($0.n, $0.positions.count) })
                let rows = o.allBots
                    .filter { picked == nil || $0.n == picked }
                    .flatMap { b in b.positions.map { Row(bot: b, position: $0) } }
                BotChips(selected: $picked, counts: counts)
                summary(rows.map(\.position))
                VStack(spacing: 12) {
                    if rows.isEmpty {
                        Text("No open positions\(picked == nil ? "" : " on this bot"). A bot opens a trade when a coin breaks out on a 4-hour close.")
                            .font(.system(size: 13)).foregroundStyle(Theme.muted).card()
                    }
                    ForEach(rows) { row in
                        NavigationLink(value: Route.position(bot: row.bot.n, id: row.position.id)) {
                            PositionCard(bot: row.bot, position: row.position)
                        }
                        .buttonStyle(.plain)
                    }
                }
                .padding(.horizontal, 16)
                .padding(.top, 12)
            }
        }
        .navigationTitle("Positions")
        .toolbar { ToolbarItem(placement: .topBarTrailing) { UpdatedClock() } }
        .onAppear {
            guard !didPick, let live = store.overview?.live else { return }
            didPick = true
            if !live.positions.isEmpty { picked = live.n }
        }
    }

    private func summary(_ ps: [Position]) -> some View {
        HStack(alignment: .top, spacing: 8) {
            KeyValue("Open P&L") { MoneyText(usd: ps.compactMap(\.pnl).reduce(0, +), signed: true) }
            KeyValue("Value in trades") { MoneyText(usd: ps.compactMap(\.value).reduce(0, +)) }
            KeyValue("At risk") { MoneyText(usd: ps.compactMap(\.risk).reduce(0, +)) }
        }
        .foregroundStyle(Theme.text)
        .card(padding: 12)
        .padding(.horizontal, 16)
        .padding(.top, 8)
    }
}

struct PositionScreen: View {
    @EnvironmentObject private var store: Store
    let botN: Int
    let positionID: String
    @State private var resolution = "4h"

    var body: some View {
        let bot = store.overview?.bot(botN)
        let position = bot?.positions.first { $0.id == positionID }
        Screen {
            if let bot, let position {
                header(bot, position)
                chart(position)
                outcomes(position)
                protection(position)
                details(position)
                orderLog(bot, position)
            } else {
                Text("This position has closed. You'll find it under History.")
                    .font(.system(size: 14)).foregroundStyle(Theme.muted).card().padding(16)
            }
        }
        .navigationTitle(position?.coin ?? "Position")
        .navigationBarTitleDisplayMode(.inline)
        .task(id: "\(position?.coin ?? "")|\(resolution)") {
            if let coin = position?.coin { await store.loadCandles(symbol: coin, resolution: resolution) }
        }
    }

    private func header(_ bot: Bot, _ p: Position) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                BotBadge(n: bot.n, live: bot.isLive, small: true)
                Text(bot.title).font(.system(size: 13)).foregroundStyle(Theme.muted)
                SideTag(isLong: p.isLong)
                Text("Perpetual · \(venue(bot.venue))").font(.system(size: 12)).foregroundStyle(Theme.muted)
            }
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 2) {
                    MoneyText(usd: p.mark, size: 34, weight: .bold, price: true)
                    Text("Price now · last 4-hour close").font(.system(size: 12)).foregroundStyle(Theme.muted)
                }
                Spacer()
                VStack(alignment: .trailing, spacing: 2) {
                    MoneyText(usd: p.pnl, size: 22, weight: .bold, signed: true, align: .trailing)
                    Text("\(Money.r(p.r)) · \(Money.pct(p.pct))").font(.system(size: 13, weight: .semibold)).foregroundStyle(Theme.tone(p.r))
                }
            }
        }
        .foregroundStyle(Theme.text)
        .padding(.horizontal, 16)
        .padding(.top, 14)
    }

    private func chart(_ p: Position) -> some View {
        VStack(spacing: 8) {
            Picker("Candles", selection: $resolution) {
                Text("1H").tag("1h")
                Text("4H").tag("4h")
                Text("1D").tag("1d")
            }
            .pickerStyle(.segmented)
            switch store.candles(for: p.coin, resolution: resolution) {
            case .loaded(let bars):
                CandleChart(bars: bars, position: p)
            case .failed:
                Text("Chart unavailable right now")
                    .font(.system(size: 13)).foregroundStyle(Theme.muted).frame(maxWidth: .infinity, minHeight: 120)
            default:
                ProgressView().tint(Theme.muted).frame(maxWidth: .infinity, minHeight: 120)
            }
        }
        .padding(.horizontal, 16)
        .padding(.top, 14)
    }

    private func outcomes(_ p: Position) -> some View {
        HStack(spacing: 8) {
            outcome("If it reaches the target", p.pnl(at: p.target), Theme.upBg)
            outcome("If it hits the stop", p.pnl(at: p.stop), Theme.downBg)
        }
        .padding(.horizontal, 16)
        .padding(.top, 12)
    }

    private func protection(_ p: Position) -> some View {
        Block("Orders protecting this trade") {
            VStack(spacing: 0) {
                orderRow("Stop loss", p.stop, "\(p.stopMode ?? "fixed") · closes the trade as a loss", p.isProtected)
                Hairline()
                orderRow("Take profit", p.target, "Closes the trade as a win", p.isProtected)
            }
            .listCard()
            Text("Both orders sit on the exchange, so they work even if the bot or the server is down.\(p.stopUpdatedAt.map { " Stop last moved \(Clock.when($0)) IST." } ?? "")")
                .font(.system(size: 12)).foregroundStyle(Theme.muted)
        }
    }

    private func details(_ p: Position) -> some View {
        Block("Details") {
            VStack(spacing: 0) {
                FactRow("Position value") { MoneyText(usd: p.value, align: .trailing) }
                Hairline()
                FactRow("Entry price") { MoneyText(usd: p.entry, align: .trailing, price: true) }
                Hairline()
                FactRow("Risk if stopped now") { MoneyText(usd: p.risk, align: .trailing) }
                Hairline()
                FactRow("Size") { Text(units(p.units)) }
                if let t = p.timeStopAt {
                    Hairline()
                    FactRow("Closes by itself on") { Text("\(Clock.when(t)), if neither is hit") }
                }
            }
            .listCard()
        }
    }

    private func orderLog(_ bot: Bot, _ p: Position) -> some View {
        let log = Array((bot.orders ?? []).filter { $0.symbol == p.symbol }.prefix(8))
        return Block("Orders the bot sent") {
            if log.isEmpty {
                Text("No order records for this coin.").font(.system(size: 13)).foregroundStyle(Theme.muted).card()
            } else {
                VStack(spacing: 0) {
                    ForEach(Array(log.enumerated()), id: \.element.id) { i, o in
                        if i > 0 { Hairline() }
                        EventRow(time: Clock.when(o.at), text: orderText(o))
                    }
                }
                .listCard()
            }
        }
    }

    private func orderText(_ o: Order) -> Text {
        let what = Text("\((o.side ?? "").uppercased()) · \((o.state ?? "").replacingOccurrences(of: "_", with: " "))")
        guard let price = o.price else { return what }
        return what + Text(" at ") + inlineMoney(price, rate: store.rate, price: true)
    }

    private func outcome(_ label: String, _ usd: Double?, _ bg: Color) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label).font(.system(size: 12)).foregroundStyle(Theme.text)
            MoneyText(usd: usd, size: 18, weight: .bold, signed: true)
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(bg, in: RoundedRectangle(cornerRadius: 12))
    }

    private func orderRow(_ kind: String, _ price: Double?, _ note: String, _ ok: Bool) -> some View {
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 3) {
                (Text("\(kind) at ") + inlineMoney(price, rate: store.rate, price: true)).font(.system(size: 14, weight: .semibold))
                Text(note).font(.system(size: 12)).foregroundStyle(Theme.muted)
            }
            Spacer()
            StatusLabel(text: ok ? "Working" : "Check", health: ok ? .ok : .warn)
        }
        .foregroundStyle(Theme.text)
        .padding(.horizontal, 14)
        .padding(.vertical, 12)
    }

    private func venue(_ v: String?) -> String {
        switch v {
        case "delta": return "Delta India"
        case "binance": return "Binance"
        default: return "exchange"
        }
    }
}

// MARK: - History

struct HistoryScreen: View {
    @EnvironmentObject private var store: Store
    @State private var picked: Int?
    @State private var didPick = false

    var body: some View {
        Screen {
            if let o = store.overview {
                let trades = Insights.trades(o, bot: picked)
                BotChips(selected: $picked, allLabel: "All bots")
                if !trades.isEmpty { stats(trades, who: picked.flatMap { o.bot($0)?.title } ?? "all bots") }
                Block("Closed trades · \(trades.count)") {
                    if trades.isEmpty {
                        Text("No closed trades yet. A trade shows here when it hits its target or its stop.")
                            .font(.system(size: 13)).foregroundStyle(Theme.muted).card()
                    } else {
                        LazyVStack(spacing: 0) {
                            ForEach(Array(trades.prefix(200).enumerated()), id: \.offset) { i, t in
                                if i > 0 { Hairline() }
                                TradeRow(trade: t)
                            }
                        }
                        .listCard()
                    }
                }
            }
        }
        .navigationTitle("History")
        .toolbar { ToolbarItem(placement: .topBarTrailing) { UpdatedClock() } }
        .onAppear {
            guard !didPick else { return }
            didPick = true
            picked = store.overview?.live?.n
        }
    }

    private func stats(_ trades: [Trade], who: String) -> some View {
        let wins = trades.filter { $0.money > 0 }
        let losses = trades.filter { $0.money <= 0 }
        let won = wins.reduce(0) { $0 + $1.money }
        let lost = losses.reduce(0) { $0 + $1.money }
        let totalR = trades.compactMap(\.r).reduce(0, +)
        let fees = trades.compactMap(\.fees).reduce(0, +)
        let winShare = CGFloat(wins.count) / CGFloat(max(trades.count, 1))
        return VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 2) {
                    MoneyText(usd: won + lost, size: 28, weight: .bold, signed: true)
                    Text("Closed trades on \(who), after fees").font(.system(size: 12)).foregroundStyle(Theme.muted)
                }
                Spacer()
                ChangePill(text: Money.r(totalR), up: totalR >= 0)
            }
            GeometryReader { g in
                HStack(spacing: 2) {
                    Rectangle().fill(Theme.up).frame(width: max(0, (g.size.width - 2) * winShare))
                    Rectangle().fill(Theme.down)
                }
                .clipShape(Capsule())
            }
            .frame(height: 8)
            .padding(.top, 14)
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 1) {
                    Text("\(wins.count) won").font(.system(size: 12, weight: .semibold)).foregroundStyle(Theme.up)
                    MoneyText(usd: won, size: 13, signed: true)
                }
                Spacer()
                VStack(alignment: .trailing, spacing: 1) {
                    Text("\(losses.count) lost").font(.system(size: 12, weight: .semibold)).foregroundStyle(Theme.down)
                    MoneyText(usd: lost, size: 13, signed: true, align: .trailing)
                }
            }
            .padding(.top, 8)
            Hairline().padding(.top, 12)
            HStack(alignment: .top, spacing: 8) {
                KeyValue("Win rate", note: "\(wins.count) of \(trades.count)") {
                    Text(String(format: "%.0f%%", Double(wins.count) / Double(trades.count) * 100)).font(.system(size: 14, weight: .semibold))
                }
                KeyValue("Average win") { MoneyText(usd: wins.isEmpty ? nil : won / Double(wins.count), signed: true) }
                KeyValue("Average loss") { MoneyText(usd: losses.isEmpty ? nil : lost / Double(losses.count), signed: true) }
                KeyValue("Fees paid") { MoneyText(usd: fees) }
            }
            .padding(.top, 12)
        }
        .foregroundStyle(Theme.text)
        .card()
        .padding(.horizontal, 16)
        .padding(.top, 8)
    }
}

// MARK: - One bot

struct BotScreen: View {
    @EnvironmentObject private var store: Store
    let n: Int
    @State private var range: ChartRange = .month

    var body: some View {
        let bot = store.overview?.bot(n)
        let stopped = bot?.stateName == "stopped"
        Screen {
            if let bot {
                if bot.isOnline {
                    head(bot)
                    StateBanner(bot: bot)
                    ChartBlock(points: bot.points, range: $range)
                    dipCard(bot)
                    money(bot)
                    positions(bot)
                    limits(bot)
                    lastTrades(bot)
                } else {
                    StateBanner(bot: bot)
                }
            }
        }
        .navigationTitle(bot?.title ?? "Bot \(n)")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button {
                    store.controlPicks = [n]
                    store.tab = .control
                } label: {
                    Label(stopped ? "Restart" : "Stop", systemImage: stopped ? "play.fill" : "stop.fill")
                        .labelStyle(.titleAndIcon)
                        .font(.system(size: 13, weight: .bold))
                        .foregroundStyle(stopped ? Theme.up : Theme.down)
                }
            }
        }
    }

    private func head(_ bot: Bot) -> some View {
        let tagline = bot.kind == "live" ? "real money on Delta India" : (bot.kind == "demo" ? "Binance demo account" : "paper money, no real trades")
        return BalanceHead(bot: bot, size: 34, tagline: tagline) {
            HStack(spacing: 6) {
                StatusLabel(text: bot.stateText, health: bot.health)
                Text("· next decision \(Clock.time(store.overview?.nextDecision)) IST").font(.system(size: 13)).foregroundStyle(Theme.muted)
            }
        }
    }

    private func dipCard(_ bot: Bot) -> some View {
        let dip = Insights.biggestDip(bot.points)
        return HStack(alignment: .top, spacing: 8) {
            KeyValue("Biggest dip so far", note: dip.amount < 0 ? Money.pct(dip.pct) + " from the high" : "none yet") {
                MoneyText(usd: dip.amount, color: dip.amount < 0 ? Theme.down : Theme.text)
            }
            KeyValue("Started with") { MoneyText(usd: bot.initial) }
        }
        .foregroundStyle(Theme.text)
        .card(padding: 12)
        .padding(.horizontal, 16)
        .padding(.top, 12)
    }

    private func money(_ bot: Bot) -> some View {
        Block("Where the balance comes from") {
            VStack(spacing: 0) {
                FactRow("Started with") { MoneyText(usd: bot.initial, align: .trailing) }
                Hairline()
                FactRow("Closed trades, after fees") { MoneyText(usd: bot.stats?.net, signed: true, align: .trailing) }
                Hairline()
                FactRow("Open trades right now") { MoneyText(usd: bot.openPnl, signed: true, align: .trailing) }
                if let other = bot.other, abs(other) >= 0.005 {
                    Hairline()
                    FactRow("Funding and other") { MoneyText(usd: other, signed: true, align: .trailing) }
                }
                Hairline()
                FactRow("Balance") { MoneyText(usd: bot.balance, size: 17, weight: .bold, align: .trailing) }
                    .background(Theme.s2)
            }
            .listCard()
            (Text("Fees and GST paid so far: ") + inlineMoney(bot.stats?.fees, rate: store.rate) + Text(". They are already taken out of the closed trades."))
                .font(.system(size: 12)).foregroundStyle(Theme.muted)
        }
    }

    private func positions(_ bot: Bot) -> some View {
        Block("Open positions · \(bot.positions.count)") {
            if bot.positions.isEmpty {
                Text("No open positions.").font(.system(size: 13)).foregroundStyle(Theme.muted).card()
            } else {
                VStack(spacing: 0) {
                    ForEach(Array(bot.positions.enumerated()), id: \.element.id) { i, p in
                        if i > 0 { Hairline() }
                        NavigationLink(value: Route.position(bot: bot.n, id: p.id)) {
                            PositionRow(position: p, detail: Text("P&L ") + inlineMoney(p.pnl, rate: store.rate, signed: true))
                        }
                        .buttonStyle(.plain)
                    }
                }
                .listCard()
            }
        }
    }

    private func limits(_ bot: Bot) -> some View {
        Block("Safety limits") {
            if let l = bot.limits {
                VStack(spacing: 0) {
                    Meter(label: "Money at risk in open trades",
                          now: l.openRiskPct.map { String(format: "%.1f%%", $0) } ?? "—",
                          cap: l.maxOpenRiskPct.map { String(format: "%.0f%%", $0) } ?? "—",
                          fraction: (l.openRiskPct ?? 0) / max(l.maxOpenRiskPct ?? 1, 0.01),
                          note: "\(Money.inr(bot.riskNow, rate: store.rate)) (\(Money.usd(bot.riskNow))) at risk now. No new trade once the limit is reached.")
                    Hairline()
                    Meter(label: "Open positions", now: "\(l.positions ?? 0)", cap: "\(l.maxPositions ?? 0)",
                          fraction: Double(l.positions ?? 0) / Double(max(l.maxPositions ?? 1, 1)),
                          note: "At most \(l.maxPositions ?? 0) at a time.")
                    if let after = l.lossPauseAfter, after > 0 {
                        Hairline()
                        Meter(label: "Losses in a row", now: "\(l.lossStreak ?? 0)", cap: "\(after)",
                              fraction: Double(l.lossStreak ?? 0) / Double(after),
                              note: l.lossPauseUntil.map { "Paused until \(Clock.when($0)) IST after \(after) losses in a row." }
                                  ?? "\(after) in a row pauses new trades for \(Int(l.lossPauseHours ?? 48)) hours.",
                              hot: l.lossPauseUntil != nil)
                    }
                    Hairline()
                    Meter(label: "Dip from the highest balance",
                          now: l.drawdownPct.map { String(format: "%.1f%%", $0) } ?? "—",
                          cap: l.drawdownReducePct.map { String(format: "%.0f%%", $0) } ?? "—",
                          fraction: (l.drawdownPct ?? 0) / max(l.drawdownReducePct ?? 20, 0.01),
                          note: "At \(String(format: "%.0f", l.drawdownReducePct ?? 20))% the bot halves its risk. At \(String(format: "%.0f", l.drawdownHaltPct ?? 40))% it stops opening trades.")
                }
                .listCard()
            } else {
                Text("This bot doesn't report its account limits.").font(.system(size: 13)).foregroundStyle(Theme.muted).card()
            }
        }
    }

    private func lastTrades(_ bot: Bot) -> some View {
        Block("Last closed trades", trailing: {
            if bot.trades.count > 3 {
                Button("See all \(bot.trades.count)") { store.tab = .history }.font(.system(size: 13, weight: .semibold))
            }
        }) {
            if bot.trades.isEmpty {
                Text("No closed trades yet.").font(.system(size: 13)).foregroundStyle(Theme.muted).card()
            } else {
                VStack(spacing: 0) {
                    ForEach(Array(bot.trades.prefix(3).enumerated()), id: \.offset) { i, t in
                        if i > 0 { Hairline() }
                        TradeRow(trade: t)
                    }
                }
                .listCard()
            }
        }
    }
}

// MARK: - Health

struct HealthScreen: View {
    @EnvironmentObject private var store: Store

    var body: some View {
        Screen {
            if let o = store.overview {
                banner(o)
                Block("Every bot") {
                    VStack(spacing: 0) {
                        ForEach(Array(o.allBots.enumerated()), id: \.element.id) { i, b in
                            if i > 0 { Hairline() }
                            BotHealthRow(bot: b)
                        }
                    }
                    .listCard()
                }
                alerts(o)
                audit(o)
            }
        }
        .navigationTitle("Health")
        .toolbar { ToolbarItem(placement: .topBarTrailing) { UpdatedClock() } }
    }

    @ViewBuilder private func banner(_ o: Overview) -> some View {
        let bad = o.allBots.filter { $0.health != .ok }
        let alerts = o.alerts ?? []
        if bad.isEmpty && alerts.isEmpty {
            Banner(title: "Everything is working", message: "Every bot is answering and every check passes.", tone: .info)
        } else {
            let title = bad.isEmpty
                ? "\(alerts.count) alert\(alerts.count == 1 ? "" : "s") firing"
                : "\(bad.count) \(bad.count == 1 ? "bot needs" : "bots need") a look"
            let lines = bad.map { b in "\(b.title): \(b.stateText)\(b.state?.reason.map { " (\($0))" } ?? "")." }
            Banner(title: title, message: (lines + ["Open trades keep their stops on the exchange."]).joined(separator: " "))
        }
    }

    private func alerts(_ o: Overview) -> some View {
        let alerts = o.alerts ?? []
        return Block("Alerts firing now") {
            if o.alerts == nil {
                Text("Alerts are not connected to this app.").font(.system(size: 13)).foregroundStyle(Theme.muted).card()
            } else if alerts.isEmpty {
                Text("No alerts firing. The same alerts go to Telegram.").font(.system(size: 13)).foregroundStyle(Theme.muted).card()
            } else {
                VStack(spacing: 0) {
                    ForEach(Array(alerts.enumerated()), id: \.offset) { i, a in
                        if i > 0 { Hairline() }
                        EventRow(time: Clock.when(a.since),
                                 text: Text(a.summary ?? a.name ?? "Alert") + Text(a.bot.map { " · \($0)" } ?? "").foregroundColor(Theme.muted))
                    }
                }
                .listCard()
            }
        }
    }

    private func audit(_ o: Overview) -> some View {
        let rows = Insights.audit(o)
        return Block("Stops and restarts") {
            if rows.isEmpty {
                Text("No stops or restarts yet.").font(.system(size: 13)).foregroundStyle(Theme.muted).card()
            } else {
                VStack(spacing: 0) {
                    ForEach(Array(rows.prefix(15).enumerated()), id: \.offset) { i, row in
                        if i > 0 { Hairline() }
                        EventRow(time: Clock.when(row.entry.at),
                                 text: Text("\(row.bot): \(row.entry.verb)\(row.entry.succeeded == false ? " (refused)" : ""). \(row.entry.reason ?? "")"))
                    }
                }
                .listCard()
            }
        }
    }
}

struct BotHealthRow: View {
    let bot: Bot
    @State private var open = false

    var body: some View {
        let comps = bot.components ?? []
        VStack(spacing: 0) {
            Button {
                withAnimation(.snappy(duration: 0.22)) { open.toggle() }
            } label: {
                HStack(spacing: 10) {
                    BotBadge(n: bot.n, live: bot.isLive)
                    Text(bot.title).font(.system(size: 15, weight: .bold))
                    Spacer()
                    summary(comps)
                    if !comps.isEmpty {
                        Image(systemName: "chevron.down")
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(Theme.muted)
                            .rotationEffect(.degrees(open ? 180 : 0))
                    }
                }
                .foregroundStyle(Theme.text)
                .padding(.horizontal, 14)
                .frame(minHeight: 52)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            if open {
                ForEach(comps) { c in
                    Hairline()
                    HStack(spacing: 10) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(c.name ?? "Check").font(.system(size: 14, weight: .semibold))
                            Text(c.detail ?? "").font(.system(size: 12)).foregroundStyle(Theme.muted)
                        }
                        Spacer()
                        Image(systemName: c.isHealthy ? "checkmark.circle" : "exclamationmark.triangle")
                            .foregroundStyle(c.isHealthy ? Theme.up : Theme.warn)
                    }
                    .foregroundStyle(Theme.text)
                    .padding(.leading, 48)
                    .padding(.trailing, 14)
                    .padding(.vertical, 10)
                }
            }
        }
        .background(open ? Theme.s2.opacity(0.5) : Color.clear)
        .onAppear { open = bot.isLive }
    }

    @ViewBuilder private func summary(_ comps: [Component]) -> some View {
        if !bot.isOnline {
            StatusLabel(text: "Not reachable", health: .down)
        } else if !comps.isEmpty, comps.allSatisfy(\.isHealthy), bot.health == .ok {
            StatusLabel(text: "All \(comps.count) OK", health: .ok)
        } else {
            StatusLabel(text: bot.stateText, health: bot.health)
        }
    }
}

struct EventRow: View {
    let time: String
    let text: Text

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Text(time).font(.system(size: 12, weight: .semibold)).foregroundStyle(Theme.muted).frame(width: 92, alignment: .leading)
            text.font(.system(size: 13)).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
    }
}

// MARK: - Control

struct ControlScreen: View {
    @EnvironmentObject private var store: Store
    @State private var reason = ""
    @State private var pending: String?
    @State private var busy = false
    @State private var outcomes: [Store.Outcome] = []

    var body: some View {
        Screen {
            if let o = store.overview {
                Text("Stopping a bot blocks **new** trades. Open trades stay open, and their stops and targets stay on the exchange.")
                    .font(.system(size: 14))
                    .foregroundStyle(Theme.text)
                    .padding(.horizontal, 16)
                    .padding(.top, 14)
                Block("Which bot?") {
                    VStack(spacing: 0) {
                        ForEach(Array(o.allBots.enumerated()), id: \.element.id) { i, b in
                            if i > 0 { Hairline() }
                            pickRow(b)
                        }
                    }
                    .listCard()
                }
                form
                stoppedList(o)
                appSettings
            }
        }
        .navigationTitle("Control")
        .toolbar { ToolbarItem(placement: .topBarTrailing) { UpdatedClock() } }
        .alert(confirmTitle, isPresented: Binding(get: { pending != nil }, set: { if !$0 { pending = nil } })) {
            Button("Cancel", role: .cancel) { pending = nil }
            Button(pending == "halt" ? "Stop" : "Restart", role: pending == "halt" ? .destructive : nil) {
                if let action = pending { run(action) }
                pending = nil
            }
        } message: {
            Text(confirmMessage)
        }
    }

    private var pickedBots: [Bot] {
        (store.overview?.allBots ?? []).filter { store.controlPicks.contains($0.n) }
    }

    private var confirmTitle: String {
        let names = pickedBots.map(\.title).joined(separator: ", ")
        return pending == "halt" ? "Stop \(names)?" : "Restart \(names)?"
    }

    private var confirmMessage: String {
        let live = pickedBots.contains { $0.isLive }
        if pending == "halt" {
            return "No new trades until restarted." + (live ? " This includes the real-money bot." : "")
        }
        return live ? "The real-money bot will take new trades again." : "They will take new trades again."
    }

    private func pickRow(_ b: Bot) -> some View {
        let on = store.controlPicks.contains(b.n)
        return Button {
            if on { store.controlPicks.remove(b.n) } else { store.controlPicks.insert(b.n) }
            outcomes = []
        } label: {
            HStack(spacing: 12) {
                Image(systemName: on ? "checkmark.square.fill" : "square")
                    .font(.system(size: 22))
                    .foregroundStyle(on ? Theme.accent : Theme.muted)
                BotBadge(n: b.n, live: b.isLive)
                VStack(alignment: .leading, spacing: 2) {
                    Text(b.title).font(.system(size: 15, weight: .bold))
                    Text("\(b.kindText) · \(b.positions.count) open position\(b.positions.count == 1 ? "" : "s")")
                        .font(.system(size: 12)).foregroundStyle(Theme.muted)
                }
                Spacer()
                StatusLabel(text: b.stateText, health: b.health)
            }
            .foregroundStyle(Theme.text)
            .padding(.horizontal, 14)
            .frame(minHeight: 56)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(on ? .isSelected : [])
    }

    private var form: some View {
        let ready = !store.controlPicks.isEmpty && !busy
        return VStack(alignment: .leading, spacing: 6) {
            Text("Why? This goes in the bot's log.").font(.system(size: 13, weight: .semibold)).padding(.top, 16)
            TextField("For example: travelling for two days", text: $reason)
                .textInputAutocapitalization(.sentences)
                .padding(.horizontal, 12)
                .frame(height: 48)
                .background(Theme.s1, in: RoundedRectangle(cornerRadius: 8))
                .overlay(RoundedRectangle(cornerRadius: 8).stroke(Theme.muted.opacity(0.6)))
            Text("Operator token").font(.system(size: 13, weight: .semibold)).padding(.top, 10)
            SecureField("OPERATOR_TOKEN from the server's .env", text: $store.token)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .padding(.horizontal, 12)
                .frame(height: 48)
                .background(Theme.s1, in: RoundedRectangle(cornerRadius: 8))
                .overlay(RoundedRectangle(cornerRadius: 8).stroke(Theme.muted.opacity(0.6)))
            Toggle("Remember the token on this iPhone (Keychain)", isOn: $store.rememberToken)
                .font(.system(size: 13))
                .foregroundStyle(Theme.muted)
                .tint(Theme.accent)
                .frame(minHeight: 44)
            HStack(spacing: 8) {
                Button {
                    ask("halt")
                } label: {
                    Label("Stop", systemImage: "stop.fill")
                        .font(.system(size: 16, weight: .bold))
                        .frame(maxWidth: .infinity, minHeight: 54)
                        .foregroundStyle(Theme.bg)
                        .background(Theme.down, in: RoundedRectangle(cornerRadius: 10))
                }
                Button {
                    ask("resume")
                } label: {
                    Label("Restart", systemImage: "play.fill")
                        .font(.system(size: 16, weight: .bold))
                        .frame(maxWidth: .infinity, minHeight: 54)
                        .foregroundStyle(Theme.text)
                        .background(Theme.s2, in: RoundedRectangle(cornerRadius: 10))
                        .overlay(RoundedRectangle(cornerRadius: 10).stroke(Theme.line))
                }
            }
            .buttonStyle(.plain)
            .disabled(!ready)
            .opacity(ready ? 1 : 0.45)
            .padding(.top, 6)
            Text(store.controlPicks.isEmpty ? "Tick the bots above first." : "Acts on: \(pickedBots.map(\.title).joined(separator: ", "))")
                .font(.system(size: 12))
                .foregroundStyle(Theme.muted)
                .frame(maxWidth: .infinity)
            if busy { ProgressView().tint(Theme.muted).frame(maxWidth: .infinity) }
            ForEach(outcomes) { r in
                Text(r.text).font(.system(size: 13)).foregroundStyle(r.ok ? Theme.up : Theme.down)
            }
        }
        .foregroundStyle(Theme.text)
        .padding(.horizontal, 16)
    }

    private func stoppedList(_ o: Overview) -> some View {
        let stopped = o.allBots.filter { $0.stateName == "stopped" }
        return Block("Stopped right now") {
            if stopped.isEmpty {
                Text("No bot is stopped.").font(.system(size: 13)).foregroundStyle(Theme.muted).card()
            } else {
                VStack(spacing: 0) {
                    ForEach(Array(stopped.enumerated()), id: \.element.id) { i, b in
                        if i > 0 { Hairline() }
                        HStack(spacing: 10) {
                            BotBadge(n: b.n, live: b.isLive)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(b.title).font(.system(size: 15, weight: .bold))
                                Text("Since \(Clock.when(b.state?.since)) IST\(b.state?.reason.map { " · \($0)" } ?? "")")
                                    .font(.system(size: 12)).foregroundStyle(Theme.muted)
                            }
                            Spacer()
                        }
                        .foregroundStyle(Theme.text)
                        .padding(14)
                    }
                }
                .listCard()
            }
        }
    }

    private var appSettings: some View {
        Block("This app") {
            Button {
                store.showSettings = true
            } label: {
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Server address").font(.system(size: 15, weight: .bold))
                        Text(store.address).font(.system(size: 12).monospaced()).foregroundStyle(Theme.muted).lineLimit(1)
                    }
                    Spacer()
                    Image(systemName: "chevron.right").foregroundStyle(Theme.muted)
                }
                .foregroundStyle(Theme.text)
                .padding(14)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .listCard()
        }
    }

    private func ask(_ action: String) {
        if reason.trimmingCharacters(in: .whitespacesAndNewlines).count < 3 {
            outcomes = [Store.Outcome(ok: false, text: "Write a reason of at least 3 letters.")]
            return
        }
        if store.token.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            outcomes = [Store.Outcome(ok: false, text: "Paste the operator token first.")]
            return
        }
        pending = action
    }

    private func run(_ action: String) {
        let bots = pickedBots.map(\.n)
        let why = reason.trimmingCharacters(in: .whitespacesAndNewlines)
        busy = true
        outcomes = []
        Task {
            outcomes = await store.control(action, bots: bots, reason: why)
            busy = false
        }
    }
}

// MARK: - Settings

struct SettingsView: View {
    @EnvironmentObject private var store: Store
    @Environment(\.dismiss) private var dismiss
    @State private var draft = ""

    private var trimmed: String { draft.trimmingCharacters(in: .whitespacesAndNewlines) }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("https://signal-bot.example.ts.net:8447", text: $draft)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .font(.body.monospaced())
                } header: {
                    Text("Server address")
                } footer: {
                    Text("Where the server's phone app is published with Tailscale, with https:// and the port.")
                }
                Section {
                    Button("Use the default address") { draft = Server.defaultAddress }
                }
            }
            .scrollContentBackground(.hidden)
            .background(Theme.bg)
            .navigationTitle("Settings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") {
                        store.address = trimmed
                        dismiss()
                        store.applyNewAddress()
                    }
                    .disabled(trimmed.isEmpty)
                }
            }
        }
        .onAppear { draft = store.address }
        .preferredColorScheme(.dark)
    }
}
