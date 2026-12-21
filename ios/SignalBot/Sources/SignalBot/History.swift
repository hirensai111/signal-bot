import CoreTransferable
import SignalCore
import SwiftUI
import UniformTypeIdentifiers

// MARK: - History: every closed trade, and what they add up to

struct HistoryScreen: View {
    @EnvironmentObject private var store: Store
    @State private var result: ResultFilter = .all
    @State private var coin: String?

    var body: some View {
        Screen {
            if let o = store.overview {
                let trades = Insights.trades(o, bot: store.historyBot, coin: coin, result: result)
                BotChips(selected: $store.historyBot, allLabel: "All bots")
                Picker("Result", selection: $result) {
                    ForEach(ResultFilter.allCases, id: \.self) { Text($0.rawValue).tag($0) }
                }
                .pickerStyle(.segmented)
                .placed(.first)
                if let coin { coinFilter(coin) }
                if trades.isEmpty {
                    EmptyNote(emptyText(o)).placed(.section)
                } else {
                    let stats = Insights.stats(trades)
                    summary(trades, stats, who: store.historyBot.flatMap { o.bot($0)?.title } ?? "all bots")
                    more(trades, o)
                    numbers(stats)
                    extremes(stats)
                    if coin == nil { coins(trades) }
                    months(trades)
                }
            }
        }
        .navigationTitle("History")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar { ToolbarItem(placement: .topBarTrailing) { UpdatedClock() } }
        .onAppear {
            // open on the real-money bot once it has trades to show
            guard !store.historyPicked, let o = store.overview else { return }
            store.historyPicked = true
            if let live = o.live, !live.trades.isEmpty { store.historyBot = live.n }
        }
    }

    private func emptyText(_ o: Overview) -> String {
        if coin != nil || result != .all { return "No trades match this filter." }
        let who = store.historyBot.flatMap { o.bot($0)?.title }
        return "No closed trades\(who.map { " on \($0)" } ?? "") yet. A trade shows here once it has closed."
    }

    private func coinFilter(_ coin: String) -> some View {
        HStack(spacing: 10) {
            Text("Only \(coin) trades").font(Typo.noteStrong)
            Spacer()
            Button("Show every coin") { self.coin = nil }.font(Typo.noteStrong).frame(minHeight: 30)
        }
        .foregroundStyle(Theme.text)
        .card()
        .placed()
    }

