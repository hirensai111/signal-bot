import SignalCore
import SwiftUI

/// The app's dark trading palette (same values as the phone web app).
enum Theme {
    static func hex(_ v: UInt32) -> Color {
        Color(.sRGB, red: Double(v >> 16 & 255) / 255, green: Double(v >> 8 & 255) / 255, blue: Double(v & 255) / 255)
    }

    static let bg = hex(0x0B0E11)
    static let s1 = hex(0x14181F)
    static let s2 = hex(0x1C222B)
    static let line = hex(0x262D38)
    static let text = hex(0xEAECEF)
    static let muted = hex(0x9AA4B2)
    static let up = hex(0x22C58B)
    static let down = hex(0xFF5A6A)
    static let upBg = hex(0x12382D)
    static let downBg = hex(0x41202A)
    static let upDim = hex(0x17503F)
    static let downDim = hex(0x5A2530)
    static let warn = hex(0xF5B942)
    static let warnBg = hex(0x3A2E12)
    static let accent = hex(0xFFD400)
    static let accentInk = hex(0x141000)

    static func tone(_ v: Double?) -> Color {
        guard let v else { return text }
        return v >= 0 ? up : down
    }
}

// MARK: - Money: rupees big, dollars beneath, everywhere

struct MoneyText: View {
    @EnvironmentObject private var store: Store
    let usd: Double?
    var size: CGFloat = 14
    var weight: Font.Weight = .semibold
    var signed = false
    var color: Color? = nil
    var align: HorizontalAlignment = .leading
    var price = false

    var body: some View {
        VStack(alignment: align, spacing: 1) {
            Text(Money.inr(usd, rate: store.rate, sign: signed))
                .font(.system(size: size, weight: weight))
                .foregroundStyle(color ?? (signed ? Theme.tone(usd) : Theme.text))
            Text(Money.usd(usd, sign: signed, price: price))
                .font(.system(size: min(13, max(11, size * 0.78)), weight: .medium))
                .foregroundStyle(Theme.muted)
        }
        .monospacedDigit()
        .lineLimit(1)
        .minimumScaleFactor(0.7)
        .accessibilityElement(children: .combine)
    }
}

/// For sentences: "₹16,337 ($192.20)".
func inlineMoney(_ usd: Double?, rate: Double, signed: Bool = false, price: Bool = false) -> Text {
    Text(Money.inr(usd, rate: rate, sign: signed))
        + Text(" (" + Money.usd(usd, sign: signed, price: price) + ")").foregroundColor(Theme.muted)
}

// MARK: - Small labels

struct Tag: View {
    enum Style { case live, plain, long, short }
    let text: String
    var style: Style = .plain

    var body: some View {
        Text(text)
            .font(.system(size: 11, weight: .bold))
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .foregroundStyle(foreground)
            .background(background, in: RoundedRectangle(cornerRadius: 4))
    }

    private var foreground: Color {
        switch style {
        case .live: return Theme.accentInk
        case .plain: return Theme.muted
        case .long: return Theme.up
        case .short: return Theme.down
        }
    }

    private var background: Color {
        switch style {
        case .live: return Theme.accent
        case .plain: return Theme.s2
        case .long: return Theme.upBg
        case .short: return Theme.downBg
        }
    }
}

struct KindTag: View {
    let kind: String?
    var body: some View {
        Tag(text: kind == "live" ? "LIVE" : kind == "demo" ? "DEMO" : "PAPER", style: kind == "live" ? .live : .plain)
    }
}

struct SideTag: View {
    let isLong: Bool
    var body: some View { Tag(text: isLong ? "Long" : "Short", style: isLong ? .long : .short) }
}

struct BotBadge: View {
    let n: Int
    var live = false
    var small = false

    var body: some View {
        let side: CGFloat = small ? 20 : 24
        let corner: CGFloat = small ? 5 : 6
        Text("\(n)")
            .font(.system(size: small ? 11 : 13, weight: .bold))
            .frame(width: side, height: side)
            .foregroundStyle(live ? Theme.accentInk : Theme.text)
            .background(live ? Theme.accent : Theme.s2, in: RoundedRectangle(cornerRadius: corner))
            .overlay(RoundedRectangle(cornerRadius: corner).stroke(live ? Theme.accent : Theme.line))
            .accessibilityLabel("Bot \(n)")
    }
}

