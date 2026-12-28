import SignalCore
import SwiftUI

/// Balance over time, with rupee and dollar marks on the right and dates underneath.
struct BalanceChart: View {
    @EnvironmentObject private var store: Store
    let points: [CurvePoint]

    var body: some View {
        if points.count < 2 {
            Text("No balance history yet")
                .font(Typo.note)
                .foregroundStyle(Theme.muted)
                .frame(maxWidth: .infinity, minHeight: 150)
        } else {
            Canvas { ctx, size in draw(&ctx, size) }
                .frame(height: 190)
                .accessibilityLabel("Balance from \(Money.inr(points.first?.value, rate: store.rate)) to \(Money.inr(points.last?.value, rate: store.rate))")
        }
    }

    private func draw(_ ctx: inout GraphicsContext, _ size: CGSize) {
        let axisW: CGFloat = 60
        let footer: CGFloat = 22
        let w = size.width - axisW
        let h = size.height - footer
        let values = points.map(\.value)
        var lo = values.min() ?? 0
        var hi = values.max() ?? 1
        if hi - lo < 1e-9 { lo -= 1; hi += 1 }
        let pad = (hi - lo) * 0.08
        lo -= pad
        hi += pad
        let t0 = points[0].time
        let t1 = points[points.count - 1].time
        func x(_ t: Double) -> CGFloat { CGFloat((t - t0) / max(t1 - t0, 1)) * w }
        func y(_ v: Double) -> CGFloat { 4 + CGFloat((hi - v) / (hi - lo)) * (h - 8) }
        let color = trend(values)

        for v in [hi - pad, (hi + lo) / 2, lo + pad] {
            var grid = Path()
            grid.move(to: CGPoint(x: 0, y: y(v)))
            grid.addLine(to: CGPoint(x: w, y: y(v)))
            ctx.stroke(grid, with: .color(Theme.line), style: StrokeStyle(lineWidth: 1, dash: [2, 4]))
            ctx.draw(Text(Money.inrShort(v, rate: store.rate)).font(.system(size: 11)).foregroundColor(Theme.text),
                     at: CGPoint(x: w + 6, y: y(v) - 7), anchor: .leading)
            ctx.draw(Text(Money.usdShort(v)).font(.system(size: 11)).foregroundColor(Theme.muted),
                     at: CGPoint(x: w + 6, y: y(v) + 7), anchor: .leading)
        }

        var line = Path()
        for (i, p) in points.enumerated() {
            let pt = CGPoint(x: x(p.time), y: y(p.value))
            if i == 0 { line.move(to: pt) } else { line.addLine(to: pt) }
        }
        var area = line
        area.addLine(to: CGPoint(x: x(t1), y: h))
        area.addLine(to: CGPoint(x: 0, y: h))
        area.closeSubpath()
        ctx.fill(area, with: .color(color.opacity(0.12)))
        ctx.stroke(line, with: .color(color), style: StrokeStyle(lineWidth: 2, lineCap: .round, lineJoin: .round))
        let end = CGPoint(x: x(t1), y: y(values[values.count - 1]))
        ctx.fill(Path(ellipseIn: CGRect(x: end.x - 3.5, y: end.y - 3.5, width: 7, height: 7)), with: .color(color))

        let short = t1 - t0 < 2 * 86400
        for f in [0.0, 1.0 / 3, 2.0 / 3, 1.0] {
            let date = Date(timeIntervalSince1970: t0 + (t1 - t0) * f)
            let label = short ? Clock.time(date) : Clock.when(date, time: false)
            let anchor: UnitPoint = f == 0 ? .leading : (f == 1 ? .trailing : .center)
            ctx.draw(Text(label).font(.system(size: 11)).foregroundColor(Theme.muted),
                     at: CGPoint(x: CGFloat(f) * w, y: h + 13), anchor: anchor)
        }
    }
}

/// A line's colour: green if it ends higher than it began, red if lower, grey if level.
private func trend(_ values: [Double]) -> Color {
    guard let first = values.first, let last = values.last else { return Theme.muted }
    if abs(last - first) < max(abs(first), 1) * 1e-6 { return Theme.muted }
    return last > first ? Theme.up : Theme.down
}

