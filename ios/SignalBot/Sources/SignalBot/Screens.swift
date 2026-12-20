import SignalCore
import SwiftUI

// MARK: - Pieces shared by screens

/// The top of Home and of a bot's page: balance, today, since the start.
struct BalanceHead<Extra: View>: View {
    @EnvironmentObject private var store: Store
    let bot: Bot
    let tagline: String
    let extra: Extra

    init(bot: Bot, tagline: String, @ViewBuilder extra: () -> Extra) {
        self.bot = bot
        self.tagline = tagline
        self.extra = extra()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(Money.inr(bot.balance, rate: store.rate))
                    .font(Typo.hero)
                    .monospacedDigit()
                    .minimumScaleFactor(0.6)
                    .lineLimit(1)
                KindTag(kind: bot.kind)
            }
            (Text(Money.usd(bot.balance)).font(.system(.subheadline, weight: .medium))
                + Text(" · \(tagline)").font(Typo.note))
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
        .placed(.first)
    }

    @ViewBuilder private func change(_ pct: Double?, _ usd: Double?, _ word: String) -> some View {
        if let usd {
            HStack(spacing: 8) {
                ChangePill(text: Money.pct(pct), up: usd >= 0)
                Text(Money.inr(usd, rate: store.rate, sign: true)).fontWeight(.semibold).foregroundStyle(Theme.tone(usd))
                Text(Money.usd(usd, sign: true)).foregroundStyle(Theme.muted)
                Text(word).foregroundStyle(Theme.muted)
            }
            .font(Typo.note)
            .monospacedDigit()
            .lineLimit(1)
            .minimumScaleFactor(0.75)
        }
    }
}

extension BalanceHead where Extra == EmptyView {
    init(bot: Bot, tagline: String) {
        self.init(bot: bot, tagline: tagline) { EmptyView() }
    }
}

/// Says so when a bot is not simply running. Nothing at all when it is.
struct StateBanner: View {
    let bot: Bot
    var gap: Gap = .group

    var body: some View {
        let st = bot.state
        switch bot.stateName {
        case "waiting":
            Banner(title: "Waiting to start",
                   message: "Signed in and checking the account. It takes no trade before \(Clock.when(st?.since)) IST, then starts on its own.",
                   tone: .info)
                .placed(gap)
        case "stopped":
            Banner(title: "Stopped since \(Clock.when(st?.since)) IST",
                   message: "\(st?.reason.map { "\($0). " } ?? "")No new trades until it is restarted. Open trades keep their stops on the exchange.")
                .placed(gap)
        case "offline":
            Banner(title: "\(bot.title) is not reachable",
                   message: "The server gets no answer from this bot (\(bot.error ?? "no answer")). Any open trade keeps its stop on the exchange.",
                   tone: .bad)
                .placed(gap)
        case "halted", "failed", "degraded":
            Banner(title: bot.stateText,
                   message: "\(st?.sentence ?? "See Health for details.") Open trades keep their stops on the exchange.")
                .placed(gap)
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
        .placed()
    }
}

struct BotRow: View {
    let bot: Bot

    var body: some View {
        HStack(spacing: 10) {
            BotBadge(n: bot.n, live: bot.isLive)
            VStack(alignment: .leading, spacing: 5) {
                Text(bot.title).font(Typo.title).lineLimit(1)
                HStack(spacing: 6) {
                    KindTag(kind: bot.kind)
                    if bot.health == .ok, bot.stateName != "waiting", let pct = bot.todayPct, let today = bot.today {
                        ChangePill(text: Money.pct(pct), up: today >= 0)
                    } else {
                        StatusLabel(text: bot.stateShort, health: bot.health)
                    }
                }
            }
            Spacer(minLength: 4)
            if bot.isOnline {
                Sparkline(points: bot.points).frame(width: 40, height: 26)
                MoneyText(usd: bot.balance, size: .row, align: .trailing).frame(width: 96, alignment: .trailing)
            }
            Chevron()
        }
        .row()
    }
}

/// One open trade in a list: who holds it on the left, its open P&L on the right.
struct PositionRow: View {
    let position: Position
    var bots: [Int] = []
    var liveN: Int? = nil
    let note: String