    private func summary(_ trades: [TradeRef], _ s: TradeStats, who: String) -> some View {
        let winShare = CGFloat(s.wins) / CGFloat(max(s.count, 1))
        let recent = Array(trades.prefix(30).reversed())
        return VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 3) {
                    MoneyText(usd: s.net, size: .figure, signed: true)
                    Text("\(s.count) closed \(s.count == 1 ? "trade" : "trades") on \(who), after fees")
                        .font(Typo.small).foregroundStyle(Theme.muted)
                }
                Spacer(minLength: 8)
                ChangePill(text: Money.r(s.totalR), value: s.totalR)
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
                VStack(alignment: .leading, spacing: 2) {
                    Text("\(s.wins) won").font(Typo.smallStrong).foregroundStyle(Theme.up)
                    MoneyText(usd: s.won, size: .small, signed: true)
                }
                Spacer()
                VStack(alignment: .trailing, spacing: 2) {
                    Text("\(s.losses) lost").font(Typo.smallStrong).foregroundStyle(Theme.down)
                    MoneyText(usd: s.lost, size: .small, signed: true, align: .trailing)
                }
            }
            .padding(.top, 8)
            if recent.count > 1 {
                Hairline().padding(.top, 14)
                HStack(spacing: 3) {
                    ForEach(recent) { ref in
                        RoundedRectangle(cornerRadius: 2)
                            .fill(ref.trade.won ? Theme.up : Theme.down)
                            .frame(maxWidth: 14, minHeight: 16, maxHeight: 16)
                    }
                    Spacer(minLength: 0)
                }
                .padding(.top, 14)
                .accessibilityHidden(true)
                Text(runText(recent.count, s.streak))
                    .font(Typo.small).foregroundStyle(Theme.muted).padding(.top, 8)
            }
        }
        .foregroundStyle(Theme.text)
        .card()
        .placed()
    }

    /// The calendar, and the trades on screen as a spreadsheet file.
    private func more(_ trades: [TradeRef], _ o: Overview) -> some View {
        let names = Dictionary(uniqueKeysWithValues: o.allBots.map { ($0.n, $0.title) })
        let file = TradesFile(text: Insights.csv(trades, names: names, rate: store.rate),
                              name: "Signal Bot trades \(Clock.dayKey(Date()))")
        return VStack(spacing: 0) {
            NavigationLink(value: Route.calendar) {
                moreRow("calendar", "Calendar", "Each day's result, month by month") { Chevron() }
            }
            .buttonStyle(.plain)
            Hairline()
            ShareLink(item: file, preview: SharePreview(file.name)) {
                moreRow("square.and.arrow.up", "Export these \(trades.count) trades", "A spreadsheet file with prices, fees and results") { EmptyView() }
            }
            .buttonStyle(.plain)
        }
        .listCard()
        .placed()
    }

    private func moreRow<Trailing: View>(_ symbol: String, _ title: String, _ note: String,
                                        @ViewBuilder trailing: () -> Trailing) -> some View {
        HStack(spacing: 12) {
            Image(systemName: symbol)
                .font(.system(.body, weight: .semibold))
                .foregroundStyle(Theme.accent)
                .frame(width: 26)
            VStack(alignment: .leading, spacing: 4) {
                Text(title).font(Typo.title)
                Text(note).font(Typo.small).foregroundStyle(Theme.muted)
            }
            Spacer(minLength: 8)
            trailing()
        }
        .row()
    }

    private func runText(_ shown: Int, _ streak: Int) -> String {
        let run = abs(streak)
        let now = run < 2 ? "" : " Now on a run of \(run) \(streak > 0 ? "wins" : "losses")."
        return "The last \(shown) trades, oldest on the left.\(now)"
    }

    private func numbers(_ s: TradeStats) -> some View {
        Block("In numbers") {
            VStack(spacing: 0) {
                FactRow("Win rate", note: "\(s.wins) of \(s.count) trades") {
                    Text(s.winRate.map { String(format: "%.0f%%", $0) } ?? "—")
                }
                Hairline()
                FactRow("Average win") { MoneyText(usd: s.averageWin, signed: true, align: .trailing) }
                Hairline()
                FactRow("Average loss") { MoneyText(usd: s.averageLoss, signed: true, align: .trailing) }
                Hairline()
                FactRow("Average trade", note: "in units of the money it risked (R)") {
                    Text(Money.r(s.averageR)).foregroundStyle(Theme.tone(s.averageR))
                }
                if let factor = s.profitFactor {
                    Hairline()
                    FactRow("Won for every ₹1 lost") { Text(String(format: "₹%.2f", factor)) }
                }
                Hairline()
                FactRow("Longest run of wins") { Text(runs(s.longestWins)) }
                Hairline()
                FactRow("Longest run of losses") { Text(runs(s.longestLosses)) }
                if let hold = s.averageHold {
                    Hairline()
                    FactRow("Average time in a trade") { Text(Clock.span(hold)) }
                }
                Hairline()
                FactRow("Fees paid", note: "already taken out of the results") { MoneyText(usd: s.fees, align: .trailing) }
            }
            .listCard()
        }
    }

    private func runs(_ n: Int) -> String { n == 0 ? "—" : "\(n) \(n == 1 ? "trade" : "trades")" }

    @ViewBuilder private func extremes(_ s: TradeStats) -> some View {
        if s.count > 2, let best = s.best, let worst = s.worst, best.id != worst.id {
            Block("Best and worst trade") {
                Rows(items: [best, worst]) { TradeRow(ref: $0) }
            }
        }
    }

    private func coins(_ trades: [TradeRef]) -> some View {
        let all = Insights.byCoin(trades)
        return Block("By coin", trailing: { BlockNote("\(all.count) \(all.count == 1 ? "coin" : "coins")") }) {
            Rows(items: all) { c in
                Button {
                    coin = c.coin
                } label: {
                    HStack(spacing: 10) {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(c.coin).font(Typo.title)
                            Text("\(c.count) \(c.count == 1 ? "trade" : "trades") · \(c.wins) won")
                                .font(Typo.small).foregroundStyle(Theme.muted)
                        }
                        Spacer(minLength: 8)
                        MoneyText(usd: c.net, size: .row, signed: true, align: .trailing,
                                  extra: Money.r(c.totalR), extraColor: Theme.tone(c.totalR))
                        Image(systemName: "line.3.horizontal.decrease")
                            .font(.system(.caption, weight: .semibold))
                            .foregroundStyle(Theme.muted)
                            .accessibilityHidden(true)
                    }
                    .row()
                }
                .buttonStyle(.plain)
                .accessibilityHint("Shows only this coin's trades")
            }
            Footnote("Tap a coin to see only its trades.")
        }
    }

    @ViewBuilder private func months(_ trades: [TradeRef]) -> some View {
        let shown = Array(trades.prefix(300))
        ForEach(Insights.months(shown)) { month in
            Block(month.title, trailing: { BlockNote(Money.inr(month.net, rate: store.rate, sign: true)) }) {
                Rows(items: month.trades) { TradeRow(ref: $0, showBot: store.historyBot == nil) }
            }
        }
        if trades.count > shown.count {
            Footnote("Showing the newest \(shown.count) of \(trades.count) trades. Pick a bot or a coin to see older ones.")
                .placed()
        }
    }
}