/// A tiny trend line for a list row.
struct Sparkline: View {
    let points: [CurvePoint]

    var body: some View {
        Canvas { ctx, size in
            guard points.count >= 2 else { return }
            let values = points.map(\.value)
            var lo = values.min() ?? 0
            var hi = values.max() ?? 1
            if hi - lo < 1e-9 { lo -= 1; hi += 1 }
            let t0 = points[0].time
            let t1 = points[points.count - 1].time
            var path = Path()
            for (i, p) in points.enumerated() {
                let pt = CGPoint(x: CGFloat((p.time - t0) / max(t1 - t0, 1)) * size.width,
                                 y: 2 + CGFloat((hi - p.value) / (hi - lo)) * (size.height - 4))
                if i == 0 { path.move(to: pt) } else { path.addLine(to: pt) }
            }
            ctx.stroke(path, with: .color(trend(values)), style: StrokeStyle(lineWidth: 1.6, lineCap: .round, lineJoin: .round))
        }
        .accessibilityHidden(true)
    }
}

/// Price candles with a trade drawn on them: its price levels across, the time it was
/// open shaded, and dots where it got in and out. Open and closed trades share it.
struct PriceChart: View {
    struct Level {
        let price: Double?
        let color: Color
        /// Written on the line at the left: "Target", "Entry", "Stop loss".
        var label = ""
        var below = false
        var dash: [CGFloat] = [4, 3]
    }

    struct Mark {
        let time: Double
        let price: Double
        let color: Color
    }

    @EnvironmentObject private var store: Store
    let bars: [Candle]
    /// Seconds one candle covers.
    let step: Double
    var levels: [Level] = []
    var marks: [Mark] = []
    /// When the trade was open (seconds since 1970).
    var span: ClosedRange<Double>? = nil
    let summary: String

    var body: some View {
        Canvas { ctx, size in draw(&ctx, size) }
            .frame(height: 260)
            .accessibilityLabel(summary)
    }

