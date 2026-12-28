import Foundation
import Testing
@testable import SignalCore

private func fixture(_ name: String) throws -> Data {
    let url = try #require(Bundle.module.url(forResource: name, withExtension: "json", subdirectory: "Fixtures"))
    return try Data(contentsOf: url)
}

@Suite struct Decode {
    @Test func anOpenTradeSaysWhetherItsPriceIsLive() throws {
        let json = #"{"bots":[{"n":1,"open":[{"id":"a","mark":39.3,"mark_live":true},{"id":"b","mark":0.51,"mark_live":false},{"id":"c","mark":7.4}]}]}"#
        let open = try #require(try Decoding.overview(Data(json.utf8)).bot(1)?.positions)
        #expect(open.map(\.markLive) == [true, false, nil])  // nil: an older server
        #expect(open.map(\.mark) == [39.3, 0.51, 7.4])
    }

    @Test func theServersOverviewDecodesEveryBot() throws {
        let o = try Decoding.overview(fixture("overview"))
        #expect(o.rate == 85)
        #expect(o.allBots.map(\.n) == [1, 2, 3, 4, 5])
        let live = try #require(o.live)
        #expect(live.n == 1 && live.isOnline && live.health == .ok)
        #expect(live.balance == 1452.71)
        #expect(live.positions.count == 2 && live.trades.count == 9)
        #expect(live.points.count > 100)
        #expect(live.limits?.maxOpenRiskPct == 6)
        #expect(o.bot(5)?.health == .warn)
        #expect(Clock.parse(o.generatedAt) != nil)
    }

