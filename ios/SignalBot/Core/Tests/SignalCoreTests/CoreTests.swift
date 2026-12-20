import Foundation
import Testing
@testable import SignalCore

private func fixture(_ name: String) throws -> Data {
    let url = try #require(Bundle.module.url(forResource: name, withExtension: "json", subdirectory: "Fixtures"))
    return try Data(contentsOf: url)
}

@Suite struct Decode {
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
        // starts exactly 7 days before the end, at the value it had just before then
        #expect(week.first?.time == 33 * 86400 && week.first?.value == 32)
        #expect(week.count == 9)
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
        #expect((trades.first?.closedAt ?? "") >= (trades.last?.closedAt ?? ""))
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