    private func draw(_ ctx: inout GraphicsContext, _ size: CGSize) {
        let cs = Array(bars.suffix(420))
        guard cs.count >= 2 else { return }
        let tagW: CGFloat = 72
        let footer: CGFloat = 22
        let w = size.width - tagW - 2
        let h = size.height - footer
        let shown = levels.filter { $0.price != nil }
        let prices = shown.compactMap(\.price) + marks.map(\.price)
        var lo = min(cs.map(\.low).min() ?? 0, prices.min() ?? .infinity)
        var hi = max(cs.map(\.high).max() ?? 1, prices.max() ?? -.infinity)
        let pad = max((hi - lo) * 0.07, abs(hi) * 1e-6)
        lo -= pad
        hi += pad
        let t0 = cs[0].time
        let total = max(cs[cs.count - 1].time + step - t0, step)
        func x(_ t: Double) -> CGFloat { CGFloat((t - t0) / total) * w }
        func y(_ v: Double) -> CGFloat { 8 + CGFloat((hi - v) / max(hi - lo, 1e-12)) * (h - 14) }
        let slot = w * CGFloat(step / total)
        let bodyW = min(14, max(1.5, slot * 0.62))

        if let span {
            let a = min(max(x(span.lowerBound), 0), w)
            let b = min(max(x(span.upperBound), 0), w)
            if b - a > 1 {
                ctx.fill(Path(CGRect(x: a, y: 0, width: b - a, height: h)), with: .color(Theme.text.opacity(0.06)))
                var edges = Path()
                for edge in [a, b] {
                    edges.move(to: CGPoint(x: edge, y: 0))
                    edges.addLine(to: CGPoint(x: edge, y: h))
                }
                ctx.stroke(edges, with: .color(Theme.line), lineWidth: 1)
            }
        }

        for c in cs {
            let cx = x(c.time + step / 2)
            let color = c.close >= c.open ? Theme.up : Theme.down
            var wick = Path()
            wick.move(to: CGPoint(x: cx, y: y(c.high)))
            wick.addLine(to: CGPoint(x: cx, y: y(c.low)))
            ctx.stroke(wick, with: .color(color), lineWidth: min(1.2, max(0.8, bodyW / 3)))
            let top = y(max(c.open, c.close))
            let bottom = y(min(c.open, c.close))
            let rect = CGRect(x: cx - bodyW / 2, y: top, width: bodyW, height: max(1.5, bottom - top))
            ctx.fill(Path(roundedRect: rect, cornerRadius: min(1, bodyW / 4)), with: .color(color))
        }

        for level in shown {
            guard let v = level.price else { continue }
            var line = Path()
            line.move(to: CGPoint(x: 0, y: y(v)))
            line.addLine(to: CGPoint(x: w, y: y(v)))
            ctx.stroke(line, with: .color(level.color), style: StrokeStyle(lineWidth: 1.2, dash: level.dash))
            if !level.label.isEmpty {
                let ty = level.below ? y(v) + 10 : y(v) - 10
                ctx.draw(Text("\(level.label) · \(Money.usd(v, price: true))")
                    .font(.system(size: 11, weight: .semibold)).foregroundColor(level.color),
                    at: CGPoint(x: 4, y: min(max(ty, 8), h - 6)), anchor: .leading)
            }
        }

        if marks.count >= 2 {
            var path = Path()
            for (i, m) in marks.enumerated() {
                let pt = CGPoint(x: min(max(x(m.time), 0), w), y: y(m.price))
                if i == 0 { path.move(to: pt) } else { path.addLine(to: pt) }
            }
            ctx.stroke(path, with: .color(Theme.text.opacity(0.75)), style: StrokeStyle(lineWidth: 1.4, lineCap: .round))
        }
        for m in marks {
            let pt = CGPoint(x: min(max(x(m.time), 0), w), y: y(m.price))
            ctx.fill(Path(ellipseIn: CGRect(x: pt.x - 6, y: pt.y - 6, width: 12, height: 12)), with: .color(Theme.bg))
            ctx.fill(Path(ellipseIn: CGRect(x: pt.x - 4, y: pt.y - 4, width: 8, height: 8)), with: .color(m.color))
        }

        // price tags on the right, nudged apart where two levels sit close together
        var tags = shown.compactMap { level in level.price.map { (y: y($0), price: $0, color: level.color) } }
        tags.sort { $0.y < $1.y }
        for i in tags.indices.dropFirst() where tags[i].y - tags[i - 1].y < 19 {
            tags[i].y = tags[i - 1].y + 19
        }
        if let last = tags.last, last.y > h - 9 {
            let shift = last.y - (h - 9)
            for i in tags.indices { tags[i].y = max(9, tags[i].y - shift) }
        }
        for tag in tags {
            let box = CGRect(x: w + 2, y: tag.y - 9, width: tagW, height: 18)
            ctx.fill(Path(roundedRect: box, cornerRadius: 4), with: .color(tag.color))
            ctx.draw(Text(Money.inr(tag.price, rate: store.rate)).font(.system(size: 11, weight: .bold)).foregroundColor(Theme.bg),
                     at: CGPoint(x: box.maxX - 4, y: box.midY), anchor: .trailing)
        }

        let withTime = total < 4 * 86400
        for (k, f) in [0.0, 0.5, 1.0].enumerated() {
            let date = Date(timeIntervalSince1970: t0 + total * f)
            let anchor: UnitPoint = k == 0 ? .leading : (k == 2 ? .trailing : .center)
            ctx.draw(Text(Clock.when(date, time: withTime)).font(.system(size: 11)).foregroundColor(Theme.muted),
                     at: CGPoint(x: CGFloat(f) * w, y: h + 13), anchor: anchor)
        }
    }
}

/// A trade on one line: its stop at the left, its entry, its target at the right, and
/// dots for where the price is now or how far it went each way.
struct TradeBar: View {
    struct Mark: Identifiable {
        enum Kind { case now, exit, best, worst, stop }
        let kind: Kind
        let price: Double
        let label: String
        var id: Kind { kind }
    }