    var body: some View {
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    Text(Insights.coinKey(position.symbol)).font(Typo.title)
                    SideTag(isLong: position.isLong)
                    ForEach(bots, id: \.self) { BotBadge(n: $0, live: $0 == liveN, small: true) }
                }
                Text(note).font(Typo.small).foregroundStyle(Theme.muted).monospacedDigit().lineLimit(1)
            }
            Spacer(minLength: 8)
            MoneyText(usd: position.pnl, size: .row, signed: true, align: .trailing,
                      extra: position.r.map { Money.r($0) }, extraColor: Theme.tone(position.r))
            Chevron()
        }
        .row()
    }
}

/// One closed trade in a list. Opens the trade's own page.
struct TradeRow: View {
    @EnvironmentObject private var store: Store
    let ref: TradeRef
    var showBot = true

    var body: some View {
        let t = ref.trade
        NavigationLink(value: Route.trade(bot: ref.bot, id: t.id)) {
            HStack(spacing: 10) {
                if showBot { BotBadge(n: ref.bot, live: ref.bot == store.overview?.live?.n, small: true) }
                VStack(alignment: .leading, spacing: 4) {
                    HStack(spacing: 6) {
                        Text(Insights.coinKey(t.symbol)).font(Typo.title)
                        SideTag(isLong: t.isLong)
                    }
                    Text("\(Clock.when(t.closedAt)) · \(t.why ?? "closed")")
                        .font(Typo.small).foregroundStyle(Theme.muted).monospacedDigit().lineLimit(1)
                }
                Spacer(minLength: 8)
                MoneyText(usd: t.money, size: .row, signed: true, align: .trailing,
                          extra: t.r.map { Money.r($0) }, extraColor: Theme.tone(t.r))
                Chevron()
            }
            .row()
        }
        .buttonStyle(.plain)
    }
}

/// The stop-to-target line of an open trade, with where the price is now.
struct PositionBar: View {
    let position: Position
    var story: TradeStory? = nil
    var legend = false

    var body: some View {
        if let entry = position.entry, let stop = position.initialStop ?? position.stop {
            TradeBar(isLong: position.isLong, entry: entry, stop: stop, target: position.target,
                     marks: marks(entry: entry, first: stop), legend: legend)
        }
    }

