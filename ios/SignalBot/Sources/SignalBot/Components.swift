import SignalCore
import SwiftUI

// The app's one set of colours, text sizes, spacing and building blocks. Screens are
// made only of these, so a row, a card or a figure looks the same wherever it appears.

/// The dark trading palette (same values as the phone web app).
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

    /// Green for a gain, red for a loss, and plain for nothing either way.
    static func tone(_ v: Double?) -> Color {
        guard let v, abs(v) >= 0.005 else { return text }
        return v > 0 ? up : down
    }

    /// One line colour per bot, for charts that draw several bots together. The colour
    /// belongs to the bot's number, so a bot keeps it whichever others are shown.
    /// Checked on this background for colour-blind and normal vision (the dataviz
    /// validator: every neighbouring pair passes); green and red are left out because
    /// here they mean profit and loss. A sixth bot and beyond share the grey.
    private static let seriesColours = [hex(0xD28E05), hex(0x338CED), hex(0xE24D8B), hex(0x9887EF), hex(0xE76624)]

    static func series(_ bot: Int) -> Color {
        (1...seriesColours.count).contains(bot) ? seriesColours[bot - 1] : muted
    }
}

/// Text sizes. System text styles, so they follow the phone's text-size setting.
enum Typo {
    static let hero = Font.system(.largeTitle, weight: .bold) // the balance
    static let figure = Font.system(.title, weight: .bold) // a screen's main number
    static let figure2 = Font.system(.title2, weight: .bold)
    static let section = Font.system(.headline) // block titles
    static let title = Font.system(.subheadline, weight: .bold) // row titles
    static let value = Font.system(.subheadline, weight: .semibold) // values
    static let body = Font.system(.subheadline) // sentences
    static let note = Font.system(.footnote) // second lines
    static let noteStrong = Font.system(.footnote, weight: .semibold)
    static let small = Font.system(.caption) // labels over values
    static let smallStrong = Font.system(.caption, weight: .semibold)
    static let tag = Font.system(.caption2, weight: .bold)
}

/// Spacing. A screen is blocks 28 apart; related cards sit 12 apart; insides are 14.
enum Space {
    static let edge: CGFloat = 16
    static let section: CGFloat = 28
    static let group: CGFloat = 12
    static let inset: CGFloat = 14
    static let radius: CGFloat = 12
}

enum Gap {
    case first, group, section

    var points: CGFloat {
        switch self {
        case .first: return 8
        case .group: return Space.group
        case .section: return Space.section
        }
    }
}

extension View {
    /// Puts a piece on the screen: the side margins, and the gap above it.
    func placed(_ gap: Gap = .group) -> some View {
        padding(.horizontal, Space.edge).padding(.top, gap.points)
    }

    /// A dark card with a hairline edge.
    func card() -> some View {
        padding(Space.inset)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Theme.s1, in: RoundedRectangle(cornerRadius: Space.radius))
            .overlay(RoundedRectangle(cornerRadius: Space.radius).stroke(Theme.line))
    }

    /// A card that holds rows (see `Rows`).
    func listCard() -> some View {
        frame(maxWidth: .infinity, alignment: .leading)
            .background(Theme.s1, in: RoundedRectangle(cornerRadius: Space.radius))
            .clipShape(RoundedRectangle(cornerRadius: Space.radius))
            .overlay(RoundedRectangle(cornerRadius: Space.radius).stroke(Theme.line))
    }

    /// The inside of a list row: the same insets and a comfortable touch height everywhere.
    func row() -> some View {
        foregroundStyle(Theme.text)
            .padding(.horizontal, Space.inset)
            .padding(.vertical, 12)
            .frame(minHeight: 60)
            .contentShape(Rectangle())
    }
}

// MARK: - Money: rupees big, dollars beneath, everywhere

struct MoneyText: View {
    enum Size { case hero, figure, figure2, row, value, small }

    @EnvironmentObject private var store: Store
    let usd: Double?
    var size: Size = .value
    var signed = false
    var color: Color? = nil
    var align: HorizontalAlignment = .leading
    var price = false
    /// Goes after the dollars: "−$53.04 · −0.97R".
    var extra: String? = nil
    var extraColor: Color? = nil