    @EnvironmentObject private var store: Store
    let isLong: Bool
    let entry: Double
    /// The first stop: the losing end of the line.
    let stop: Double
    let target: Double?
    var marks: [Mark] = []
    var legend = false

    private var sign: Double { isLong ? 1 : -1 }
    private func gain(_ price: Double) -> Double { (price - entry) * sign }

    /// The winning end: the target, or with no target far enough to hold every dot.
    private var far: Double {
        if let target { return target }
        let risk = abs(entry - stop)
        let reach = max(2 * risk, (marks.map { gain($0.price) }.max() ?? 0) * 1.15)
        return entry + sign * reach
    }

    private func place(_ price: Double) -> CGFloat {
        let from = gain(stop)
        let to = gain(far)
        return CGFloat(min(1, max(0, (gain(price) - from) / max(to - from, 1e-12))))
    }

    var body: some View {
        VStack(spacing: 8) {
            GeometryReader { g in
                let width = g.size.width
                ZStack(alignment: .leading) {
                    Capsule().fill(Theme.upDim).frame(height: 6)
                    Capsule().fill(Theme.downDim).frame(width: width * place(entry), height: 6)
                    Rectangle().fill(Theme.muted).frame(width: 2, height: 16).offset(x: width * place(entry) - 1)
                    ForEach(marks) { mark in
                        dot(mark.kind).offset(x: width * place(mark.price) - 8)
                    }
                }
                .frame(height: 16)
            }
            .frame(height: 16)
            HStack(alignment: .top) {
                end("Stop", stop, Theme.down, .leading)
                Spacer()
                end("Entry", entry, Theme.muted, .center)
                Spacer()
                if let target {
                    end("Target", target, Theme.up, .trailing)
                } else {
                    end(Money.r(gain(far) / max(abs(entry - stop), 1e-12)), far, Theme.up, .trailing)
                }
            }
            if legend, !marks.isEmpty {
                HStack(spacing: 14) {
                    ForEach(marks) { mark in
                        HStack(spacing: 5) {
                            dot(mark.kind).scaleEffect(0.75)
                            Text(mark.label).font(Typo.small).foregroundStyle(Theme.muted)
                        }
                    }
                    Spacer(minLength: 0)
                }
            }
        }
        .accessibilityElement(children: .combine)
    }

    @ViewBuilder private func dot(_ kind: Mark.Kind) -> some View {
        switch kind {
        case .now, .exit:
            Circle().fill(Theme.text).frame(width: 16, height: 16).overlay(Circle().stroke(Theme.bg, lineWidth: 3))
        case .best:
            Circle().fill(Theme.bg).frame(width: 16, height: 16).overlay(Circle().inset(by: 2).stroke(Theme.up, lineWidth: 2.5))
        case .worst:
            Circle().fill(Theme.bg).frame(width: 16, height: 16).overlay(Circle().inset(by: 2).stroke(Theme.down, lineWidth: 2.5))
        case .stop:
            RoundedRectangle(cornerRadius: 2).fill(Theme.down).frame(width: 4, height: 16).frame(width: 16)
        }
    }

    private func end(_ word: String, _ v: Double, _ color: Color, _ align: HorizontalAlignment) -> some View {
        VStack(alignment: align, spacing: 1) {
            Text("\(word) \(Money.inr(v, rate: store.rate))").font(Typo.smallStrong).foregroundStyle(color)
            Text(Money.usd(v, price: true)).font(Typo.small).foregroundStyle(Theme.muted)
        }
        .monospacedDigit()
        .lineLimit(1)
        .minimumScaleFactor(0.75)
    }
}

/// Several bots' balances as percent change on one scale: one line each, in the bot's
/// own colour, around a zero line. The table under the chart names every line.
struct CompareChart: View {
    let series: [CompareSeries]

    var body: some View {
        if series.isEmpty {
            Text("No balance history to compare yet")
                .font(Typo.note)
                .foregroundStyle(Theme.muted)
                .frame(maxWidth: .infinity, minHeight: 150)
        } else {
            Canvas { ctx, size in draw(&ctx, size) }
                .frame(height: 220)
                .accessibilityLabel(series.map { "\($0.name) \(Money.pct($0.change))" }.joined(separator: ", "))
        }
    }