struct ChangePill: View {
    let text: String
    let up: Bool

    var body: some View {
        HStack(spacing: 2) {
            Image(systemName: up ? "chevron.up" : "chevron.down").font(.system(size: 10, weight: .heavy))
            Text(text).font(.system(size: 13, weight: .semibold)).monospacedDigit()
        }
        .padding(.horizontal, 6)
        .padding(.vertical, 3)
        .foregroundStyle(up ? Theme.up : Theme.down)
        .background(up ? Theme.upBg : Theme.downBg, in: RoundedRectangle(cornerRadius: 5))
    }
}

struct StatusLabel: View {
    let text: String
    let health: Health

    private var symbol: String {
        switch health {
        case .ok: return "checkmark.circle"
        case .down: return "xmark.circle"
        case .warn: return "exclamationmark.triangle"
        }
    }

    private var color: Color {
        switch health {
        case .ok: return Theme.up
        case .down: return Theme.down
        case .warn: return Theme.warn
        }
    }

    var body: some View {
        Label { Text(text).lineLimit(1) } icon: { Image(systemName: symbol) }
            .font(.system(size: 13, weight: .semibold))
            .foregroundStyle(color)
    }
}

// MARK: - Layout

/// A titled block of a screen.
struct Block<Content: View, Trailing: View>: View {
    let title: String
    let trailing: Trailing
    let content: Content

    init(_ title: String, @ViewBuilder trailing: () -> Trailing, @ViewBuilder content: () -> Content) {
        self.title = title
        self.trailing = trailing()
        self.content = content()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(title)
                    .font(.system(size: 16, weight: .bold))
                    .foregroundStyle(Theme.text)
                    .accessibilityAddTraits(.isHeader)
                Spacer()
                trailing
            }
            content
        }
        .padding(.horizontal, 16)
        .padding(.top, 22)
    }
}

extension Block where Trailing == EmptyView {
    init(_ title: String, @ViewBuilder content: () -> Content) {
        self.init(title, trailing: { EmptyView() }, content: content)
    }
}

extension View {
    /// A dark card with a hairline edge.
    func card(padding: CGFloat = 14) -> some View {
        self.padding(padding)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Theme.s1, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.line))
    }

    /// A card that holds rows (rows draw their own hairlines with `Hairline`).
    func listCard() -> some View {
        self.frame(maxWidth: .infinity, alignment: .leading)
            .background(Theme.s1, in: RoundedRectangle(cornerRadius: 12))
            .clipShape(RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.line))
    }
}

struct Hairline: View {
    var body: some View { Rectangle().fill(Theme.line).frame(height: 1) }
}

struct KeyValue<V: View>: View {
    let label: String
    var note: String? = nil
    let value: V

    init(_ label: String, note: String? = nil, @ViewBuilder value: () -> V) {
        self.label = label
        self.note = note
        self.value = value()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label).font(.system(size: 12)).foregroundStyle(Theme.muted)
            value
            if let note {
                Text(note).font(.system(size: 12)).foregroundStyle(Theme.muted).lineLimit(2)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

struct FactRow<V: View>: View {
    let label: String
    let value: V

    init(_ label: String, @ViewBuilder value: () -> V) {
        self.label = label
        self.value = value()
    }

    var body: some View {
        HStack(alignment: .center, spacing: 12) {
            Text(label).font(.system(size: 13)).foregroundStyle(Theme.muted)
            Spacer(minLength: 8)
            value
                .font(.system(size: 14, weight: .semibold))
                .foregroundStyle(Theme.text)
                .multilineTextAlignment(.trailing)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 11)
    }
}

struct Meter: View {
    let label: String
    let now: String
    let cap: String
    let fraction: Double
    let note: String
    var hot = false

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline) {
                Text(label).font(.system(size: 14, weight: .semibold))
                Spacer()
                (Text(now).bold() + Text(" / \(cap)").foregroundColor(Theme.muted))
                    .font(.system(size: 14))
                    .monospacedDigit()
            }
            GeometryReader { g in
                ZStack(alignment: .leading) {
                    Capsule().fill(Theme.s2)
                    Capsule()
                        .fill(hot ? Theme.down : Theme.accent)
                        .frame(width: max(3, g.size.width * min(1, max(0, fraction))))
                }
            }
            .frame(height: 6)
            Text(note)
                .font(.system(size: 12))
                .foregroundStyle(Theme.muted)
                .fixedSize(horizontal: false, vertical: true)
        }
        .foregroundStyle(Theme.text)
        .padding(14)
        .accessibilityElement(children: .combine)
    }
}