    @Test func theStrategyIsATableOnRealBotsAndANameOnOldOnes() throws {
        let o = try Decoding.overview(fixture("overview"))
        #expect(o.live?.strategy?.name == "trend_portfolio_tp15_pause_h")
        #expect(o.live?.strategy?.version == "0.1.0")
        let old = try Decoding.overview(Data(#"{"bots":[{"n":1,"strategy":"old_h"}]}"#.utf8))
        #expect(old.bot(1)?.strategy?.name == "old_h")
    }

    @Test func aFieldOfTheWrongTypeIsReadAsMissingNotAsAFailure() throws {
        let json = #"""
        {"usd_inr": "85", "bots": [
          {"n": 1, "name": "Live", "balance": "588.26", "label": {"odd": true}, "online": "yes",
           "limits": {"positions": 2.0, "loss_streak": "7", "max_positions": []},
           "closed": [{"symbol": "BTCUSD", "pnl": 5}, "junk", null, {"symbol": "ETHUSD", "pnl": "x"}],
           "curve": [[1, 2], "bad", [3, 4]], "stats": "none"},
          {"name": "no number"},
          {"n": 2, "name": "Main"}
        ], "alerts": {"not": "a list"}}
        """#
        let o = try Decoding.overview(Data(json.utf8))
        #expect(o.rate == 85)
        #expect(o.allBots.map(\.n) == [1, 2])
        let live = try #require(o.bot(1))
        #expect(live.balance == 588.26 && live.label == nil && live.online == nil && live.stats == nil)
        #expect(live.limits?.positions == 2 && live.limits?.lossStreak == 7 && live.limits?.maxPositions == nil)
        #expect(live.trades.map(\.coin) == ["BTCUSD", "ETHUSD"] && live.trades.last?.pnl == nil)
        #expect(live.points == [CurvePoint(time: 0.001, value: 2), CurvePoint(time: 0.003, value: 4)])
        #expect(o.alerts == nil)
    }

    @Test func anOfflineBotDecodesWithAlmostNothing() throws {
        let json = #"{"bots":[{"n":2,"name":"Main","kind":"paper","online":false,"error":"x","state":{"state":"offline","text":"Not reachable"}}],"alerts":null}"#
        let o = try Decoding.overview(Data(json.utf8))
        let b = try #require(o.bot(2))
        #expect(!b.isOnline && b.health == .down && b.positions.isEmpty && b.balance == nil)
        #expect(Insights.problemCount(o) == 1)
    }

    @Test func candles() throws {
        let c = try Decoding.candles(fixture("candles"))
        #expect(c.bars.count == 60)
        #expect(c.bars.allSatisfy { $0.high >= max($0.open, $0.close) && $0.low <= min($0.open, $0.close) })
    }
}

@Suite struct MoneyText {
    @Test func rupeesUseIndianGroupingAndDollarsWestern() {
        #expect(Money.inr(1452.71, rate: 85) == "₹1,23,480")
        #expect(Money.inr(10250, rate: 85) == "₹8,71,250")
        #expect(Money.inr(-4.34, rate: 85, sign: true) == "−₹369")
        #expect(Money.inr(0.5, rate: 85, sign: true) == "+₹42.50")
        #expect(Money.usd(1452.71) == "$1,452.71")
        #expect(Money.usd(-4.34, sign: true) == "−$4.34")
        #expect(Money.usd(0.3215, price: true) == "$0.3215")
        #expect(Money.usd(0.3215) == "$0.32")
        #expect(Money.inr(nil, rate: 85) == "—")
        #expect(Money.indianGrouping("1234567") == "12,34,567")
    }

    @Test func zeroHasNoSign() {
        #expect(Money.usd(0.001, sign: true) == "$0.00")
        #expect(Money.pct(0) == "0.00%")
        #expect(Money.r(-0.3039) == "−0.30R")
        #expect(Money.r(1.5) == "+1.50R")
    }

    @Test func shortScale() {
        #expect(Money.inrShort(1452.71, rate: 85) == "₹1.23L")
    }
}

@Suite struct Logic {
    @Test func rangesCutTheCurveFromItsLastPoint() {
        let pts = (0...40).map { CurvePoint(time: Double($0) * 86400, value: Double($0)) }
        let week = ChartRange.week.cut(pts)
        // starts exactly 7 days before the end; a reading at that moment is used as it is
        #expect(week.first?.time == 33 * 86400 && week.first?.value == 33)
        #expect(week.count == 8)
        #expect(ChartRange.all.cut(pts).count == 41)
    }

    @Test func biggestDip() {
        let values = [100.0, 120, 90, 110, 130, 125]
        let pts = values.enumerated().map { CurvePoint(time: Double($0.offset), value: $0.element) }
        let dip = Insights.biggestDip(pts)
        #expect(dip.amount == -30)
        #expect(abs(dip.pct + 25) < 1e-9)
    }

    @Test func positionsGroupByCoinWithTheLiveBotFirst() throws {
        let o = try Decoding.overview(fixture("overview"))
        let groups = Insights.groups(o)
        let sol = try #require(groups.first { $0.coin == "SOLUSD" })
        #expect(sol.holders.map(\.bot) == [1, 2, 4])
        #expect(groups.contains { $0.coin == "BTCUSDT" })
        let trades = Insights.trades(o, bot: 1)
        #expect(trades.count == 9)
        #expect((trades.first?.trade.closedAt ?? "") >= (trades.last?.trade.closedAt ?? ""))
        #expect(trades.allSatisfy { $0.bot == 1 })
    }

    @Test func pnlAtAPriceFollowsTheSide() {
        var p = Position(id: "x")
        p.side = "Long"; p.entry = 100; p.units = 2
        #expect(p.pnl(at: 110) == 20)
        p.side = "Short"
        #expect(p.pnl(at: 110) == -20)
    }

    @Test func isoTimesWithMicrosecondsParse() {
        #expect(Clock.parse("2026-12-20T18:09:58.674095+00:00") != nil)
        #expect(Clock.parse("2027-01-12T16:00:00Z") != nil)
        #expect(Clock.when("2026-12-20T17:38:00+00:00") == "20 Dec, 23:08")
    }
}

/// A closed trade for the tests below: a long from 100 with its stop at 96 and target at 106.
private func trade(_ coin: String = "SOLUSD", pnl: Double, r: Double? = nil, closed: String,
                   held: Double? = nil, kind: String = "stop") -> Trade {
    var t = Trade()
    t.symbol = coin; t.side = "Long"; t.pnl = pnl; t.r = r; t.closedAt = closed
    t.heldSeconds = held; t.exitKind = kind; t.fees = 0.5
    return t
}

@Suite struct History {
    private let refs: [TradeRef] = [
        TradeRef(bot: 1, trade: trade(pnl: 30, r: 1.5, closed: "2026-12-01T10:00:00+00:00", held: 3600)),
        TradeRef(bot: 1, trade: trade("BTCUSDT", pnl: 45, r: 1.5, closed: "2026-12-03T10:00:00+00:00", held: 7200)),
        TradeRef(bot: 2, trade: trade(pnl: -20, r: -1, closed: "2026-12-05T10:00:00+00:00")),
        TradeRef(bot: 2, trade: trade("BTCUSD", pnl: -22, r: -1, closed: "2026-12-06T10:00:00+00:00")),
        TradeRef(bot: 1, trade: trade(pnl: 0, r: 0, closed: "2026-12-31T20:00:00+00:00")), // 1 Jan in India
    ]

    @Test func statsCountRunsBestAndWorst() {
        let s = Insights.stats(refs.shuffled())
        #expect(s.count == 5 && s.wins == 2 && s.losses == 3)
        #expect(s.net == 33 && s.won == 75 && s.lost == -42 && s.fees == 2.5)
        #expect(s.winRate == 40 && s.averageWin == 37.5 && s.averageLoss == -14)
        #expect(abs((s.averageR ?? 0) - 0.2) < 1e-9)
        #expect(abs((s.profitFactor ?? 0) - 75.0 / 42.0) < 1e-9)
        #expect(s.longestWins == 2 && s.longestLosses == 3 && s.streak == -3)
        #expect(s.best?.trade.money == 45 && s.worst?.trade.money == -22)
        #expect(s.averageHold == 5400)
        let none = Insights.stats([])
        #expect(none.count == 0 && none.winRate == nil && none.profitFactor == nil && none.streak == 0)
    }

    @Test func coinsMergeTheTwoExchangesNames() {
        let coins = Insights.byCoin(refs)
        #expect(coins.map(\.coin) == ["BTCUSD", "SOLUSD"])
        #expect(coins[0].net == 23 && coins[0].count == 2 && coins[0].wins == 1)
        #expect(coins[1].net == 10 && coins[1].count == 3)
    }

    @Test func monthsFollowIndiaTime() {
        let months = Insights.months(refs.reversed())
        #expect(months.map(\.title) == ["January 2027", "December 2026"])
        #expect(months[1].net == 33 && months[1].trades.count == 4)
    }

    @Test func filtersNarrowByBotCoinAndResult() throws {
        let json = #"""
        {"bots": [
          {"n": 1, "closed": [{"id": "a", "symbol": "BTCUSD", "pnl": 5, "closed_at": "2026-12-02T00:00:00+00:00"},
                              {"id": "b", "symbol": "SOLUSD", "pnl": -5, "closed_at": "2026-12-01T00:00:00+00:00"}],
           "open": [{"id": "p1", "symbol": "ETHUSD", "side": "Long", "opened_at": "2026-12-03T00:00:00+00:00"}]},
          {"n": 5, "closed": [{"id": "c", "symbol": "BTCUSDT", "pnl": -1, "closed_at": "2026-12-04T00:00:00+00:00"}]}
        ]}
        """#
        let o = try Decoding.overview(Data(json.utf8))
        #expect(Insights.trades(o).map(\.trade.id) == ["c", "a", "b"])
        #expect(Insights.trades(o, bot: 1).map(\.trade.id) == ["a", "b"])
        #expect(Insights.trades(o, coin: "BTCUSD").map(\.trade.id) == ["c", "a"])
        #expect(Insights.trades(o, result: .won).map(\.trade.id) == ["a"])
        #expect(Insights.trades(o, bot: 1, result: .lost).map(\.trade.id) == ["b"])
        let lately = Insights.activity(o, limit: 3)
        #expect(lately.map(\.kind) == [.closed, .opened, .closed])
        #expect(lately.map(\.coin) == ["BTCUSD", "ETHUSD", "BTCUSD"])
        #expect(lately[1].position?.id == "p1" && lately[0].trade?.bot == 5)
    }

    @Test func spansReadShortAndInWords() {
        #expect(Clock.span(40) == "1m" && Clock.span(2700) == "45m")
        #expect(Clock.span(33600) == "9h 20m" && Clock.span(7200) == "2h")
        #expect(Clock.span(187200) == "2d 4h" && Clock.span(12 * 86400 + 3600) == "12d")
        #expect(Clock.span(nil) == "—")
        #expect(Clock.spanWords(60) == "1 minute" && Clock.spanWords(32400) == "9 hours")
        #expect(Clock.spanWords(90000) == "1 day 1 hour" && Clock.spanWords(172800) == "2 days")
    }
}

@Suite struct Story {
    private let hour = 3600.0
    private let t0 = 1_800_000_000.0 // a whole hour

    private func bar(_ i: Int, _ low: Double, _ high: Double) -> Candle {
        Candle(time: t0 + Double(i) * hour, open: low, high: high, low: low, close: high)
    }

    /// Long 10 units from 100: stop 96 (risking 40), target 106.
    private func path(exit: Double, _ bars: [Candle]) -> TradeStory {
        Insights.story(isLong: true, entry: 100, units: 10, risk: 40, opened: t0 + 1800, closed: t0 + 3.5 * hour,
                       exit: exit, target: 106, stop: 96, candles: bars, step: hour)
    }

    @Test func bestAndWorstAreReadFromTheCandlesWhileItWasOpen() {
        let s = path(exit: 96, [bar(-1, 90, 120), bar(0, 99, 101), bar(1, 100, 104), bar(2, 97, 103), bar(3, 96, 98), bar(4, 80, 130)])
        #expect(s.best?.price == 104 && s.best?.money == 40 && s.best?.r == 1)
        #expect(s.best?.time == t0 + 1.5 * hour)
        #expect(s.worst?.price == 96 && s.worst?.r == -1)
        #expect(s.kept == 0)
    }

    @Test func aStraddlingCandleCannotShowMoreThanTheTradeCouldHaveSeen() {
        // the entry candle ran to 110 before the entry: a long that did not close at its
        // target cannot have seen more than the target, nor less than its stop
        let s = path(exit: 103, [bar(0, 90, 110), bar(1, 100, 102), bar(2, 100, 103), bar(3, 101, 103)])
        #expect(s.best?.price == 106 && s.worst?.price == 96)
        #expect(s.kept == 0.5)
        // one that did close at its target kept all of it, whatever the candle did afterwards
        let won = path(exit: 106, [bar(0, 99, 101), bar(3, 100, 109)])
        #expect(won.best?.price == 106 && won.kept == 1)
    }

    @Test func aShortGainsAsThePriceFalls() {
        let s = Insights.story(isLong: false, entry: 100, units: 2, risk: 8, opened: t0, closed: t0 + 2 * hour,
                               exit: 97, target: 94, stop: 104, candles: [bar(0, 98, 101), bar(1, 96, 99)], step: hour)
        #expect(s.best?.price == 96 && s.best?.money == 8 && s.best?.r == 1)
        #expect(s.worst?.price == 101 && s.worst?.r == -0.25)
        #expect(s.kept == 0.75)
    }

    @Test func noCandlesNoStory() {
        #expect(path(exit: 96, []).best == nil)
        var t = trade(pnl: -40, closed: "2027-01-15T10:00:00+00:00")
        t.entry = 100
        #expect(Insights.story(t, candles: [bar(0, 1, 2)], step: hour) == nil) // no opening time
    }

    @Test func theVerdictSaysHowItEndedAndWhatHappenedOnTheWay() {
        var lost = trade(pnl: -40, closed: "x", held: 9 * hour, kind: "stop")
        #expect(Insights.verdict(lost, story: nil) == "Stopped out after 9 hours.")
        let up = TradeStory(best: Excursion(price: 104, time: 0, money: 40, r: 0.82), worst: nil, kept: 0)
        #expect(Insights.verdict(lost, story: up) == "Stopped out after 9 hours. It was up +0.82R at its best before turning back.")
        let flat = TradeStory(best: Excursion(price: 100.4, time: 0, money: 4, r: 0.1), worst: nil, kept: 0)
        #expect(Insights.verdict(lost, story: flat).hasSuffix("It never got going: +0.10R was the best it reached."))
        lost.heldSeconds = nil
        #expect(Insights.verdict(lost, story: nil) == "Stopped out.")

        let won = trade(pnl: 60, closed: "x", held: 2 * 86400 + 4 * hour, kind: "target")
        let dipped = TradeStory(best: nil, worst: Excursion(price: 98, time: 0, money: -20, r: -0.5), kept: 1)
        #expect(Insights.verdict(won, story: dipped) == "Reached its target after 2 days 4 hours. It was down −0.50R at its worst before coming good.")
        let trailed = trade(pnl: 44, closed: "x", held: 3 * 86400, kind: "trail")
        let gaveBack = TradeStory(best: Excursion(price: 107, time: 0, money: 70, r: 1.9), worst: nil, kept: 0.62)
        #expect(Insights.verdict(trailed, story: gaveBack) == "The trailing stop closed it in profit after 3 days. It kept 62% of its best open profit (+1.90R).")
    }

    @Test func theChartWindowFitsTheTrade() {
        let now = Date(timeIntervalSince1970: t0 + 400 * 86400)
        func window(_ heldHours: Double) -> CandleWindow {
            Insights.window(opened: Date(timeIntervalSince1970: t0), closed: Date(timeIntervalSince1970: t0 + heldHours * hour), now: now)
        }
        let short = window(6)
        #expect(short.resolution == "15m" && short.start == Int(t0 - 2.25 * hour) && short.end == Int(t0 + 8.25 * hour))
        #expect(window(72).resolution == "1h" && window(300).resolution == "4h" && window(2000).resolution == "1d")
        for held in [0.5, 6, 30, 72, 300, 2000, 9000] {
            let w = window(held)
            #expect(Double(w.end - w.start) / w.step <= 500, "\(held)h asks for too many candles")
            #expect(Double(w.start) <= t0 && Double(w.end) >= t0 + held * hour || held == 9000)
        }
        // a trade that closed a minute ago does not ask for candles from the future
        let fresh = Insights.window(opened: Date(timeIntervalSince1970: t0), closed: Date(timeIntervalSince1970: t0 + 6 * hour),
                                    now: Date(timeIntervalSince1970: t0 + 6 * hour + 60))
        #expect(fresh.end <= Int(t0 + 6 * hour + 900))
        // unknown opening time: the days up to the close, 4-hour candles
        let blind = Insights.window(opened: nil, closed: Date(timeIntervalSince1970: t0), now: now)
        #expect(blind.resolution == "4h" && blind.start == Int(t0 - 50 * 4 * hour))
    }

    @Test func theNewTradeFieldsDecode() throws {
        let json = #"""
        {"bots":[{"n":3,"state":{"state":"halted","text":"Paused after 7 losses in a row","reason":"It takes new trades again on 22 Dec, 18:56 IST.","until":"2026-12-22T13:26:00+00:00"},
          "closed":[{"id":"abc","symbol":"DOGEUSD","side":"Short","entry":0.05,"exit":0.052,"why":"stop loss hit","exit_kind":"stop",
                     "pnl":-51,"r":-1.02,"opened_at":"2027-01-10T04:00:00+00:00","closed_at":"2027-01-11T10:30:00+00:00","held_seconds":109800,
                     "units":25000,"initial_stop":0.052,"final_stop":null,"target":0.047,"risk":50,"gross":-50,"funding":-0.4,"slippage":-2.5}]}],
         "alerts":[{"name":"Watchdog","severity":"none","heartbeat":true},{"name":"BotRestarted","bot":"Third","bot_n":3,"severity":"warning"}]}
        """#
        let o = try Decoding.overview(Data(json.utf8))
        let t = try #require(o.bot(3)?.trades.first)
        #expect(t.id == "abc" && t.exitKind == "stop" && t.heldSeconds == 109800 && !t.isLong && !t.won)
        #expect(t.lastStop == 0.052 && !t.stopMoved && t.target == 0.047)
        #expect(abs((t.pnl(at: 0.047) ?? 0) - 75) < 1e-9 && abs((t.r(at: 0.047) ?? 0) - 1.5) < 1e-9)
        #expect(o.bot(3)?.state?.until == "2026-12-22T13:26:00+00:00")
        #expect(o.bot(3)?.state?.sentence == "It takes new trades again on 22 Dec, 18:56 IST.")
        #expect(o.bot(3)?.stateShort == "Paused" && o.bot(3)?.shortTitle == "Bot 3")
        // a server from before the reasons were sentences sends the check's name
        let old = try Decoding.overview(Data(#"{"bots":[{"n":1,"name":"Live (Old H)","state":{"state":"halted","reason":"portfolio_drawdown"}}]}"#.utf8))
        #expect(old.bot(1)?.state?.sentence == "Safety check: portfolio drawdown." && old.bot(1)?.shortTitle == "Live")
        #expect(o.problems.count == 1 && o.heartbeat?.name == "Watchdog")
        #expect(o.problems.first?.botN == 3)
        // a planned pause is not a problem; a restart alert about that bot still is
        #expect(o.bot(3)?.isPlannedPause == true)
        #expect(Insights.attention(o) == Insights.Attention(problems: 1, paused: 1))
    }
}

@Suite struct More {
    private func overview() throws -> Overview {
        // times are seconds 0, 1 day, 2 days ... as milliseconds
        let json = #"""
        {"bots": [
          {"n": 1, "name": "Live (Old H)", "kind": "live", "curve": [[0, 1000], [86400000, 1100], [172800000, 990], [259200000, 1210]],
           "closed": [{"id": "a", "symbol": "SOLUSD", "side": "Long", "pnl": 110, "r": 1.5, "closed_at": "1970-01-03T10:00:00+00:00"}]},
          {"n": 2, "name": "Main", "kind": "paper", "curve": [[172800000, 500], [259200000, 450]], "closed": []},
          {"n": 3, "name": "Empty", "kind": "paper", "curve": [[259200000, 700]]}
        ]}
        """#
        return try Decoding.overview(Data(json.utf8))
    }

    @Test func comparePutsEveryBotOnOnePercentScale() throws {
        let all = Insights.compare(try overview(), range: .all)
        #expect(all.map(\.bot) == [1, 2]) // a bot with one reading has no line to draw
        let live = all[0]
        #expect(live.name == "Live" && live.isLive && live.since == 0)
        #expect(live.points.map { ($0.value * 1000).rounded() / 1000 } == [0, 10, -1, 21])
        #expect(abs(live.change - 21) < 1e-9 && abs(live.dip + 10) < 1e-9)
        #expect(live.stats.count == 1 && live.stats.wins == 1)
        // a newer bot starts at zero on the day it began
        #expect(all[1].since == 172800 && all[1].points.first?.value == 0)
        #expect(abs(all[1].change + 10) < 1e-9)
        // one day back from the last reading: the line starts from the value it had then
        let day = Insights.compare(try overview(), range: .day)
        #expect(day[0].points.count == 2 && day[0].since == 172800)
        #expect(abs(day[0].change - (1210.0 / 990 - 1) * 100) < 1e-9)
        #expect(day[0].stats.count == 1) // its trade closed inside that day
        // two days back falls between readings: the line starts from the value held then
        let week = ChartRange.week.cut([CurvePoint(time: 0, value: 5), CurvePoint(time: 8 * 86400, value: 9)])
        #expect(week == [CurvePoint(time: 86400, value: 5), CurvePoint(time: 8 * 86400, value: 9)])
    }

    private let refs: [TradeRef] = [
        TradeRef(bot: 1, trade: trade(pnl: 30, r: 1.5, closed: "2026-12-01T10:00:00+00:00")),
        TradeRef(bot: 1, trade: trade(pnl: -12, r: -1, closed: "2026-12-01T12:00:00+00:00")),
        TradeRef(bot: 2, trade: trade(pnl: -20, r: -1, closed: "2026-12-20T19:00:00+00:00")), // 21 Dec, 00:30 in India
        TradeRef(bot: 2, trade: trade(pnl: 5, r: 0.2, closed: "2026-11-30T20:00:00+00:00")), // 1 Dec, 01:30 in India
        TradeRef(bot: 1, trade: trade(pnl: 7, r: 0.3, closed: "2026-10-15T06:00:00+00:00")),
    ]

    @Test func aMonthIsLaidOutMondayFirstInIndiaTime() throws {
        let grid = try #require(Insights.month(refs, key: "2026-12"))
        #expect(grid.title == "December 2026" && grid.weeks.count == 5)
        // 1 December 2026 is a Tuesday
        #expect(grid.weeks[0][0] == nil && grid.weeks[0][1]?.day == 1 && grid.weeks[4][3]?.day == 31 && grid.weeks[4][4] == nil)
        let first = try #require(grid.weeks[0][1])
        #expect(first.key == "2026-12-01" && first.net == 23 && first.count == 3 && first.wins == 2)
        #expect(grid.weeks[3][0]?.day == 21 && grid.weeks[3][0]?.net == -20)
        #expect(grid.net == 3 && grid.count == 4 && grid.wins == 2 && grid.largest == 23)
        #expect(grid.weekNet(0) == 23 && grid.weekNet(3) == -20 && grid.weekCount(1) == 0)
        #expect(Insights.trades(refs, onDay: "2026-12-01").count == 3)
        #expect(Insights.month(refs, key: "nonsense") == nil)
        let feb = try #require(Insights.month([], key: "2027-02"))
        #expect(feb.weeks.count == 4 && feb.weeks[0][0]?.day == 1 && feb.weeks[3][6]?.day == 28 && feb.largest == 0)
    }

    @Test func theCalendarOffersEveryMonthSinceTheFirstTrade() throws {
        let now = try #require(Clock.parse("2026-12-21T06:00:00+00:00"))
        #expect(Insights.calendarMonths(refs, now: now) == ["2026-12", "2026-11", "2026-10"])
        #expect(Insights.calendarMonths([], now: now) == ["2026-12"])
    }

    @Test func theSpreadsheetHasOneRowATradeAndQuotesAwkwardText() {
        var t = trade("DOGEUSDT", pnl: -51, r: -1.02, closed: "2027-01-11T10:30:00+00:00", held: 109800)
        t.side = "Short"; t.openedAt = "2027-01-10T04:00:00+00:00"; t.entry = 0.05; t.exit = 0.052
        t.units = 25000; t.initialStop = 0.052; t.target = 0.047; t.why = "stop loss hit"
        t.gross = -50; t.fees = 0.6; t.funding = -0.4
        var odd = trade(pnl: 10, closed: "2027-01-12T00:00:00+00:00")
        odd.why = "closed by hand, \"early\""
        let text = Insights.csv([TradeRef(bot: 3, trade: t), TradeRef(bot: 9, trade: odd)], names: [3: "Third"], rate: 85)
        let lines = text.components(separatedBy: "\r\n")
        #expect(lines.count == 4 && lines[3].isEmpty)
        #expect(lines[0].hasPrefix("Bot,Coin,Side,Opened (IST),Closed (IST),Hours held,") && lines[0].hasSuffix("Result (USD),Result (INR),Result (R)"))
        #expect(lines[1] == "Third,DOGEUSD,Short,2027-01-10 09:30,2027-01-11 16:00,30.5,0.050000,0.052000,25000.0000,0.052000,0.047000,stop loss hit,-50.00,0.60,-0.40,-51.00,-4335.00,-1.02")
        #expect(lines[2].hasPrefix("Bot 9,SOLUSD,Long,,2027-01-12 05:30,,"))
        #expect(lines[2].contains(",\"closed by hand, \"\"early\"\"\","))
        #expect(lines[0].split(separator: ",").count == 18)
    }

    @Test func decisionsGroupByTheCloseTheyWereMadeAt() throws {
        let json = #"""
        {"bots":[{"n":2,
          "open":[{"id":"ord-1","symbol":"SOLUSD","signal":"s1"}],
          "decisions":[
            {"id":"s3","symbol":"LTCUSD","side":"Short","at":"2026-12-20T12:00:00+00:00","outcome":"refused","why":"it had already taken its limit of new trades at that close","rank":2,"of":2},
            {"id":"s2","symbol":"ETHUSD","side":"Long","at":"2026-12-20T12:00:00+00:00","outcome":"taken","state":"closed","rank":1,"of":2,"risk_pct":1.0},
            {"id":"s1","symbol":"SOLUSD","side":"Long","at":"2026-12-19T16:00:00.000000+00:00","outcome":"taken","state":"open"},
            {"id":"s0","symbol":"BNBUSD","side":"Long","at":null,"outcome":"missed","why":"the order was not filled"}],
          "watch":{"as_of":"2026-12-20T12:00:00+00:00","volume_mult":null,"lookback":55,"coins":[
            {"symbol":"ETHUSDT","close":200,"long_at":202,"short_at":150,"long_gap_pct":1.0,"short_gap_pct":25.0,"gap_pct":1.0,"side":"Long","ready":true,"held":false},
            {"symbol":"SOLUSDT","close":50,"long_at":50.1,"short_at":null,"gap_pct":0.2,"side":"Long","ready":true,"held":true}]}}]}
        """#
        let bot = try #require(try Decoding.overview(Data(json.utf8)).bot(2))
        let now = try #require(Clock.parse("2026-12-20T21:10:00+00:00"))
        let bars = Insights.decisionBars(bot.decisions ?? [], now: now)
        #expect(bars.count == 3)
        // newest close first, its decisions in the order the bot ranked them
        #expect(bars[0].decisions.map(\.id) == ["s2", "s3"] && bars[0].decisions[0].wasTaken)
        #expect(bars[0].quietAfter == 2) // the 16:00 and 20:00 closes: nothing broke out
        #expect(bars[1].decisions.map(\.id) == ["s1"] && bars[1].quietAfter == 4)
        #expect(bars[2].at == nil && bars[2].decisions[0].outcome == "missed")
        #expect(bot.positions.first?.signal == "s1")
        let coins = try #require(bot.watch?.all)
        #expect(coins.map(\.id) == ["ETHUSDT", "SOLUSDT"] && coins[0].trigger == 202 && coins[0].isReady && !coins[0].isHeld)
        #expect(coins[1].isHeld && coins[1].shortAt == nil && bot.watch?.volumeMult == nil && bot.watch?.lookback == 55)
        // a bot that reports neither yet
        let old = try #require(try Decoding.overview(Data(#"{"bots":[{"n":1}]}"#.utf8)).bot(1))
        #expect(old.decisions == nil && old.watch == nil)
    }
}

@Suite struct NeedsALook {
    private func overview(_ bots: String, alerts: String = "[]") throws -> Overview {
        try Decoding.overview(Data(#"{"bots":[\#(bots)],"alerts":\#(alerts)}"#.utf8))
    }

    private let paused = #"{"n":3,"online":true,"state":{"state":"halted","text":"Paused after 7 losses in a row","until":"2026-12-22T13:26:00+00:00"}}"#
    private let running = #"{"n":2,"online":true,"state":{"state":"running","text":"Running"}}"#

    @Test func aPlannedPauseAndItsOwnAlertAreNotProblems() throws {
        let o = try overview("\(running),\(paused)", alerts: #"[{"name":"TaskOrBreakerOpen","bot":"Third","bot_n":3,"severity":"warning"},{"name":"Watchdog","severity":"none","heartbeat":true}]"#)
        #expect(Insights.attention(o) == Insights.Attention(problems: 0, paused: 1))
        #expect(Insights.problemCount(o) == 0)
        #expect(Insights.isPauseAlert(try #require(o.problems.first), o))
    }

    @Test func realFaultsStillCount() throws {
        let halted = #"{"n":4,"online":true,"state":{"state":"halted","text":"Paused by a safety check","reason":"It lost its live connection to the exchange."}}"#
        let offline = #"{"n":5,"online":false,"state":{"state":"offline","text":"Not reachable"}}"#
        let alerts = #"[{"name":"TaskOrBreakerOpen","bot_n":4},{"name":"TaskOrBreakerOpen","bot_n":3},{"name":"DiskFull"}]"#
        let o = try overview("\(running),\(paused),\(halted),\(offline)", alerts: alerts)
        // two broken bots, the breaker alert of the one that is not on a planned pause, the disk
        #expect(Insights.attention(o) == Insights.Attention(problems: 4, paused: 1))
        #expect(try overview(running).bot(2)?.isPlannedPause == false)
        #expect(Insights.attention(try overview(running)) == Insights.Attention(problems: 0, paused: 0))
    }
}

@Suite struct Notifications {
    @Test func theInboxAndSettingsDecodeAsTheServerSendsThem() throws {
        let json = #"""
        {"events": [
           {"id": "trade_closed:1:abc", "kind": "trade_closed", "bot": 1, "bot_kind": "live", "title": "Live closed XRP long: +₹1,714",
            "body": "Target reached after 8 hours. +1.50R (+$20.17).", "at": "2027-01-12T06:30:00+00:00", "safety": false,
            "route": {"kind": "trade", "bot": 1, "id": "abc"}},
           {"id": "bot_stopped:2:x", "kind": "bot_stopped", "bot": 2, "title": "Main was stopped", "body": "…", "at": "2027-01-12T06:00:00+00:00",
            "safety": true, "route": {"kind": "bot", "bot": 2}},
           {"kind": "no id, so it is dropped"}],
         "configured": false, "devices": 1, "last_error": null,
         "prefs": {"live_opened": true, "live_closed": false, "paper_trades": true, "summary_time": "07:05", "quiet": false, "something_new": 1}}
        """#
        let reply = try Decoding.notify(Data(json.utf8))
        let events = try #require(reply.events)
        #expect(events.map(\.id) == ["trade_closed:1:abc", "bot_stopped:2:x"])
        #expect(events[0].route == NotifyRoute(kind: "trade", bot: 1, id: "abc") && !events[0].isSafety)
        #expect(events[1].isSafety && events[1].route?.id == nil)
        #expect(reply.configured == false && reply.devices == 1 && reply.lastError == nil)
        let prefs = try #require(reply.prefs)
        // what the server sent, and the defaults for what it left out
        #expect(!prefs.liveClosed && prefs.paperTrades && prefs.summaryTime == "07:05" && !prefs.quiet)
        #expect(prefs.liveOpened && prefs.liveMissed && !prefs.livePassed && prefs.dailySummary && prefs.quietFrom == "23:00")
    }

    @Test func settingsGoBackToTheServerUnderItsNames() throws {
        var prefs = NotifyPrefs()
        prefs.livePassed = true
        prefs.quietTo = "06:30"
        let sent = try #require(try JSONSerialization.jsonObject(with: JSONEncoder().encode(prefs)) as? [String: Any])
        #expect(Set(sent.keys) == ["live_opened", "live_closed", "live_missed", "live_passed", "paper_trades",
                                   "daily_summary", "summary_time", "quiet", "quiet_from", "quiet_to"])
        #expect(sent["live_passed"] as? Bool == true && sent["quiet_to"] as? String == "06:30")
        #expect(try JSONDecoder().decode(NotifyPrefs.self, from: JSONEncoder().encode(prefs)) == prefs)
        #expect(try JSONDecoder().decode(NotifyPrefs.self, from: Data("{}".utf8)) == NotifyPrefs())
    }

    @Test func aTappedNotificationSaysWhereToGo() {
        let route = NotifyRoute(payload: ["kind": "position", "bot": 1, "id": "ord-1"])
        #expect(route == NotifyRoute(kind: "position", bot: 1, id: "ord-1"))
        #expect(NotifyRoute(payload: ["kind": "bot", "bot": NSNumber(value: 3)])?.bot == 3)
        #expect(NotifyRoute(payload: ["bot": 1]) == nil && NotifyRoute(payload: nil) == nil && NotifyRoute(payload: "x") == nil)
    }

    @Test func timesOfDay() {
        #expect(Clock.clockParts("21:00")?.hour == 21 && Clock.clockParts("07:05")?.minute == 5)
        #expect(Clock.clockParts("24:00") == nil && Clock.clockParts("7") == nil && Clock.clockParts("ab:cd") == nil)
        #expect(Clock.clockText(hour: 7, minute: 5) == "07:05")
    }
}

