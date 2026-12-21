import SignalCore
import SwiftUI
import UIKit
import UserNotifications

/// Signal Bot for iPhone: every bot, natively, from the server's phone service
/// (signal_bot/phone) over Tailscale.
@main
struct SignalBotApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @StateObject private var store = Store()

    init() {
        // The range and filter switches in the app's own colours: the chosen part is a
        // light pill with dark text, the same as the bot filter chips.
        let switches = UISegmentedControl.appearance()
        switches.backgroundColor = UIColor(Theme.s2)
        switches.selectedSegmentTintColor = UIColor(Theme.text)
        switches.setTitleTextAttributes([.foregroundColor: UIColor(Theme.muted)], for: .normal)
        switches.setTitleTextAttributes([.foregroundColor: UIColor(Theme.bg)], for: .selected)
        // Page titles in the bar are always the app's text colour on its dark background.
        let bar = UINavigationBar.appearance()
        bar.titleTextAttributes = [.foregroundColor: UIColor(Theme.text)]
        bar.largeTitleTextAttributes = [.foregroundColor: UIColor(Theme.text)]
    }

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(store)
                .preferredColorScheme(.dark)
                .tint(Theme.accent)
                // text follows the phone's size setting, up to where the rows still fit
                .dynamicTypeSize(...DynamicTypeSize.xxLarge)
        }
    }
}

enum Server {
    /// `tailscale serve --https=8447` on the server (docs/deployment.md, "Phone app").
    static let defaultAddress = "https://signal-bot.tail22ca40.ts.net:8447"
}

enum Tab: Hashable { case home, positions, history, health, control }

enum Route: Hashable {
    case bot(Int)
    case position(bot: Int, id: String)
    case trade(bot: Int, id: String)
    case compare
    case calendar
    case decisions(Int)
    case watch(Int)
    case inbox
    case notifications
}

/// The part of the app iOS talks to about notifications: the device's address for
/// Apple's push service, and which notification was tapped. It hands both to the Store.
final class AppDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    /// Set by the app once its Store exists.
    static var onToken: ((Result<String, Error>) -> Void)?
    static var onOpen: ((NotifyRoute) -> Void)?
    /// A notification tapped before the app had finished starting.
    static var waiting: NotifyRoute?

    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        UNUserNotificationCenter.current().delegate = self
        return true
    }

    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data) {
        Self.onToken?(.success(deviceToken.map { String(format: "%02x", $0) }.joined()))
    }

    func application(_ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: Error) {
        Self.onToken?(.failure(error))
    }

    /// Show a notification even while the app is open.
    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler([.banner, .list, .sound])
    }

    /// A tap on a notification opens the page it is about.
    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler completionHandler: @escaping () -> Void) {
        let route = NotifyRoute(payload: response.notification.request.content.userInfo["route"]) ?? NotifyRoute(kind: "inbox")
        if let open = Self.onOpen { open(route) } else { Self.waiting = route }
        completionHandler()
    }
}

struct RootView: View {
    @EnvironmentObject private var store: Store
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        Group {
            if store.overview == nil {
                if let error = store.lastError {
                    ConnectionView(message: error)
                } else {
                    LoadingView()
                }
            } else {
                MainTabs()
            }
        }
        .background(Theme.bg.ignoresSafeArea())
        .sheet(isPresented: $store.showSettings) { SettingsView() }
        .onAppear {
            store.startPolling()
            AppDelegate.onToken = { result in Task { @MainActor in await store.pushRegistered(result) } }
            AppDelegate.onOpen = { route in Task { @MainActor in store.open(route) } }
            if let route = AppDelegate.waiting {
                AppDelegate.waiting = nil
                store.open(route)
            }
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active {
                store.startPolling()
                Task { await store.checkPush() }
            } else {
                store.stopPolling()
            }
        }
        .task { await store.checkPush() }
    }
}

struct MainTabs: View {
    @EnvironmentObject private var store: Store

    var body: some View {
        TabView(selection: $store.tab) {
            screen(path: $store.homePath) { HomeScreen() }
                .tabItem { Label("Home", systemImage: "house") }.tag(Tab.home)
            screen { PositionsScreen() }
                .tabItem { Label("Positions", systemImage: "square.stack.3d.up") }.tag(Tab.positions)
            screen { HistoryScreen() }
                .tabItem { Label("History", systemImage: "clock") }.tag(Tab.history)
            screen { HealthScreen() }
                .tabItem { Label("Health", systemImage: "waveform.path.ecg") }
                .badge(store.overview.map(Insights.problemCount) ?? 0)
                .tag(Tab.health)
            screen { ControlScreen() }
                .tabItem { Label("Control", systemImage: "power") }.tag(Tab.control)
        }
        .toolbarBackground(Theme.s1, for: .tabBar)
        .toolbarBackground(.visible, for: .tabBar)
    }