    private var fonts: (Font, Font) {
        switch size {
        case .hero: return (Typo.hero, Font.system(.subheadline, weight: .medium))
        case .figure: return (Typo.figure, Font.system(.footnote, weight: .medium))
        case .figure2: return (Typo.figure2, Font.system(.footnote, weight: .medium))
        case .row: return (Typo.title, Typo.small)
        case .value: return (Typo.value, Typo.small)
        case .small: return (Typo.noteStrong, Typo.small)
        }
    }

    var body: some View {
        VStack(alignment: align, spacing: 1) {
            Text(Money.inr(usd, rate: store.rate, sign: signed))
                .font(fonts.0)
                .foregroundStyle(color ?? (signed ? Theme.tone(usd) : Theme.text))
            (Text(Money.usd(usd, sign: signed, price: price)).foregroundColor(Theme.muted)
                + Text(extra.map { " · \($0)" } ?? "").foregroundColor(extraColor ?? Theme.muted))
                .font(fonts.1)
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
            .font(Typo.tag)
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .foregroundStyle(foreground)
            .background(background, in: RoundedRectangle(cornerRadius: 5))
            .fixedSize()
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
        Tag(text: kind == "live" ? "Live" : kind == "demo" ? "Demo" : "Paper", style: kind == "live" ? .live : .plain)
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
        let side: CGFloat = small ? 20 : 26
        let corner: CGFloat = small ? 5 : 7
        Text("\(n)")
            .font(.system(size: small ? 11 : 13, weight: .bold))
            .frame(width: side, height: side)
            .foregroundStyle(live ? Theme.accentInk : Theme.text)
            .background(live ? Theme.accent : Theme.s2, in: RoundedRectangle(cornerRadius: corner))
            .overlay(RoundedRectangle(cornerRadius: corner).stroke(live ? Theme.accent : Theme.line))
            .accessibilityLabel("Bot \(n)")
    }
}

/// A change with its direction: up in green, down in red, and no arrow or colour
/// when there is no change.
struct ChangePill: View {
    let text: String
    /// The change itself; only its sign is used.
    let value: Double?

    private var flat: Bool { abs(value ?? 0) < 0.005 }
    private var up: Bool { (value ?? 0) > 0 }

    var body: some View {
        HStack(spacing: 2) {
            if !flat {
                Image(systemName: up ? "chevron.up" : "chevron.down").font(.system(.caption2, weight: .heavy))
            }
            Text(text).font(Typo.noteStrong).monospacedDigit()
        }
        .padding(.horizontal, 6)
        .padding(.vertical, 3)
        .foregroundStyle(flat ? Theme.muted : (up ? Theme.up : Theme.down))
        .background(flat ? Theme.s2 : (up ? Theme.upBg : Theme.downBg), in: RoundedRectangle(cornerRadius: 5))
        .fixedSize()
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
            .font(Typo.noteStrong)
            .foregroundStyle(color)
    }
}

/// "This row opens something."
struct Chevron: View {
    var body: some View {
        Image(systemName: "chevron.right")
            .font(.system(.caption, weight: .semibold))
            .foregroundStyle(Theme.muted)
            .accessibilityHidden(true)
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
            HStack(alignment: .firstTextBaseline) {
                Text(title)
                    .font(Typo.section)
                    .foregroundStyle(Theme.text)
                    .accessibilityAddTraits(.isHeader)
                Spacer()
                trailing
            }
            content
        }
        .placed(.section)
    }
}

extension Block where Trailing == EmptyView {
    init(_ title: String, @ViewBuilder content: () -> Content) {
        self.init(title, trailing: { EmptyView() }, content: content)
    }
}

/// The small text beside a block's title: a count, a total, a unit.
struct BlockNote: View {
    let text: String
    init(_ text: String) { self.text = text }
    var body: some View { Text(text).font(Typo.small).foregroundStyle(Theme.muted).monospacedDigit() }
}

/// A block's link that opens another page.
struct BlockNav: View {
    let title: String
    let route: Route

    var body: some View {
        NavigationLink(value: route) { Text(title).font(Typo.noteStrong) }
            .frame(minHeight: 30)
    }
}