// MARK: - One closed trade: how it played

struct TradeScreen: View {
    @EnvironmentObject private var store: Store
    let botN: Int
    let tradeID: String
    @State private var window: CandleWindow?

    var body: some View {
        let bot = store.overview?.bot(botN)
        let trade = bot?.trades.first { $0.id == tradeID }
        Screen {
            if let bot, let trade {
                let bars = loaded(trade)
                let story = bars.flatMap { Insights.story(trade, candles: $0, step: window?.step ?? 3600) }
                header(bot, trade, story)
                chart(trade, bars)
                played(trade, story)
                steps(trade)
                numbers(trade)
            } else {
                EmptyNote("This trade is no longer in the bot's list of closed trades.").placed(.first)
            }
        }
        .navigationTitle(trade.map { Insights.coinKey($0.symbol) } ?? "Trade")
        .navigationBarTitleDisplayMode(.inline)
        .task(id: tradeID) {
            guard let trade, let closed = Clock.parse(trade.closedAt) else { return }
            let chosen = Insights.window(opened: Clock.parse(trade.openedAt), closed: closed, now: Date())
            window = chosen
            await store.loadCandles(symbol: trade.coin, window: chosen)
        }
    }

    private func loaded(_ t: Trade) -> [Candle]? {
        guard let window, case .loaded(let bars) = store.candles(for: t.coin, window: window) else { return nil }
        return bars
    }