    private func draw(_ ctx: inout GraphicsContext, _ size: CGSize) {
        let axisW: CGFloat = 52
        let footer: CGFloat = 22
        let w = size.width - axisW
        let h = size.height - footer
        let values: [Double] = series.flatMap { $0.points.map(\.value) } + [0.0]
        var lo = values.min() ?? -1
        var hi = values.max() ?? 1
        if hi - lo < 0.2 { lo -= 0.1; hi += 0.1 }
        let pad = (hi - lo) * 0.1
        lo -= pad
        hi += pad
        let t0 = series.compactMap { $0.points.first?.time }.min() ?? 0
        let t1 = series.compactMap { $0.points.last?.time }.max() ?? 1
        func x(_ t: Double) -> CGFloat { CGFloat((t - t0) / max(t1 - t0, 1)) * w }
        func y(_ v: Double) -> CGFloat { 6 + CGFloat((hi - v) / (hi - lo)) * (h - 12) }

        // a quiet grid: the top and bottom of the range, and a firmer zero line
        for v in [hi - pad, lo + pad] where abs(v) > (hi - lo) * 0.08 {
            var grid = Path()
            grid.move(to: CGPoint(x: 0, y: y(v)))
            grid.addLine(to: CGPoint(x: w, y: y(v)))
            ctx.stroke(grid, with: .color(Theme.line), style: StrokeStyle(lineWidth: 1, dash: [2, 4]))
            ctx.draw(Text(Money.pct(v)).font(.system(size: 11)).foregroundColor(Theme.muted),
                     at: CGPoint(x: w + 6, y: y(v)), anchor: .leading)
        }
        var zero = Path()
        zero.move(to: CGPoint(x: 0, y: y(0)))
        zero.addLine(to: CGPoint(x: w, y: y(0)))
        ctx.stroke(zero, with: .color(Theme.muted.opacity(0.7)), lineWidth: 1)
        ctx.draw(Text("0%").font(.system(size: 11, weight: .semibold)).foregroundColor(Theme.text),
                 at: CGPoint(x: w + 6, y: y(0)), anchor: .leading)

        // the real-money bot is drawn last, so its line is never hidden under another
        for s in series.sorted(by: { !$0.isLive && $1.isLive }) {
            var line = Path()
            for (i, p) in s.points.enumerated() {
                let pt = CGPoint(x: x(p.time), y: y(p.value))
                if i == 0 { line.move(to: pt) } else { line.addLine(to: pt) }
            }
            let color = Theme.series(s.bot)
            ctx.stroke(line, with: .color(color), style: StrokeStyle(lineWidth: 2, lineCap: .round, lineJoin: .round))
            if let last = s.points.last {
                let end = CGPoint(x: x(last.time), y: y(last.value))
                ctx.fill(Path(ellipseIn: CGRect(x: end.x - 5, y: end.y - 5, width: 10, height: 10)), with: .color(Theme.bg))
                ctx.fill(Path(ellipseIn: CGRect(x: end.x - 3.5, y: end.y - 3.5, width: 7, height: 7)), with: .color(color))
            }
        }

        let short = t1 - t0 < 2 * 86400
        for f in [0.0, 0.5, 1.0] {
            let date = Date(timeIntervalSince1970: t0 + (t1 - t0) * f)
            let anchor: UnitPoint = f == 0 ? .leading : (f == 1 ? .trailing : .center)
            ctx.draw(Text(short ? Clock.time(date) : Clock.when(date, time: false)).font(.system(size: 11)).foregroundColor(Theme.muted),
                     at: CGPoint(x: CGFloat(f) * w, y: h + 13), anchor: anchor)
        }
    }
}

/// The swatch that ties a row to its line in `CompareChart`.
struct SeriesSwatch: View {
    let bot: Int
    var body: some View {
        Capsule().fill(Theme.series(bot)).frame(width: 16, height: 4).accessibilityHidden(true)
    }
}