/// A block's link to more: "See all".
struct BlockLink: View {
    let title: String
    let action: () -> Void

    var body: some View {
        Button(title, action: action)
            .font(Typo.noteStrong)
            .frame(minHeight: 30)
    }
}

/// Rows in one card, a hairline between each.
struct Rows<Item: Identifiable, Row: View>: View {
    let items: [Item]
    @ViewBuilder let row: (Item) -> Row

    var body: some View {
        VStack(spacing: 0) {
            ForEach(Array(items.enumerated()), id: \.element.id) { i, item in
                if i > 0 { Hairline() }
                row(item)
            }
        }
        .listCard()
    }
}

struct Hairline: View {
    var body: some View { Rectangle().fill(Theme.line).frame(height: 1) }
}

/// What a block says when it has nothing to list.
struct EmptyNote: View {
    let text: String
    init(_ text: String) { self.text = text }

    var body: some View {
        Text(text)
            .font(Typo.note)
            .foregroundStyle(Theme.muted)
            .fixedSize(horizontal: false, vertical: true)
            .card()
    }
}

/// The small print under a block.
struct Footnote: View {
    let text: Text
    init(_ text: Text) { self.text = text }
    init(_ text: String) { self.text = Text(text) }

    var body: some View {
        text.font(Typo.small).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
    }
}

/// A label over a value, for the strips of two or three figures.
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
        VStack(alignment: .leading, spacing: 3) {
            Text(label).font(Typo.small).foregroundStyle(Theme.muted).lineLimit(1).minimumScaleFactor(0.8)
            value
            if let note {
                Text(note).font(Typo.small).foregroundStyle(Theme.muted).lineLimit(2)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// A plain value in a `KeyValue` strip, sized like the rupee line of `MoneyText`.
struct PlainValue: View {
    let text: String
    var color: Color = Theme.text
    init(_ text: String, color: Color = Theme.text) {
        self.text = text
        self.color = color
    }

    var body: some View { Text(text).font(Typo.value).foregroundStyle(color).monospacedDigit() }
}

/// A strip of figures in one card.
struct Figures<Content: View>: View {
    let content: Content
    init(@ViewBuilder content: () -> Content) { self.content = content() }

    var body: some View {
        HStack(alignment: .top, spacing: 10) { content }
            .foregroundStyle(Theme.text)
            .card()
    }
}

/// A label on the left, its value on the right: the rows of a facts card.
struct FactRow<V: View>: View {
    let label: String
    var note: String? = nil
    let value: V

    init(_ label: String, note: String? = nil, @ViewBuilder value: () -> V) {
        self.label = label
        self.note = note
        self.value = value()
    }

    var body: some View {
        HStack(alignment: .center, spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text(label).font(Typo.note).foregroundStyle(Theme.muted)
                if let note {
                    Text(note).font(Typo.small).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                }
            }
            Spacer(minLength: 8)
            value
                .font(Typo.value)
                .foregroundStyle(Theme.text)
                .multilineTextAlignment(.trailing)
                .monospacedDigit()
        }
        .padding(.horizontal, Space.inset)
        .padding(.vertical, 12)
        .frame(minHeight: 48)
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
                Text(label).font(Typo.value)
                Spacer()
                (Text(now).bold() + Text(" / \(cap)").foregroundColor(Theme.muted))
                    .font(Typo.body)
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
                .font(Typo.small)
                .foregroundStyle(Theme.muted)
                .fixedSize(horizontal: false, vertical: true)
        }
        .foregroundStyle(Theme.text)
        .padding(Space.inset)
        .accessibilityElement(children: .combine)
    }
}

struct Banner: View {
    enum Tone { case warn, info, bad }
    let title: String
    let message: String
    var tone: Tone = .warn

    private var symbol: String {
        switch tone {
        case .warn: return "exclamationmark.triangle"
        case .info: return "info.circle"
        case .bad: return "wifi.slash"
        }
    }

    private var ink: Color {
        switch tone {
        case .warn: return Theme.warn
        case .info: return Theme.muted
        case .bad: return Theme.down
        }
    }