    private func header(_ bot: Bot, _ t: Trade, _ story: TradeStory?) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 6) {
                BotBadge(n: bot.n, live: bot.isLive, small: true)
                Text(bot.title).font(Typo.note).foregroundStyle(Theme.muted).lineLimit(1)
                SideTag(isLong: t.isLong)
                Text("Closed \(Clock.when(t.closedAt)) IST").font(Typo.small).foregroundStyle(Theme.muted).lineLimit(1)
            }
            HStack(alignment: .top) {
                MoneyText(usd: t.money, size: .figure, signed: true)
                Spacer(minLength: 8)
                VStack(alignment: .trailing, spacing: 4) {
                    if let r = t.r { ChangePill(text: Money.r(r), value: r) }
                    if let pct = t.pct {
                        Text("\(Money.pct(pct)) price move").font(Typo.small).foregroundStyle(Theme.muted).monospacedDigit()
                    }
                }
            }
            Text(Insights.verdict(t, story: story))
                .font(Typo.body)
                .fixedSize(horizontal: false, vertical: true)
        }
        .foregroundStyle(Theme.text)
        .placed(.first)
    }

    // MARK: Chart

    private func chart(_ t: Trade, _ bars: [Candle]?) -> some View {
        let opened = Clock.parse(t.openedAt)?.timeIntervalSince1970
        let closed = Clock.parse(t.closedAt)?.timeIntervalSince1970
        return VStack(alignment: .leading, spacing: 10) {
            if let bars, let window {
                PriceChart(bars: bars, step: window.step, levels: levels(t), marks: marks(t, opened, closed),
                           span: span(opened, closed),
                           summary: "\(t.coin) price candles while this trade was open. Entry \(Money.inr(t.entry, rate: store.rate)), exit \(Money.inr(t.exit, rate: store.rate)).")
                Footnote("\(window.name) candles from Delta India.\(opened == nil ? "" : " The lighter band is the time the trade was open; the dots are where it got in and out.")")
            } else if let window, store.candles(for: t.coin, window: window) == .failed {
                Text("The chart for this trade is unavailable right now")
                    .font(Typo.note).foregroundStyle(Theme.muted).frame(maxWidth: .infinity, minHeight: 120)
            } else {
                ProgressView().tint(Theme.muted).frame(maxWidth: .infinity, minHeight: 120)
            }
        }
        .placed()
    }

    private func levels(_ t: Trade) -> [PriceChart.Level] {
        let long = t.isLong
        var out: [PriceChart.Level] = [
            .init(price: t.target, color: Theme.up, label: "Target", below: !long),
            .init(price: t.entry, color: Theme.muted, label: "Entry"),
        ]
        if t.stopMoved {
            out.append(.init(price: t.initialStop, color: Theme.downDim, label: "First stop", below: long))
            out.append(.init(price: t.finalStop, color: Theme.down, label: "Last stop", below: long))
        } else {
            out.append(.init(price: t.initialStop, color: Theme.down, label: "Stop loss", below: long))
        }
        // the exit gets its own line only when it is not already sitting on a stop or the target
        if let exit = t.exit {
            let taken = [t.target, t.initialStop, t.finalStop].compactMap { $0 }
            if !taken.contains(where: { abs($0 - exit) <= abs(exit) * 0.0015 }) {
                out.append(.init(price: exit, color: Theme.text, dash: [1, 3]))
            }
        }
        return out
    }

    private func marks(_ t: Trade, _ opened: Double?, _ closed: Double?) -> [PriceChart.Mark] {
        var out: [PriceChart.Mark] = []
        if let opened, let entry = t.entry { out.append(.init(time: opened, price: entry, color: Theme.text)) }
        if let closed, let exit = t.exit { out.append(.init(time: closed, price: exit, color: t.won ? Theme.up : Theme.down)) }
        return out
    }

    private func span(_ opened: Double?, _ closed: Double?) -> ClosedRange<Double>? {
        guard let opened, let closed, closed > opened else { return nil }
        return opened...closed
    }

    // MARK: How it played

    private func played(_ t: Trade, _ story: TradeStory?) -> some View {
        Block("How it played") {
            VStack(alignment: .leading, spacing: 0) {
                if let entry = t.entry, let stop = t.initialStop {
                    TradeBar(isLong: t.isLong, entry: entry, stop: stop, target: t.target,
                             marks: barMarks(t, story), legend: true)
                        .padding(Space.inset)
                    Hairline()
                }
                if let best = story?.best {
                    FactRow("Best point", note: Clock.when(Date(timeIntervalSince1970: best.time))) {
                        MoneyText(usd: best.money, signed: true, align: .trailing, extra: best.r.map { Money.r($0) })
                    }
                    Hairline()
                }
                if let worst = story?.worst {
                    FactRow("Worst point", note: Clock.when(Date(timeIntervalSince1970: worst.time))) {
                        MoneyText(usd: worst.money, signed: true, align: .trailing, extra: worst.r.map { Money.r($0) })
                    }
                    Hairline()
                }
                FactRow("Closed", note: (t.why ?? "closed").capitalizedFirst) {
                    MoneyText(usd: t.money, signed: true, align: .trailing, extra: t.r.map { Money.r($0) })
                }
                if t.won, let kept = story?.kept {
                    Hairline()
                    FactRow("Kept of its best open profit") { Text("\(Int((kept * 100).rounded()))%") }
                }
                if let held = t.heldSeconds {
                    Hairline()
                    FactRow("Time in the trade") { Text(Clock.span(held)) }
                }
            }
            .listCard()
            if t.openedAt == nil {
                Footnote("The bot's record of this trade has no opening time, so its best and worst points can't be worked out.")
            } else if story != nil {
                Footnote("Best and worst points are read from the candles above, so they are close, not exact to the rupee.")
            }
        }
    }

    private func barMarks(_ t: Trade, _ story: TradeStory?) -> [TradeBar.Mark] {
        var out: [TradeBar.Mark] = []
        if t.stopMoved, let last = t.finalStop { out.append(.init(kind: .stop, price: last, label: "Last stop")) }
        if let worst = story?.worst { out.append(.init(kind: .worst, price: worst.price, label: "Worst")) }
        if let best = story?.best { out.append(.init(kind: .best, price: best.price, label: "Best")) }
        if let exit = t.exit { out.append(.init(kind: .exit, price: exit, label: "Closed")) }
        return out
    }

    // MARK: Step by step

    private func steps(_ t: Trade) -> some View {
        Block("Step by step") {
            VStack(spacing: 0) {
                if t.openedAt != nil {
                    EventRow(time: Clock.when(t.openedAt),
                             text: Text("\(t.isLong ? "Bought" : "Sold") \(units(t.units)) at ") + inlineMoney(t.entry, rate: store.rate, price: true),
                             note: plan(t))
                    Hairline()
                }
                if t.stopMoved {
                    EventRow(time: "On the way",
                             text: Text("Stop moved from ") + inlineMoney(t.initialStop, rate: store.rate, price: true)
                                 + Text(" to ") + inlineMoney(t.finalStop, rate: store.rate, price: true),
                             note: "A trailing stop follows the price at each 4-hour close.")
                    Hairline()
                }
                EventRow(time: Clock.when(t.closedAt),
                         text: Text("\((t.why ?? "closed").capitalizedFirst) at ") + inlineMoney(t.exit, rate: store.rate, price: true),
                         note: t.isLong ? "Sold to close." : "Bought back to close.")
            }
            .listCard()
        }
    }

    /// "Planned stop at ₹4.25, target at ₹3.99."
    private func plan(_ t: Trade) -> String? {
        var parts: [String] = []
        if let stop = t.initialStop { parts.append("stop at \(Money.inr(stop, rate: store.rate))") }
        if let target = t.target { parts.append("target at \(Money.inr(target, rate: store.rate))") }
        if parts.isEmpty { return nil }
        return "Planned " + parts.joined(separator: ", ") + "."
    }

    // MARK: The numbers

    private func numbers(_ t: Trade) -> some View {
        Block("The numbers") {
            VStack(spacing: 0) {
                FactRow("Entry price") { MoneyText(usd: t.entry, align: .trailing, price: true) }
                Hairline()
                FactRow("Exit price") { MoneyText(usd: t.exit, align: .trailing, price: true) }
                if let u = t.units {
                    Hairline()
                    FactRow("Size") { Text(units(u)) }
                    if let entry = t.entry {
                        Hairline()
                        FactRow("Position value at entry") { MoneyText(usd: entry * u, align: .trailing) }
                    }
                }
                if let risk = t.risk {
                    Hairline()
                    FactRow("Money risked", note: "entry to the first stop: this is 1R") { MoneyText(usd: risk, align: .trailing) }
                }
                if let gross = t.gross {
                    Hairline()
                    FactRow("Before fees") { MoneyText(usd: gross, signed: true, align: .trailing) }
                }
                Hairline()
                FactRow("Fees and GST") { MoneyText(usd: t.fees.map { -$0 }, signed: true, align: .trailing) }
                if let funding = t.funding, abs(funding) >= 0.005 {
                    Hairline()
                    FactRow("Funding", note: "paid or received for holding the position") {
                        MoneyText(usd: funding, signed: true, align: .trailing)
                    }
                }
                Hairline()
                FactRow("Result") { MoneyText(usd: t.money, size: .row, signed: true, align: .trailing) }
                    .background(Theme.s2)
            }
            .listCard()
            if let slip = t.slippage, abs(slip) >= 0.005 {
                Footnote(Text("It got in at a slightly \(slip < 0 ? "worse" : "better") price than planned, which \(slip < 0 ? "cost" : "saved") ")
                    + inlineMoney(abs(slip), rate: store.rate) + Text(". That is already inside the result."))
            }
        }
    }
}