    private func marks(entry: Double, first: Double) -> [TradeBar.Mark] {
        var out: [TradeBar.Mark] = []
        if let now = position.stop, abs(now - first) > abs(first) * 1e-9 {
            out.append(.init(kind: .stop, price: now, label: "Stop now"))
        }
        if let worst = story?.worst { out.append(.init(kind: .worst, price: worst.price, label: "Worst so far")) }
        if let best = story?.best { out.append(.init(kind: .best, price: best.price, label: "Best so far")) }
        out.append(.init(kind: .now, price: position.mark ?? entry, label: "Now"))
        return out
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
                        Text(Insights.coinKey(position.symbol)).font(Typo.title)
                        SideTag(isLong: position.isLong)
                    }
                    HStack(spacing: 6) {
                        BotBadge(n: bot.n, live: bot.isLive, small: true)
                        Text("\(bot.title) · \(units(position.units))").font(Typo.small).foregroundStyle(Theme.muted).lineLimit(1)
                    }
                }
                Spacer(minLength: 8)
                MoneyText(usd: position.pnl, size: .figure2, signed: true, align: .trailing,
                          extra: "\(Money.r(position.r)) · \(Money.pct(position.pct))", extraColor: Theme.tone(position.r))
            }
            HStack(alignment: .top, spacing: 10) {
                KeyValue("Entry price") { MoneyText(usd: position.entry, price: true) }
                KeyValue("Price now") { MoneyText(usd: position.mark, price: true) }
                KeyValue("Position value") { MoneyText(usd: position.value) }
            }
            .padding(.top, 14)
            PositionBar(position: position).padding(.top, 14)
            Hairline().padding(.top, 12)
            HStack {
                if position.isProtected {
                    StatusLabel(text: "Stop and target are on the exchange", health: .ok)
                } else {
                    StatusLabel(text: "Protection: \(position.protective ?? "unknown")", health: .warn)
                }
                Spacer()
                Chevron()
            }
            .padding(.top, 12)
        }
        .foregroundStyle(Theme.text)
        .card()
    }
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
                        StateBanner(bot: live, gap: .first)
                    }
                }
                Block("Bots", trailing: { BlockNote("Today · balance") }) {
                    Rows(items: o.allBots) { b in
                        NavigationLink(value: Route.bot(b.n)) { BotRow(bot: b) }.buttonStyle(.plain)
                    }
                }
                openPositions(o)
                lately(o)
                nextDecision(o)
            }
        }
        .navigationTitle("Signal Bot")
        .toolbar { ToolbarItem(placement: .topBarTrailing) { issues } }
    }

    private var issues: some View {
        let count = store.overview.map(Insights.problemCount) ?? 0
        return Button {
            store.tab = .health
        } label: {
            Label(count == 0 ? "All OK" : "\(count) \(count == 1 ? "issue" : "issues")",
                  systemImage: count == 0 ? "checkmark.circle" : "exclamationmark.triangle")
                .labelStyle(.titleAndIcon)
                .font(Typo.noteStrong)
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
        return Figures {
            KeyValue("Open P&L") { MoneyText(usd: live.openPnl, signed: true) }
            KeyValue("At risk in trades", note: note) { MoneyText(usd: risk) }
            KeyValue("Win rate", note: "\(s?.wins ?? 0) of \(s?.count ?? 0) trades") {
                PlainValue(s?.winRate.map { String(format: "%.0f%%", $0) } ?? "—")
            }
        }
        .placed()
    }

    private func openPositions(_ o: Overview) -> some View {
        let groups = Insights.groups(o)
        let total = groups.reduce(0) { $0 + $1.holders.count }
        return Block("Open positions", trailing: {
            if total > 0 { BlockLink(title: "See all \(total)") { store.tab = .positions } }
        }) {
            if groups.isEmpty {
                EmptyNote("No open positions on any bot. A bot opens a trade when a coin breaks out on a 4-hour close.")
            } else {
                Rows(items: groups) { g in
                    NavigationLink(value: Route.position(bot: g.lead.bot, id: g.lead.position.id)) {
                        PositionRow(position: g.lead.position, bots: g.holders.map(\.bot), liveN: o.live?.n, note: holders(g, o))
                    }
                    .buttonStyle(.plain)
                }
            }
        }
    }

    /// "On Live", "On Main and 2 more": whose numbers the row shows.
    private func holders(_ g: Insights.Group, _ o: Overview) -> String {
        let name = o.bot(g.lead.bot)?.shortTitle ?? "Bot \(g.lead.bot)"
        let more = g.holders.count - 1
        return "On \(name)" + (more > 0 ? " and \(more) more" : "")
    }

    private func lately(_ o: Overview) -> some View {
        let events = Insights.activity(o)
        return Block("Lately", trailing: {
            if !events.isEmpty { BlockLink(title: "History") { store.tab = .history } }
        }) {
            if events.isEmpty {
                EmptyNote("Nothing opened or closed yet.")
            } else {
                Rows(items: events) { ActivityRow(event: $0, liveN: o.live?.n) }
            }
        }
    }

    private func nextDecision(_ o: Overview) -> some View {
        HStack(spacing: 10) {
            Image(systemName: "clock").foregroundStyle(Theme.muted)
            Text("Next decision, when the 4-hour candle closes").font(Typo.note).foregroundStyle(Theme.muted)
            Spacer(minLength: 8)
            Text("\(Clock.time(o.nextDecision)) IST").font(Typo.value).monospacedDigit().fixedSize()
        }
        .foregroundStyle(Theme.text)
        .card()
        .placed(.section)
    }
}

/// Something a bot did: opened a trade that is still running, or closed one.
struct ActivityRow: View {
    let event: Activity
    let liveN: Int?

    var body: some View {
        NavigationLink(value: route) {
            HStack(spacing: 10) {
                BotBadge(n: event.bot, live: event.bot == liveN, small: true)
                VStack(alignment: .leading, spacing: 4) {
                    HStack(spacing: 6) {
                        Text("\(event.kind == .opened ? "Opened" : "Closed") \(event.coin)").font(Typo.title).lineLimit(1)
                        SideTag(isLong: event.isLong)
                    }
                    Text("\(Clock.when(event.at)) · \(detail)")
                        .font(Typo.small).foregroundStyle(Theme.muted).monospacedDigit().lineLimit(1)
                }
                Spacer(minLength: 8)
                MoneyText(usd: money, size: .row, signed: true, align: .trailing,
                          extra: r.map { Money.r($0) }, extraColor: Theme.tone(r))
                Chevron()
            }
            .row()
        }
        .buttonStyle(.plain)
    }

    private var route: Route {
        if let trade = event.trade { return .trade(bot: trade.bot, id: trade.trade.id) }
        return .position(bot: event.bot, id: event.position?.id ?? "")
    }

    private var detail: String { event.trade?.trade.why ?? "still open" }
    private var money: Double? { event.trade?.trade.money ?? event.position?.pnl }
    private var r: Double? { event.trade != nil ? event.trade?.trade.r : event.position?.r }
}

