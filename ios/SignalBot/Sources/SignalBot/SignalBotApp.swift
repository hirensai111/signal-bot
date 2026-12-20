import SwiftUI

/// Signal Bot for iPhone: the server's phone app (signal_bot/phone) in a native shell,
/// reached over Tailscale. The app keeps one setting, the server's address.
@main
struct SignalBotApp: App {
    var body: some Scene {
        WindowGroup {
            RootView()
                .preferredColorScheme(.dark)
        }
    }
}

enum Server {
    /// `tailscale serve --https=8447` on the server (docs/deployment.md, "Phone app").
    static let defaultAddress = "https://signal-bot.tail22ca40.ts.net:8447"
}

enum Theme {
    static let bg = Color(red: 11 / 255, green: 14 / 255, blue: 17 / 255)
    static let surface = Color(red: 20 / 255, green: 24 / 255, blue: 31 / 255)
    static let line = Color(red: 38 / 255, green: 45 / 255, blue: 56 / 255)
    static let text = Color(red: 234 / 255, green: 236 / 255, blue: 239 / 255)
    static let muted = Color(red: 154 / 255, green: 164 / 255, blue: 178 / 255)
    static let accent = Color(red: 1, green: 212 / 255, blue: 0)
    static let warn = Color(red: 245 / 255, green: 185 / 255, blue: 66 / 255)
}

struct RootView: View {
    @AppStorage("serverAddress") private var address = Server.defaultAddress
    @StateObject private var model = WebModel()
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        ZStack {
            Theme.bg.ignoresSafeArea()
            WebContainer(webView: model.webView)
                .ignoresSafeArea()
                .opacity(model.phase == .ready ? 1 : 0)
            switch model.phase {
            case .loading:
                LoadingView { model.showSettings = true }
            case .failed(let message):
                FailedView(message: message, address: address, retry: model.retry) { model.showSettings = true }
            case .ready:
                EmptyView()
            }
        }
        .sheet(isPresented: $model.showSettings) {
            SettingsView(address: $address) { model.open(address) }
        }
        .onAppear { model.open(address) }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active, case .failed = model.phase { model.retry() }
        }
    }
}

// MARK: - Logo (the same marks as the web app's icon.svg, on a 64-unit grid)

struct LogoMark: View {
    var size: CGFloat = 64

    var body: some View {
        Canvas { ctx, canvas in
            let u = canvas.width / 64
            let tile = Path(roundedRect: CGRect(x: 1 * u, y: 1 * u, width: 62 * u, height: 62 * u),
                            cornerRadius: 15 * u)
            ctx.fill(tile, with: .color(Theme.surface))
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
        .accessibilityLabel("Signal Bot")
    }
}

// MARK: - Screens shown before the web app is on screen

struct LoadingView: View {
    let settings: () -> Void

    var body: some View {
        VStack(spacing: 18) {
            Spacer()
            LogoMark(size: 88)
            Text("Signal Bot").font(.system(size: 24, weight: .bold)).foregroundStyle(Theme.text)
            ProgressView().tint(Theme.muted)
            Text("Connecting to your server…").font(.footnote).foregroundStyle(Theme.muted)
            Spacer()
            Button("Server address", action: settings)
                .font(.footnote.weight(.semibold))
                .foregroundStyle(Theme.muted)
                .frame(minHeight: 44)
                .padding(.bottom, 12)
        }
        .padding(.horizontal, 24)
    }
}

struct FailedView: View {
    let message: String
    let address: String
    let retry: () -> Void
    let settings: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Spacer()
            LogoMark(size: 64)
            Text("Can't reach your server")
                .font(.system(size: 26, weight: .bold))
                .foregroundStyle(Theme.text)
            Text(message)
                .font(.subheadline)
                .foregroundStyle(Theme.muted)
                .fixedSize(horizontal: false, vertical: true)
            VStack(alignment: .leading, spacing: 8) {
                Label("Is Tailscale on and connected on this phone?", systemImage: "network")
                Label("Is the phone app running on the server?", systemImage: "server.rack")
            }
            .font(.footnote)
            .foregroundStyle(Theme.warn)
            Text(address)
                .font(.footnote.monospaced())
                .foregroundStyle(Theme.muted)
                .lineLimit(2)
                .textSelection(.enabled)
            Spacer()
            Button(action: retry) {
                Text("Try again").font(.headline).frame(maxWidth: .infinity, minHeight: 52)
            }
            .buttonStyle(.borderedProminent)
            .tint(Theme.accent)
            .foregroundStyle(Color.black)
            Button(action: settings) {
                Text("Change server address")
                    .font(.subheadline.weight(.semibold))
                    .frame(maxWidth: .infinity, minHeight: 44)
            }
            .foregroundStyle(Theme.text)
            .padding(.bottom, 8)
        }
        .padding(.horizontal, 24)
    }
}

struct SettingsView: View {
    @Binding var address: String
    let apply: () -> Void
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
                        address = trimmed
                        dismiss()
                        apply()
                    }
                    .disabled(trimmed.isEmpty)
                }
            }
        }
        .onAppear { draft = address }
        .preferredColorScheme(.dark)
    }
}