/// The trades as a spreadsheet file for the share sheet (Files, Mail, Numbers, Excel).
struct TradesFile: Transferable {
    let text: String
    let name: String

    static var transferRepresentation: some TransferRepresentation {
        DataRepresentation(exportedContentType: .commaSeparatedText) { file in Data(file.text.utf8) }
            .suggestedFileName { $0.name }
    }
}

// MARK: - Calendar: each day's result

struct CalendarScreen: View {
    @EnvironmentObject private var store: Store
    @State private var monthKey: String?
    @State private var dayKey: String?

    var body: some View {
        Screen {
            if let o = store.overview {
                let trades = Insights.trades(o, bot: store.historyBot)
                let months = Insights.calendarMonths(trades, now: Date())
                let key = monthKey.flatMap { months.contains($0) ? $0 : nil } ?? months.first ?? ""
                BotChips(selected: $store.historyBot, allLabel: "All bots")
                if let grid = Insights.month(trades, key: key) {
                    pager(grid, months, key)
                    totals(grid)
                    table(grid)
                    Footnote("Each day shows the result of the trades that closed on it, after fees, in India time. Open trades are not counted until they close.")
                        .placed()
                    day(trades, grid)
                }
            }
        }
        .navigationTitle("Calendar")
        .navigationBarTitleDisplayMode(.inline)
    }

