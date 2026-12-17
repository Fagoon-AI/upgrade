#if canImport(UIKit)
import SwiftUI
import UpgradeKit

/// Upgrade for iPhone: the assistant that runs on your computer, in your
/// pocket. The phone is a microphone, a speaker and a screen for it; the
/// thinking and the work happen on the computer (or a hosted Upgrade).
@main
struct UpgradeApp: App {
    @StateObject private var model = AppModel()
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(model)
                .preferredColorScheme(.dark)
                .tint(Theme.cyan)
                // A pairing code scanned with the Camera app opens the app here.
                .onOpenURL { url in
                    model.open(url: url)
                }
        }
        .onChange(of: scenePhase) { phase in
            switch phase {
            case .active:
                model.becameActive()
            case .background:
                model.enteredBackground()
            default:
                break
            }
        }
    }
}

/// The Connect screen until a computer or server is chosen, then the assistant.
struct RootView: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        ZStack {
            if model.active == nil {
                ConnectView()
                    .transition(.opacity)
            } else {
                AssistantView()
                    .transition(.opacity)
            }
        }
        .animation(.easeInOut(duration: 0.25), value: model.active == nil)
    }
}
#endif