    private var fill: Color {
        switch tone {
        case .warn: return Theme.warnBg
        case .info: return Theme.s1
        case .bad: return Theme.downBg
        }
    }

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: symbol)
                .foregroundStyle(ink)
                .font(.system(.body, weight: .semibold))
            VStack(alignment: .leading, spacing: 3) {
                Text(title).font(Typo.title)
                if !message.isEmpty {
                    Text(message).font(Typo.note).fixedSize(horizontal: false, vertical: true)
                }
            }
            Spacer(minLength: 0)
        }
        .foregroundStyle(Theme.text)
        .padding(Space.inset)
        .background(fill, in: RoundedRectangle(cornerRadius: Space.radius))
        .overlay(RoundedRectangle(cornerRadius: Space.radius).stroke(tone == .info ? Theme.line : ink.opacity(0.7)))
        .accessibilityElement(children: .combine)
    }
}

/// Shown over data that is getting old because the server stopped answering.
struct StaleNote: View {
    @EnvironmentObject private var store: Store

    var body: some View {
        if let at = store.fetchedAt {
            if store.lastError != nil {
                Banner(title: "Can't reach the server right now",
                       message: "These are the numbers saved at \(Clock.when(at)) IST. Check that Tailscale is on, then pull down to try again.",
                       tone: .bad)
                    .placed(.first)
            } else if !store.isLive {
                Banner(title: "Saved numbers from \(Clock.when(at)) IST", message: "Connecting to your server for new ones.", tone: .info)
                    .placed(.first)
            }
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
                    chip(b.n, b.shortTitle + (counts.map { " · \($0[b.n] ?? 0)" } ?? ""))
                }
            }
            .padding(.horizontal, Space.edge)
        }
        .padding(.top, 4)
    }

    private func chip(_ n: Int?, _ label: String) -> some View {
        let on = selected == n
        return Button {
            selected = n
        } label: {
            Text(label)
                .font(on ? Typo.noteStrong : Typo.note)
                .padding(.horizontal, 12)
                .frame(minHeight: 32)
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
                Spacer(minLength: 32)
            }
        }
        .background(Theme.bg.ignoresSafeArea())
        .refreshable { await store.refresh() }
    }
}

/// When the numbers on screen were last fetched, for the top bar.
struct UpdatedClock: View {
    @EnvironmentObject private var store: Store

    var body: some View {
        let fresh = store.isLive && store.lastError == nil
        Text(store.overview?.generatedAt.map { fresh ? "Updated \(Clock.time($0)) IST" : "Saved \(Clock.when($0))" } ?? "")
            .font(Typo.small)
            .foregroundStyle(fresh ? Theme.muted : Theme.warn)
            .monospacedDigit()
    }
}

/// A timed line: an order, an alert, a stop or a restart.
struct EventRow: View {
    let time: String
    let text: Text
    var note: String? = nil

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Text(time)
                .font(Typo.smallStrong)
                .foregroundStyle(Theme.muted)
                .monospacedDigit()
                .lineLimit(1)
                .minimumScaleFactor(0.8)
                .frame(width: 92, alignment: .leading)
            VStack(alignment: .leading, spacing: 3) {
                text.font(Typo.note).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                if let note {
                    Text(note).font(Typo.small).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                }
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, Space.inset)
        .padding(.vertical, 12)
    }
}

/// The text boxes of the Control screen.
struct FieldBox: ViewModifier {
    func body(content: Content) -> some View {
        content
            .font(Typo.body)
            .padding(.horizontal, Space.inset)
            .frame(minHeight: 50)
            .background(Theme.s1, in: RoundedRectangle(cornerRadius: Space.radius))
            .overlay(RoundedRectangle(cornerRadius: Space.radius).stroke(Theme.line))
    }
}

func units(_ u: Double?) -> String {
    guard let u else { return "—" }
    if u >= 100 { return String(format: "%.0f units", u) }
    var text = String(format: "%.4f", u)
    while text.contains("."), text.hasSuffix("0") { text.removeLast() }
    if text.hasSuffix(".") { text.removeLast() }
    return text + " units"
}

func venueName(_ v: String?) -> String {
    switch v {
    case "delta": return "Delta India"
    case "binance": return "Binance"
    default: return "the exchange"
    }
}