    // MARK: Month

    private func pager(_ grid: MonthGrid, _ months: [String], _ key: String) -> some View {
        let at = months.firstIndex(of: key) ?? 0
        return HStack {
            step("chevron.left", "Earlier month", to: at + 1 < months.count ? months[at + 1] : nil)
            Spacer()
            Text(grid.title).font(Typo.section).foregroundStyle(Theme.text).accessibilityAddTraits(.isHeader)
            Spacer()
            step("chevron.right", "Later month", to: at > 0 ? months[at - 1] : nil)
        }
        .placed(.first)
    }

    private func step(_ symbol: String, _ label: String, to key: String?) -> some View {
        Button {
            monthKey = key
            dayKey = nil
        } label: {
            Image(systemName: symbol)
                .font(.system(.body, weight: .semibold))
                .frame(width: 44, height: 44)
                .background(Theme.s2, in: Circle())
                .contentShape(Circle())
        }
        .buttonStyle(.plain)
        .foregroundStyle(key == nil ? Theme.muted.opacity(0.4) : Theme.text)
        .disabled(key == nil)
        .accessibilityLabel(label)
    }

    private func totals(_ grid: MonthGrid) -> some View {
        let days = grid.weeks.flatMap { $0 }.compactMap { $0 }.filter { $0.count > 0 }
        let good = days.filter { $0.net > 0 }.count
        return Figures {
            KeyValue("Month's result") { MoneyText(usd: grid.net, signed: true) }
            KeyValue("Trades closed", note: "\(grid.wins) won") { PlainValue("\(grid.count)") }
            KeyValue("Days in profit", note: "of \(days.count) with trades") { PlainValue("\(good)") }
        }
        .placed()
    }

    private func table(_ grid: MonthGrid) -> some View {
        VStack(spacing: 4) {
            HStack(spacing: 4) {
                ForEach(Array(["M", "T", "W", "T", "F", "S", "S"].enumerated()), id: \.offset) { _, letter in
                    Text(letter).frame(maxWidth: .infinity)
                }
                Text("Week").frame(maxWidth: .infinity)
            }
            .font(Typo.tag)
            .foregroundStyle(Theme.muted)
            .accessibilityHidden(true)
            ForEach(Array(grid.weeks.enumerated()), id: \.offset) { index, week in
                HStack(spacing: 4) {
                    ForEach(Array(week.enumerated()), id: \.offset) { _, cell in
                        if let cell { dayCell(cell, grid.largest) } else { Color.clear.frame(maxWidth: .infinity, minHeight: 46) }
                    }
                    weekCell(grid.weekNet(index), grid.weekCount(index))
                }
            }
        }
        .padding(10)
        .background(Theme.s1, in: RoundedRectangle(cornerRadius: Space.radius))
        .overlay(RoundedRectangle(cornerRadius: Space.radius).stroke(Theme.line))
        .placed()
    }

