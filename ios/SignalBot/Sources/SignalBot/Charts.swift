import SignalCore
import SwiftUI

/// Balance over time, with rupee and dollar marks on the right and dates underneath.
struct BalanceChart: View {
    @EnvironmentObject private var store: Store
    let points: [CurvePoint]

    var body: some View {
        if points.count < 2 {
            Text("No balance history yet")
                .font(.system(size: 13))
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
        let color = values[values.count - 1] >= values[0] ? Theme.up : Theme.down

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
            let color = values[values.count - 1] >= values[0] ? Theme.up : Theme.down
            ctx.stroke(path, with: .color(color), style: StrokeStyle(lineWidth: 1.6, lineCap: .round, lineJoin: .round))
        }
        .accessibilityHidden(true)
    }
}

/// Price candles with the trade's entry, stop, target and the price now drawn across.
struct CandleChart: View {
    @EnvironmentObject private var store: Store
    let bars: [Candle]
    let position: Position

    var body: some View {
        Canvas { ctx, size in draw(&ctx, size) }
            .frame(height: 250)
            .accessibilityLabel("\(position.coin) price candles. Entry \(Money.inr(position.entry, rate: store.rate)), stop \(Money.inr(position.stop, rate: store.rate)), target \(Money.inr(position.target, rate: store.rate)).")
    }

    private func draw(_ ctx: inout GraphicsContext, _ size: CGSize) {
        let cs = Array(bars.suffix(40))
        guard cs.count >= 2 else { return }
        let tagW: CGFloat = 70
        let footer: CGFloat = 22
        let w = size.width - tagW - 2
        let h = size.height - footer
        let levels = [position.entry, position.stop, position.target, position.mark].compactMap { $0 }
        var lo = min(cs.map(\.low).min() ?? 0, levels.min() ?? .infinity)
        var hi = max(cs.map(\.high).max() ?? 1, levels.max() ?? -.infinity)
        let pad = (hi - lo) * 0.06
        lo -= pad
        hi += pad
        func y(_ v: Double) -> CGFloat { 8 + CGFloat((hi - v) / max(hi - lo, 1e-9)) * (h - 12) }
        let step = w / CGFloat(cs.count)
        let bodyW = max(3, step * 0.62)

        for (i, c) in cs.enumerated() {
            let cx = step * CGFloat(i) + step / 2
            let color = c.close >= c.open ? Theme.up : Theme.down
            var wick = Path()
            wick.move(to: CGPoint(x: cx, y: y(c.high)))
            wick.addLine(to: CGPoint(x: cx, y: y(c.low)))
            ctx.stroke(wick, with: .color(color), lineWidth: 1.2)
            let top = y(max(c.open, c.close))
            let bottom = y(min(c.open, c.close))
            let rect = CGRect(x: cx - bodyW / 2, y: top, width: bodyW, height: max(1.5, bottom - top))
            ctx.fill(Path(roundedRect: rect, cornerRadius: 1), with: .color(color))
        }

        func level(_ v: Double?, _ color: Color, _ label: String, below: Bool, dash: [CGFloat] = [4, 3]) {
            guard let v else { return }
            var line = Path()
            line.move(to: CGPoint(x: 0, y: y(v)))
            line.addLine(to: CGPoint(x: w, y: y(v)))
            ctx.stroke(line, with: .color(color), style: StrokeStyle(lineWidth: 1.2, dash: dash))
            let tag = CGRect(x: w + 2, y: y(v) - 9, width: tagW, height: 18)
            ctx.fill(Path(roundedRect: tag, cornerRadius: 3), with: .color(color))
            ctx.draw(Text(Money.inr(v, rate: store.rate)).font(.system(size: 11, weight: .bold)).foregroundColor(Theme.bg),
                     at: CGPoint(x: tag.maxX - 4, y: tag.midY), anchor: .trailing)
            if !label.isEmpty {
                let ty = below ? y(v) + 10 : y(v) - 10
                ctx.draw(Text("\(label) · \(Money.usd(v, price: true))").font(.system(size: 11, weight: .semibold)).foregroundColor(color),
                         at: CGPoint(x: 4, y: ty), anchor: .leading)
            }
        }
        let long = position.isLong
        level(position.target, Theme.up, "Target", below: !long)
        level(position.entry, Theme.muted, "Entry", below: false)
        level(position.stop, Theme.down, "Stop loss", below: long)
        level(position.mark, Theme.text, "", below: false, dash: [1, 3])

        for (k, i) in [0, cs.count / 2, cs.count - 1].enumerated() {
            let date = Date(timeIntervalSince1970: cs[i].time)
            let anchor: UnitPoint = k == 0 ? .leading : (k == 2 ? .trailing : .center)
            ctx.draw(Text(Clock.when(date, time: false)).font(.system(size: 11)).foregroundColor(Theme.muted),
                     at: CGPoint(x: step * CGFloat(i) + step / 2, y: h + 13), anchor: anchor)
        }
    }
}

/// Where the price sits between the stop and the target.
struct RangeBar: View {
    @EnvironmentObject private var store: Store
    let position: Position

    var body: some View {
        if let entry = position.entry, let stop = position.stop, let target = position.target {
            let e = place(entry, stop, target)
            let n = place(position.mark ?? entry, stop, target)
            VStack(spacing: 8) {
                GeometryReader { g in
                    ZStack(alignment: .leading) {
                        Capsule().fill(Theme.upDim).frame(height: 6)
                        Capsule().fill(Theme.downDim).frame(width: g.size.width * e, height: 6)
                        Rectangle().fill(Theme.muted).frame(width: 2, height: 14).offset(x: g.size.width * e - 1)
                        Circle()
                            .fill(Theme.text)
                            .frame(width: 14, height: 14)
                            .overlay(Circle().stroke(Theme.bg, lineWidth: 3))
                            .offset(x: g.size.width * n - 7)
                    }
                    .frame(height: 14)
                }
                .frame(height: 14)
                HStack(alignment: .top) {
                    label("Stop", stop, Theme.down, .leading)
                    Spacer()
                    label("Entry", entry, Theme.muted, .center)
                    Spacer()
                    label("Target", target, Theme.up, .trailing)
                }
            }
            .padding(.top, 14)
            .accessibilityElement(children: .combine)
        }
    }

    private func place(_ v: Double, _ stop: Double, _ target: Double) -> CGFloat {
        let lo = min(stop, target)
        let hi = max(stop, target)
        let f = CGFloat(min(1, max(0, (v - lo) / max(hi - lo, 1e-9))))
        return position.isLong ? f : 1 - f
    }

    private func label(_ word: String, _ v: Double, _ color: Color, _ align: HorizontalAlignment) -> some View {
        VStack(alignment: align, spacing: 1) {
            Text("\(word) \(Money.inr(v, rate: store.rate))").font(.system(size: 12, weight: .semibold)).foregroundStyle(color)
            Text(Money.usd(v, price: true)).font(.system(size: 11)).foregroundStyle(Theme.muted)
        }
        .monospacedDigit()
        .lineLimit(1)
        .minimumScaleFactor(0.75)
    }
}