// MARK: - Positions

struct PositionsScreen: View {
    @EnvironmentObject private var store: Store
    @State private var picked: Int?
    @State private var didPick = false

    private struct Held: Identifiable {
        let bot: Bot
        let position: Position
        var id: String { "\(bot.n)|\(position.id)" }
    }

    var body: some View {
        Screen {
            if let o = store.overview {
                let counts = Dictionary(uniqueKeysWithValues: o.allBots.map { ($0.n, $0.positions.count) })
                let held = o.allBots
                    .filter { picked == nil || $0.n == picked }
                    .flatMap { b in b.positions.map { Held(bot: b, position: $0) } }
                BotChips(selected: $picked, counts: counts)
                summary(held.map(\.position))
                if held.isEmpty {
                    EmptyNote("No open positions\(picked == nil ? "" : " on this bot"). A bot opens a trade when a coin breaks out on a 4-hour close.")
                        .placed()
                }
                ForEach(held) { h in
                    NavigationLink(value: Route.position(bot: h.bot.n, id: h.position.id)) {
                        PositionCard(bot: h.bot, position: h.position)
                    }
                    .buttonStyle(.plain)
                    .placed()
                }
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
        Figures {
            KeyValue("Open P&L") { MoneyText(usd: ps.compactMap(\.pnl).reduce(0, +), signed: true) }
            KeyValue("Value in trades") { MoneyText(usd: ps.compactMap(\.value).reduce(0, +)) }
            KeyValue("At risk") { MoneyText(usd: ps.compactMap(\.risk).reduce(0, +)) }
        }
        .placed(.first)
    }
}

struct PositionScreen: View {
    @EnvironmentObject private var store: Store
    let botN: Int
    let positionID: String
    @State private var resolution = "4h"

    private static let steps: [String: Double] = ["1h": 3600, "4h": 14400, "1d": 86400]

    var body: some View {
        let bot = store.overview?.bot(botN)
        let position = bot?.positions.first { $0.id == positionID }
        Screen {
            if let bot, let position {
                let bars = loaded(position)
                let story = bars.flatMap { Insights.story(position, candles: $0, step: Self.steps[resolution] ?? 14400, now: Date()) }
                header(bot, position)
                chart(position, bars)
                soFar(position, story)
                outcomes(position)
                protection(position)
                details(position)
                orderLog(bot, position)
            } else {
                EmptyNote("This position has closed. You'll find it under History.").placed(.first)
            }
        }
        .navigationTitle(position.map { Insights.coinKey($0.symbol) } ?? "Position")
        .navigationBarTitleDisplayMode(.inline)
        .task(id: "\(position?.coin ?? "")|\(resolution)|\(store.fetchedAt?.timeIntervalSince1970 ?? 0)") {
            if let coin = position?.coin { await store.loadCandles(symbol: coin, resolution: resolution) }
        }
    }

    private func loaded(_ p: Position) -> [Candle]? {
        if case .loaded(let bars) = store.candles(for: p.coin, resolution: resolution) { return bars }
        return nil
    }

    private func header(_ bot: Bot, _ p: Position) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 6) {
                BotBadge(n: bot.n, live: bot.isLive, small: true)
                Text(bot.title).font(Typo.note).foregroundStyle(Theme.muted).lineLimit(1)
                SideTag(isLong: p.isLong)
                Text("Perpetual · \(venueName(bot.venue))").font(Typo.small).foregroundStyle(Theme.muted).lineLimit(1)
            }
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 3) {
                    MoneyText(usd: p.mark, size: .figure, price: true)
                    Text("Price now · last 4-hour close").font(Typo.small).foregroundStyle(Theme.muted)
                }
                Spacer(minLength: 8)
                MoneyText(usd: p.pnl, size: .figure2, signed: true, align: .trailing,
                          extra: "\(Money.r(p.r)) · \(Money.pct(p.pct))", extraColor: Theme.tone(p.r))
            }
        }
        .foregroundStyle(Theme.text)
        .placed(.first)
    }

    private func chart(_ p: Position, _ bars: [Candle]?) -> some View {
        let long = p.isLong
        let step = Self.steps[resolution] ?? 14400
        let opened = Clock.parse(p.openedAt)?.timeIntervalSince1970
        return VStack(spacing: 10) {
            Picker("Candles", selection: $resolution) {
                Text("1H").tag("1h")
                Text("4H").tag("4h")
                Text("1D").tag("1d")
            }
            .pickerStyle(.segmented)
            if let bars {
                let shown = Array(bars.suffix(60))
                PriceChart(
                    bars: shown, step: step,
                    levels: [
                        .init(price: p.target, color: Theme.up, label: "Target", below: !long),
                        .init(price: p.entry, color: Theme.muted, label: "Entry"),
                        .init(price: p.stop, color: Theme.down, label: "Stop loss", below: long),
                        .init(price: p.mark, color: Theme.text, dash: [1, 3]),
                    ],
                    marks: opened.flatMap { at in
                        guard let entry = p.entry, let first = shown.first, at >= first.time else { return nil }
                        return [PriceChart.Mark(time: at, price: entry, color: Theme.text)]
                    } ?? [],
                    span: opened.map { $0...Date().timeIntervalSince1970 },
                    summary: "\(p.coin) price candles. Entry \(Money.inr(p.entry, rate: store.rate)), stop \(Money.inr(p.stop, rate: store.rate)), target \(Money.inr(p.target, rate: store.rate))."
                )
            } else if store.candles(for: p.coin, resolution: resolution) == .failed {
                Text("Chart unavailable right now").font(Typo.note).foregroundStyle(Theme.muted).frame(maxWidth: .infinity, minHeight: 120)
            } else {
                ProgressView().tint(Theme.muted).frame(maxWidth: .infinity, minHeight: 120)
            }
        }
        .placed()
    }

    private func soFar(_ p: Position, _ story: TradeStory?) -> some View {
        let opened = Clock.parse(p.openedAt)
        return Block("So far") {
            VStack(alignment: .leading, spacing: 0) {
                PositionBar(position: p, story: story, legend: true).padding(Space.inset)
                if let opened {
                    Hairline()
                    FactRow("Time in the trade", note: "Opened \(Clock.when(opened)) IST") {
                        Text(Clock.span(Date().timeIntervalSince(opened)))
                    }
                }
                if let best = story?.best {
                    Hairline()
                    FactRow("Best point so far", note: Clock.when(Date(timeIntervalSince1970: best.time))) {
                        MoneyText(usd: best.money, signed: true, align: .trailing, extra: best.r.map { Money.r($0) })
                    }
                }
                if let worst = story?.worst {
                    Hairline()
                    FactRow("Worst point so far", note: Clock.when(Date(timeIntervalSince1970: worst.time))) {
                        MoneyText(usd: worst.money, signed: true, align: .trailing, extra: worst.r.map { Money.r($0) })
                    }
                }
            }
            .listCard()
            if opened != nil, story == nil {
                Footnote("Switch the chart to 4H or 1D to see the best and worst points of the whole trade.")
            }
        }
    }

    @ViewBuilder private func outcomes(_ p: Position) -> some View {
        if p.target != nil || p.stop != nil {
            HStack(spacing: 10) {
                if p.target != nil { outcome("If it reaches the target", p.pnl(at: p.target), Theme.upBg) }
                if p.stop != nil { outcome("If it hits the stop", p.pnl(at: p.stop), Theme.downBg) }
            }
            .placed()
        }
    }

    private func outcome(_ label: String, _ usd: Double?, _ fill: Color) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(label).font(Typo.small).foregroundStyle(Theme.text)
            MoneyText(usd: usd, size: .figure2, signed: true)
        }
        .padding(Space.inset)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(fill, in: RoundedRectangle(cornerRadius: Space.radius))
    }

    private func protection(_ p: Position) -> some View {
        Block("Orders protecting this trade") {
            VStack(spacing: 0) {
                orderRow("Stop loss", p.stop, "\((p.stopMode ?? "fixed").capitalizedFirst). Closes the trade as a loss.", p.isProtected)
                if p.target != nil {
                    Hairline()
                    orderRow("Take profit", p.target, "Closes the trade as a win.", p.isProtected)
                }
            }
            .listCard()
            Footnote("These orders sit on the exchange, so they work even if the bot or the server is down.\(p.stopUpdatedAt.map { " The stop last moved \(Clock.when($0)) IST." } ?? "")")
        }
    }

    private func orderRow(_ kind: String, _ price: Double?, _ note: String, _ ok: Bool) -> some View {
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 4) {
                (Text("\(kind) at ") + inlineMoney(price, rate: store.rate, price: true)).font(Typo.value)
                Text(note).font(Typo.small).foregroundStyle(Theme.muted)
            }
            Spacer(minLength: 8)
            StatusLabel(text: ok ? "Working" : "Check", health: ok ? .ok : .warn)
        }
        .row()
    }

    private func details(_ p: Position) -> some View {
        Block("The numbers") {
            VStack(spacing: 0) {
                FactRow("Entry price") { MoneyText(usd: p.entry, align: .trailing, price: true) }
                Hairline()
                FactRow("Size") { Text(units(p.units)) }
                Hairline()
                FactRow("Position value") { MoneyText(usd: p.value, align: .trailing) }
                Hairline()
                FactRow("Risk if stopped now") { MoneyText(usd: p.risk, align: .trailing) }
                if let t = p.timeStopAt {
                    Hairline()
                    FactRow("Closes by itself", note: "if neither order is hit by then") { Text("\(Clock.when(t)) IST") }
                }
            }
            .listCard()
        }
    }

    private func orderLog(_ bot: Bot, _ p: Position) -> some View {
        let log = Array((bot.orders ?? []).filter { $0.symbol == p.symbol }.prefix(8))
        return Block("Orders the bot sent") {
            if log.isEmpty {
                EmptyNote("No order records for this coin.")
            } else {
                Rows(items: log) { o in EventRow(time: Clock.when(o.at), text: orderText(o)) }
            }
        }
    }

    private func orderText(_ o: Order) -> Text {
        let side = (o.side ?? "").lowercased() == "buy" ? "Buy" : "Sell"
        let what = Text("\(side) · \((o.state ?? "").replacingOccurrences(of: "_", with: " "))")
        guard let price = o.price else { return what }
        return what + Text(" at ") + inlineMoney(price, rate: store.rate, price: true)
    }
}