    /// A day: its number, and its result when trades closed on it. The fill is green or
    /// red and stronger for a bigger day; the sign is also written, so it never rests
    /// on colour alone.
    private func dayCell(_ cell: DayResult, _ largest: Double) -> some View {
        let traded = cell.count > 0
        let picked = dayKey == cell.key
        return Button {
            dayKey = picked ? nil : cell.key
        } label: {
            VStack(spacing: 2) {
                Text("\(cell.day)").font(Typo.tag).foregroundStyle(traded ? Theme.text : Theme.muted)
                Text(traded ? short(cell.net) : " ")
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundStyle(Theme.text)
                    .lineLimit(1)
                    .minimumScaleFactor(0.6)
            }
            .monospacedDigit()
            .frame(maxWidth: .infinity, minHeight: 46)
            .background(fill(cell, largest), in: RoundedRectangle(cornerRadius: 6))
            .overlay(RoundedRectangle(cornerRadius: 6).stroke(picked ? Theme.accent : Color.clear, lineWidth: 2))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(traded ? "\(cell.day): \(Money.inr(cell.net, rate: store.rate, sign: true)), \(cell.count) \(cell.count == 1 ? "trade" : "trades")" : "\(cell.day): no trades")
        .accessibilityAddTraits(picked ? .isSelected : [])
    }

    private func weekCell(_ net: Double, _ count: Int) -> some View {
        Text(count > 0 ? short(net) : "—")
            .font(.system(size: 10, weight: .bold))
            .monospacedDigit()
            .lineLimit(1)
            .minimumScaleFactor(0.6)
            .foregroundStyle(count > 0 ? Theme.tone(net) : Theme.muted)
            .frame(maxWidth: .infinity, minHeight: 46)
            .background(Theme.s2, in: RoundedRectangle(cornerRadius: 6))
    }

    private func fill(_ cell: DayResult, _ largest: Double) -> Color {
        guard cell.count > 0 else { return Theme.bg.opacity(0.5) }
        if abs(cell.net) < 0.005 { return Theme.s2 }
        let share = largest > 0 ? abs(cell.net) / largest : 1
        if cell.net > 0 { return share > 0.66 ? Theme.hex(0x1E7A5E) : share > 0.33 ? Theme.upDim : Theme.upBg }
        return share > 0.66 ? Theme.hex(0x8A3140) : share > 0.33 ? Theme.downDim : Theme.downBg
    }

    /// "+₹1.2k", "−₹840": rupees, short enough for a calendar square.
    private func short(_ usd: Double) -> String {
        let text = Money.inrShort(abs(usd), rate: store.rate)
        if abs(usd * store.rate) < 0.5 { return text }
        return (usd < 0 ? "−" : "+") + text
    }

    // MARK: One day

    @ViewBuilder private func day(_ trades: [TradeRef], _ grid: MonthGrid) -> some View {
        if let dayKey, let cell = grid.weeks.flatMap({ $0 }).compactMap({ $0 }).first(where: { $0.key == dayKey }) {
            let closed = Insights.trades(trades, onDay: dayKey)
            Block("\(cell.day) \(grid.title)", trailing: {
                if !closed.isEmpty { BlockNote(Money.inr(cell.net, rate: store.rate, sign: true)) }
            }) {
                if closed.isEmpty {
                    EmptyNote("No trades closed on this day.")
                } else {
                    Rows(items: closed) { TradeRow(ref: $0, showBot: store.historyBot == nil) }
                }
            }
        } else {
            Block("One day's trades") {
                EmptyNote(grid.count == 0 ? "No trades closed in \(grid.title)." : "Tap a day to see the trades that closed on it.")
            }
        }
    }
}