struct Banner: View {
    enum Tone { case warn, info }
    let title: String
    let message: String
    var tone: Tone = .warn

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: tone == .warn ? "exclamationmark.triangle" : "info.circle")
                .foregroundStyle(tone == .warn ? Theme.warn : Theme.muted)
                .font(.system(size: 18, weight: .semibold))
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.system(size: 15, weight: .bold))
                Text(message).font(.system(size: 13)).fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
        }
        .foregroundStyle(Theme.text)
        .padding(14)
        .background(tone == .warn ? Theme.warnBg : Theme.s1, in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(tone == .warn ? Theme.warn : Theme.line))
        .padding(.horizontal, 16)
        .padding(.top, 14)
    }
}

/// "Can't reach the server right now" over data that is getting old.
struct StaleNote: View {
    @EnvironmentObject private var store: Store

    var body: some View {
        if store.lastError != nil, let at = store.fetchedAt {
            Text("Can't reach the server right now. Showing what it said at \(Clock.time(at)).")
                .font(.system(size: 13))
                .foregroundStyle(Theme.text)
                .padding(12)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Theme.downBg, in: RoundedRectangle(cornerRadius: 8))
                .padding(.horizontal, 16)
                .padding(.top, 10)
        }
    }
}

/// Filter chips: "All" plus one per bot.
struct BotChips: View {
    @EnvironmentObject private var store: Store
    @Binding var selected: Int?
    var allLabel = "All"
    var counts: [Int: Int]? = nil

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 6) {
                chip(nil, allLabel + (counts.map { " · \($0.values.reduce(0, +))" } ?? ""))
                ForEach(store.overview?.allBots ?? []) { b in
                    chip(b.n, shortName(b.title) + (counts.map { " · \($0[b.n] ?? 0)" } ?? ""))
                }
            }
            .padding(.horizontal, 16)
        }
        .padding(.top, 6)
    }

    private func shortName(_ name: String) -> String {
        name.components(separatedBy: " (").first ?? name
    }

    private func chip(_ n: Int?, _ label: String) -> some View {
        let on = selected == n
        return Button {
            selected = n
        } label: {
            Text(label)
                .font(.system(size: 13, weight: on ? .bold : .regular))
                .padding(.horizontal, 12)
                .frame(height: 32)
                .foregroundStyle(on ? Theme.bg : Theme.muted)
                .background(on ? Theme.text : Theme.s2, in: Capsule())
                .frame(minHeight: 44)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(on ? .isSelected : [])
    }
}

/// The screens' background and pull-to-refresh.
struct Screen<Content: View>: View {
    @EnvironmentObject private var store: Store
    let content: Content

    init(@ViewBuilder content: () -> Content) { self.content = content() }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                StaleNote()
                content
                Spacer(minLength: 24)
            }
        }
        .background(Theme.bg.ignoresSafeArea())
        .refreshable { await store.refresh() }
    }
}

struct UpdatedClock: View {
    @EnvironmentObject private var store: Store

    var body: some View {
        Text(store.overview?.generatedAt.map { "Updated \(Clock.time($0)) IST" } ?? "")
            .font(.system(size: 12))
            .foregroundStyle(Theme.muted)
            .monospacedDigit()
    }
}