extension String {
    /// "trailing (each 4h close)" -> "Trailing (each 4h close)".
    var capitalizedFirst: String { prefix(1).uppercased() + dropFirst() }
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
                    StateBanner(bot: bot, gap: .first)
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
                        .font(Typo.noteStrong)
                        .foregroundStyle(stopped ? Theme.up : Theme.down)
                }
            }
        }
    }

    private func head(_ bot: Bot) -> some View {
        let tagline = bot.kind == "live" ? "real money on Delta India" : (bot.kind == "demo" ? "Binance demo account" : "paper money, no real trades")
        return BalanceHead(bot: bot, tagline: tagline) {
            HStack(spacing: 6) {
                StatusLabel(text: bot.stateShort, health: bot.health)
                Text("· next decision \(Clock.time(store.overview?.nextDecision)) IST")
                    .font(Typo.note).foregroundStyle(Theme.muted).lineLimit(1)
            }
        }
    }

    private func dipCard(_ bot: Bot) -> some View {
        let dip = Insights.biggestDip(bot.points)
        return Figures {
            KeyValue("Biggest dip so far", note: dip.amount < 0 ? Money.pct(dip.pct) + " from the high" : "none yet") {
                MoneyText(usd: dip.amount, color: dip.amount < 0 ? Theme.down : Theme.text)
            }
            KeyValue("Started with") { MoneyText(usd: bot.initial) }
        }
        .placed()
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
                FactRow("Balance") { MoneyText(usd: bot.balance, size: .row, align: .trailing) }
                    .background(Theme.s2)
            }
            .listCard()
            Footnote(Text("Fees and GST paid so far: ") + inlineMoney(bot.stats?.fees, rate: store.rate) + Text(". They are already taken out of the closed trades."))
        }
    }

    private func positions(_ bot: Bot) -> some View {
        Block("Open positions", trailing: { BlockNote("\(bot.positions.count)") }) {
            if bot.positions.isEmpty {
                EmptyNote("No open positions.")
            } else {
                Rows(items: bot.positions) { p in
                    NavigationLink(value: Route.position(bot: bot.n, id: p.id)) {
                        PositionRow(position: p, note: opened(p))
                    }
                    .buttonStyle(.plain)
                }
            }
        }
    }

    private func opened(_ p: Position) -> String {
        guard let at = Clock.parse(p.openedAt) else { return "Open now" }
        return "Opened \(Clock.when(at)) · \(Clock.span(Date().timeIntervalSince(at)))"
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
                EmptyNote("This bot doesn't report its account limits.")
            }
        }
    }

    private func lastTrades(_ bot: Bot) -> some View {
        let last = bot.trades.prefix(3).map { TradeRef(bot: bot.n, trade: $0) }
        return Block("Last closed trades", trailing: {
            if bot.trades.count > last.count {
                BlockLink(title: "See all \(bot.trades.count)") {
                    store.historyBot = bot.n
                    store.historyPicked = true
                    store.tab = .history
                }
            }
        }) {
            if last.isEmpty {
                EmptyNote("No closed trades yet.")
            } else {
                Rows(items: last) { TradeRow(ref: $0, showBot: false) }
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
                banner(o).placed(.first)
                Block("Every bot") {
                    Rows(items: o.allBots) { BotHealthRow(bot: $0) }
                }
                alerts(o)
                audit(o)
            }
        }
        .navigationTitle("Health")
        .toolbar { ToolbarItem(placement: .topBarTrailing) { UpdatedClock() } }
    }

    private func banner(_ o: Overview) -> Banner {
        let bad = o.allBots.filter { $0.health != .ok }
        let firing = o.problems
        if bad.isEmpty && firing.isEmpty {
            return Banner(title: "Everything is working", message: "Every bot is answering and no alert is firing.", tone: .info)
        }
        let title = bad.isEmpty
            ? "\(firing.count) alert\(firing.count == 1 ? "" : "s") firing"
            : "\(bad.count) \(bad.count == 1 ? "bot needs" : "bots need") a look"
        let lines = bad.map { b in "\(b.title): \(b.stateText).\(b.state?.sentence.map { " \($0)" } ?? "")" }
        return Banner(title: title, message: (lines + ["Open trades keep their stops on the exchange."]).joined(separator: " "))
    }

    private func alerts(_ o: Overview) -> some View {
        let firing = o.problems
        return Block("Alerts firing now", trailing: { BlockNote("\(firing.count)") }) {
            if o.alerts == nil {
                EmptyNote("Alerts are not connected to this app.")
            } else {
                if firing.isEmpty {
                    EmptyNote("No alerts firing. The same alerts go to Telegram.")
                } else {
                    Rows(items: firing) { a in
                        EventRow(time: Clock.when(a.since),
                                 text: Text(a.summary ?? a.name ?? "Alert") + Text(a.bot.map { " · \($0)" } ?? "").foregroundColor(Theme.muted),
                                 note: a.action)
                    }
                }
                if let beat = o.heartbeat {
                    Footnote("The alert system is alive: its heartbeat has run since \(Clock.when(beat.since, time: false)).")
                } else {
                    Footnote(Text("The alert system's heartbeat is missing, so alerts may not be reaching you.").foregroundColor(Theme.warn))
                }
            }
        }
    }

    private func audit(_ o: Overview) -> some View {
        let rows = Array(Insights.audit(o).prefix(15))
        return Block("Stops and restarts") {
            if rows.isEmpty {
                EmptyNote("No stops or restarts yet.")
            } else {
                Rows(items: rows) { row in
                    EventRow(time: Clock.when(row.entry.at),
                             text: Text("\(row.bot): \(row.entry.verb)\(row.entry.succeeded == false ? " (refused)" : "")."),
                             note: row.entry.reason)
                }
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
                    Text(bot.title).font(Typo.title).lineLimit(1)
                    Spacer(minLength: 8)
                    summary(comps)
                    if !comps.isEmpty {
                        Image(systemName: "chevron.down")
                            .font(.system(.caption, weight: .semibold))
                            .foregroundStyle(Theme.muted)
                            .rotationEffect(.degrees(open ? 180 : 0))
                    }
                }
                .row()
            }
            .buttonStyle(.plain)
            .disabled(comps.isEmpty)
            .accessibilityHint(comps.isEmpty ? "" : "Shows each check")
            if open {
                ForEach(comps) { c in
                    Hairline()
                    HStack(spacing: 10) {
                        VStack(alignment: .leading, spacing: 3) {
                            Text(c.name ?? "Check").font(Typo.value)
                            if let detail = c.detail, !detail.isEmpty {
                                Text(detail).font(Typo.small).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                            }
                        }
                        Spacer(minLength: 8)
                        Image(systemName: c.isHealthy ? "checkmark.circle" : "exclamationmark.triangle")
                            .font(Typo.noteStrong)
                            .foregroundStyle(c.isHealthy ? Theme.up : Theme.warn)
                            .accessibilityLabel(c.isHealthy ? "Working" : "Has a problem")
                    }
                    .foregroundStyle(Theme.text)
                    .padding(.leading, Space.inset + 36)
                    .padding(.trailing, Space.inset)
                    .padding(.vertical, 12)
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
            StatusLabel(text: bot.stateShort, health: bot.health)
        }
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
                    .font(Typo.body)
                    .foregroundStyle(Theme.text)
                    .fixedSize(horizontal: false, vertical: true)
                    .placed(.first)
                Block("Which bot?") {
                    Rows(items: o.allBots) { pickRow($0) }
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
            HStack(spacing: 10) {
                Image(systemName: on ? "checkmark.square.fill" : "square")
                    .font(.system(.title3))
                    .foregroundStyle(on ? Theme.accent : Theme.muted)
                BotBadge(n: b.n, live: b.isLive)
                VStack(alignment: .leading, spacing: 4) {
                    Text(b.title).font(Typo.title).lineLimit(1)
                    Text("\(b.kindText) · \(b.positions.count) open position\(b.positions.count == 1 ? "" : "s")")
                        .font(Typo.small).foregroundStyle(Theme.muted).lineLimit(1)
                }
                Spacer(minLength: 8)
                StatusLabel(text: b.stateShort, health: b.health)
            }
            .row()
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(on ? .isSelected : [])
    }

    private var form: some View {
        let ready = !store.controlPicks.isEmpty && !busy
        return Block("Stop or restart") {
            VStack(alignment: .leading, spacing: 8) {
                Text("Why? This goes in the bot's log.").font(Typo.noteStrong)
                TextField("For example: travelling for two days", text: $reason)
                    .textInputAutocapitalization(.sentences)
                    .modifier(FieldBox())
                Text("Operator token").font(Typo.noteStrong).padding(.top, 6)
                SecureField("OPERATOR_TOKEN from the server's .env", text: $store.token)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .modifier(FieldBox())
                Toggle("Remember the token on this iPhone (Keychain)", isOn: $store.rememberToken)
                    .font(Typo.note)
                    .foregroundStyle(Theme.muted)
                    .tint(Theme.accent)
                    .frame(minHeight: 44)
                HStack(spacing: 10) {
                    Button {
                        ask("halt")
                    } label: {
                        Label("Stop", systemImage: "stop.fill")
                            .font(Typo.section)
                            .frame(maxWidth: .infinity, minHeight: 52)
                            .foregroundStyle(Theme.bg)
                            .background(Theme.down, in: RoundedRectangle(cornerRadius: Space.radius))
                    }
                    Button {
                        ask("resume")
                    } label: {
                        Label("Restart", systemImage: "play.fill")
                            .font(Typo.section)
                            .frame(maxWidth: .infinity, minHeight: 52)
                            .foregroundStyle(Theme.text)
                            .background(Theme.s2, in: RoundedRectangle(cornerRadius: Space.radius))
                            .overlay(RoundedRectangle(cornerRadius: Space.radius).stroke(Theme.line))
                    }
                }
                .buttonStyle(.plain)
                .disabled(!ready)
                .opacity(ready ? 1 : 0.45)
                Text(store.controlPicks.isEmpty ? "Tick the bots above first." : "Acts on: \(pickedBots.map(\.title).joined(separator: ", "))")
                    .font(Typo.small)
                    .foregroundStyle(Theme.muted)
                    .frame(maxWidth: .infinity)
                if busy { ProgressView().tint(Theme.muted).frame(maxWidth: .infinity) }
                ForEach(outcomes) { r in
                    Label(r.text, systemImage: r.ok ? "checkmark.circle" : "xmark.circle")
                        .font(Typo.note)
                        .foregroundStyle(r.ok ? Theme.up : Theme.down)
                }
            }
            .foregroundStyle(Theme.text)
        }
    }

    private func stoppedList(_ o: Overview) -> some View {
        let stopped = o.allBots.filter { $0.stateName == "stopped" }
        return Block("Stopped right now") {
            if stopped.isEmpty {
                EmptyNote("No bot is stopped.")
            } else {
                Rows(items: stopped) { b in
                    HStack(spacing: 10) {
                        BotBadge(n: b.n, live: b.isLive)
                        VStack(alignment: .leading, spacing: 4) {
                            Text(b.title).font(Typo.title)
                            Text("Since \(Clock.when(b.state?.since)) IST\(b.state?.reason.map { " · \($0)" } ?? "")")
                                .font(Typo.small).foregroundStyle(Theme.muted)
                        }
                        Spacer()
                    }
                    .row()
                }
            }
        }
    }

    private var appSettings: some View {
        Block("This app") {
            Button {
                store.showSettings = true
            } label: {
                HStack(spacing: 10) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Server address").font(Typo.title)
                        Text(store.address).font(Typo.small.monospaced()).foregroundStyle(Theme.muted).lineLimit(1)
                    }
                    Spacer(minLength: 8)
                    Chevron()
                }
                .row()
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