    /// One tab: its own stack of pages. Home's stack can be set from outside (`path`), so
    /// a tapped notification can open the page it is about.
    private func screen<V: View>(path: Binding<[Route]>? = nil, @ViewBuilder _ content: () -> V) -> some View {
        let pages = content()
            .navigationDestination(for: Route.self) { route in destination(route) }
            .toolbarBackground(Theme.bg, for: .navigationBar)
            .toolbarBackground(.visible, for: .navigationBar)
        return Group {
            if let path {
                NavigationStack(path: path) { pages }
            } else {
                NavigationStack { pages }
            }
        }
    }

    @ViewBuilder private func destination(_ route: Route) -> some View {
        switch route {
        case .bot(let n): BotScreen(n: n)
        case .position(let bot, let id): PositionScreen(botN: bot, positionID: id)
        case .trade(let bot, let id): TradeScreen(botN: bot, tradeID: id)
        case .compare: CompareScreen()
        case .calendar: CalendarScreen()
        case .decisions(let n): DecisionsScreen(n: n)
        case .watch(let n): WatchScreen(n: n)
        case .inbox: InboxScreen()
        case .notifications: NotificationsScreen()
        }
    }
}

// MARK: - Before the first answer from the server

struct LoadingView: View {
    @EnvironmentObject private var store: Store

    var body: some View {
        VStack(spacing: 18) {
            Spacer()
            LogoMark(size: 88)
            Text("Signal Bot").font(Typo.figure2).foregroundStyle(Theme.text)
            ProgressView().tint(Theme.muted)
            Text("Connecting to your server…").font(Typo.note).foregroundStyle(Theme.muted)
            Spacer()
            Button("Server address") { store.showSettings = true }
                .font(Typo.noteStrong)
                .foregroundStyle(Theme.muted)
                .frame(minHeight: 44)
        }
        .padding(24)
    }
}

struct ConnectionView: View {
    @EnvironmentObject private var store: Store
    let message: String

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Spacer()
            LogoMark(size: 64)
            Text(store.serverAnswered ? "Your server answered, but not as expected" : "Can't reach your server")
                .font(Typo.figure)
                .foregroundStyle(Theme.text)
            Text(message).font(Typo.body).foregroundStyle(Theme.muted)
            if !store.serverAnswered {
                VStack(alignment: .leading, spacing: 8) {
                    Label("Is Tailscale on and connected on this phone?", systemImage: "network")
                    Label("Is the phone app running on the server?", systemImage: "server.rack")
                }
                .font(Typo.note)
                .foregroundStyle(Theme.warn)
            }
            Text(store.address).font(Typo.note.monospaced()).foregroundStyle(Theme.muted).lineLimit(2)
            Spacer()
            Button {
                Task { await store.refresh() }
            } label: {
                Text("Try again").font(.headline).frame(maxWidth: .infinity, minHeight: 52)
            }
            .buttonStyle(.borderedProminent)
            .tint(Theme.accent)
            .foregroundStyle(Theme.accentInk)
            Button {
                store.showSettings = true
            } label: {
                Text("Change server address").font(.subheadline.weight(.semibold)).frame(maxWidth: .infinity, minHeight: 44)
            }
            .foregroundStyle(Theme.text)
        }
        .padding(24)
    }
}

// MARK: - Logo (same marks as the web app's icon.svg, on a 64-unit grid)

struct LogoMark: View {
    var size: CGFloat = 64

    var body: some View {
        Canvas { ctx, canvas in
            let u = canvas.width / 64
            let tile = Path(roundedRect: CGRect(x: u, y: u, width: 62 * u, height: 62 * u), cornerRadius: 15 * u)
            ctx.fill(tile, with: .color(Theme.s1))
            ctx.stroke(tile, with: .color(Theme.line), lineWidth: 2 * u)
            var wicks = Path()
            wicks.move(to: CGPoint(x: 23 * u, y: 21 * u))
            wicks.addLine(to: CGPoint(x: 23 * u, y: 46 * u))
            wicks.move(to: CGPoint(x: 41 * u, y: 13 * u))
            wicks.addLine(to: CGPoint(x: 41 * u, y: 41 * u))
            ctx.stroke(wicks, with: .color(Theme.accent), style: StrokeStyle(lineWidth: 3.4 * u, lineCap: .round))
            for r in [CGRect(x: 17, y: 27, width: 12, height: 14), CGRect(x: 35, y: 18, width: 12, height: 17)] {
                let rect = CGRect(x: r.minX * u, y: r.minY * u, width: r.width * u, height: r.height * u)
                ctx.fill(Path(roundedRect: rect, cornerRadius: 3.2 * u), with: .color(Theme.accent))
            }
            let mouth = CGRect(x: 23 * u, y: 50 * u, width: 18 * u, height: 3.6 * u)
            ctx.fill(Path(roundedRect: mouth, cornerRadius: 1.8 * u), with: .color(Theme.accent))
        }
        .frame(width: size, height: size)
        .accessibilityHidden(true)
    }
}
