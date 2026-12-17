#if canImport(UIKit)
import SwiftUI
import UpgradeKit

/// The main screen: the orb, what it is doing, and a place to type.
struct AssistantView: View {
    @EnvironmentObject private var model: AppModel

    @State private var draft = ""
    @State private var showSettings = false
    @State private var showHistory = false
    @FocusState private var typing: Bool

    var body: some View {
        ZStack(alignment: .top) {
            Backdrop(glow: glow)

            GeometryReader { area in
                VStack(spacing: 0) {
                    header
                    linkBanner

                    orb(side: orbSide(in: area.size))

                    Text(model.caption)
                        .font(.system(size: 15, weight: .medium, design: .rounded))
                        .foregroundColor(Theme.mist)
                        .multilineTextAlignment(.center)
                        .frame(minHeight: 22)
                        .padding(.horizontal, 24)
                        .padding(.top, 2)

                    conversation
                        .padding(.top, 10)

                    if let question = model.live.confirmation {
                        ConfirmCard(question: question)
                            .padding(.horizontal, 16)
                            .padding(.bottom, 8)
                            .transition(.move(edge: .bottom).combined(with: .opacity))
                    }

                    composer
                }
                .animation(.easeInOut(duration: 0.2), value: model.live.confirmation)
                .animation(.easeInOut(duration: 0.2), value: typing)
            }

            if let notice = model.notice {
                Text(notice)
                    .font(.footnote.weight(.medium))
                    .foregroundColor(Theme.white)
                    .multilineTextAlignment(.center)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 10)
                    .background(Color.black.opacity(0.78))
                    .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                    .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(Theme.line, lineWidth: 1))
                    .padding(.horizontal, 24)
                    .padding(.top, 58)
                    .transition(.move(edge: .top).combined(with: .opacity))
            }
        }
        .animation(.easeInOut(duration: 0.25), value: model.notice)
        .sheet(isPresented: $showSettings) {
            SettingsView()
                .environmentObject(model)
        }
        .sheet(isPresented: $showHistory) {
            HistoryView()
                .environmentObject(model)
        }
    }

    // MARK: The top

    private var header: some View {
        HStack(spacing: 10) {
            Circle()
                .fill(linkColor)
                .frame(width: 8, height: 8)
                .shadow(color: linkColor.opacity(0.8), radius: 4)
            VStack(alignment: .leading, spacing: 1) {
                Text(model.live.profile.assistant.uppercased())
                    .font(.system(size: 13, weight: .semibold, design: .monospaced))
                    .kerning(2)
                    .foregroundColor(Theme.white)
                Text(placeLine)
                    .font(.system(size: 11, weight: .regular, design: .monospaced))
                    .foregroundColor(Theme.mist)
                    .lineLimit(1)
            }
            Spacer(minLength: 8)
            Button {
                showHistory = true
            } label: {
                Image(systemName: "clock.arrow.circlepath")
                    .font(.system(size: 17, weight: .medium))
                    .frame(width: 40, height: 40)
            }
            .accessibilityLabel("Earlier requests")
            Button {
                showSettings = true
            } label: {
                Image(systemName: "slider.horizontal.3")
                    .font(.system(size: 17, weight: .medium))
                    .frame(width: 40, height: 40)
            }
            .accessibilityLabel("Settings")
        }
        .foregroundColor(Theme.mist)
        .padding(.leading, 20)
        .padding(.trailing, 10)
        .padding(.top, 6)
    }

    /// Where the assistant runs, and whether it can reach a computer's screen.
    private var placeLine: String {
        let name = model.active?.name ?? ""
        guard model.isOnline else { return name }
        if model.live.computer.connected { return "\(name) · controls this computer" }
        return "\(name) · no computer control"
    }

    private var linkColor: Color {
        switch model.link {
        case .online: return Theme.good
        case .stopped: return Theme.danger
        case .idle, .connecting, .retrying: return Color.orange
        }
    }

    /// Says so when the connection is down for good, with the ways out.
    @ViewBuilder
    private var linkBanner: some View {
        if case .stopped(let why) = model.link {
            Card {
                VStack(alignment: .leading, spacing: 12) {
                    Text(why)
                        .font(.subheadline)
                        .foregroundColor(Theme.white)
                    HStack(spacing: 10) {
                        Button("Connect again") {
                            model.leave()
                        }
                        .buttonStyle(AccentButtonStyle())
                        Button("Remove") {
                            if let connection = model.active { model.forget(connection) }
                        }
                        .buttonStyle(OutlineButtonStyle(tint: Theme.danger))
                    }
                }
            }
            .padding(.horizontal, 16)
            .padding(.top, 8)
        }
    }

    // MARK: The orb

    private var glow: Color {
        switch model.mood {
        case .listening: return Theme.cyan
        case .waiting: return Color.orange
        case .off: return Theme.mist
        case .standby, .thinking, .acting, .speaking: return Theme.violet
        }
    }

    private func orbSide(in size: CGSize) -> CGFloat {
        if typing { return min(size.width * 0.34, 130) }
        return max(140, min(size.width * 0.82, size.height * 0.40))
    }

    private func orb(side: CGFloat) -> some View {
        OrbView(mood: model.mood, meter: model.meter)
            .frame(width: side, height: side)
            .contentShape(Circle())
            .gesture(
                DragGesture(minimumDistance: 0)
                    .onChanged { _ in
                        model.orbTouchDown()
                    }
                    .onEnded { _ in
                        model.orbTouchUp()
                    }
            )
            .accessibilityElement()
            .accessibilityLabel("\(model.live.profile.assistant), \(model.caption)")
            .accessibilityAddTraits(.isButton)
            .padding(.top, typing ? 0 : 6)
    }

    // MARK: What was said and done

    private var conversation: some View {
        ScrollViewReader { proxy in
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    if let request = model.live.requests.last {
                        RequestView(request: request)
                    } else if model.isOnline {
                        Suggestions { text in
                            _ = model.send(text: text)
                        }
                    }
                    Color.clear
                        .frame(height: 1)
                        .id("end")
                }
                .padding(.horizontal, 20)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .scrollDismissesKeyboard(.interactively)
            .onChange(of: model.live.requests) { _ in
                withAnimation(.easeOut(duration: 0.2)) {
                    proxy.scrollTo("end", anchor: .bottom)
                }
            }
        }
    }

    // MARK: Typing

    private var composer: some View {
        HStack(alignment: .bottom, spacing: 10) {
            TextField("Ask \(model.live.profile.assistant) anything", text: $draft, axis: .vertical)
                .lineLimit(1...4)
                .focused($typing)
                .submitLabel(.send)
                .onSubmit(send)
                .fieldStyle()
                .disabled(!model.isOnline)

            if model.live.isBusy || model.playing {
                Button {
                    model.stopRequest()
                } label: {
                    Image(systemName: "stop.fill")
                        .font(.system(size: 15, weight: .bold))
                        .foregroundColor(.black)
                        .frame(width: 46, height: 46)
                        .background(Theme.danger)
                        .clipShape(Circle())
                }
                .accessibilityLabel("Stop")
            } else {
                Button(action: send) {
                    Image(systemName: "arrow.up")
                        .font(.system(size: 17, weight: .bold))
                        .foregroundColor(.black)
                        .frame(width: 46, height: 46)
                        .background(Theme.accent)
                        .clipShape(Circle())
                }
                .disabled(!canSend)
                .opacity(canSend ? 1 : 0.35)
                .accessibilityLabel("Send")
            }
        }
        .padding(.horizontal, 16)
        .padding(.top, 8)
        .padding(.bottom, 10)
    }

    private var canSend: Bool {
        model.isOnline && !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    private func send() {
        guard model.send(text: draft) else { return }
        draft = ""
        typing = false
    }
}

/// One request and what came of it.
struct RequestView: View {
    let request: LiveRequest

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if !request.text.isEmpty {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Image(systemName: request.source == .voice ? "waveform" : "keyboard")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundColor(Theme.cyan)
                    Text(request.text)
                        .font(.system(size: 17, weight: .medium, design: .rounded))
                        .foregroundColor(Theme.white)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }

            ForEach(Array(request.items.enumerated()), id: \.offset) { entry in
                switch entry.element {
                case .step(let step):
                    StepRow(step: step, answered: answered(step))
                case .say(let text):
                    Text(text)
                        .font(.system(size: 16, weight: .regular, design: .rounded))
                        .foregroundColor(Theme.white.opacity(0.92))
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(12)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(Theme.panel)
                        .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(Theme.line, lineWidth: 1))
                case .error(let message):
                    Label(message, systemImage: "exclamationmark.triangle.fill")
                        .font(.footnote)
                        .foregroundColor(Theme.danger)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }

            if let outcome = request.outcome, request.answer == nil, !outcome.summary.isEmpty {
                Label(outcome.summary, systemImage: outcome.ok ? "checkmark.circle.fill" : "xmark.circle.fill")
                    .font(.footnote)
                    .foregroundColor(outcome.ok ? Theme.good : Theme.danger)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    /// A step's detail that the spoken answer repeats is not shown twice.
    private func answered(_ step: Step) -> Bool {
        guard !step.detail.isEmpty, let answer = request.answer else { return false }
        return answer.hasPrefix(step.detail)
    }
}

/// One thing the assistant did.
struct StepRow: View {
    let step: Step
    let answered: Bool

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            mark
                .frame(width: 16, height: 16)
                .padding(.top, 1)
            VStack(alignment: .leading, spacing: 2) {
                Text(step.title)
                    .font(step.label == nil
                          ? Font.system(size: 13, weight: .regular, design: .monospaced)
                          : Font.system(size: 14, weight: .medium, design: .rounded))
                    .foregroundColor(Theme.white.opacity(0.85))
                    .fixedSize(horizontal: false, vertical: true)
                if !step.detail.isEmpty, !answered {
                    Text(step.detail)
                        .font(.caption)
                        .foregroundColor(Theme.mist)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }

    @ViewBuilder
    private var mark: some View {
        switch step.state {
        case .running:
            ProgressView()
                .scaleEffect(0.7)
                .tint(Theme.cyan)
        case .done:
            Image(systemName: "checkmark")
                .font(.system(size: 11, weight: .bold))
                .foregroundColor(Theme.good)
        case .failed:
            Image(systemName: "xmark")
                .font(.system(size: 11, weight: .bold))
                .foregroundColor(Theme.danger)
        case .denied, .declined:
            Image(systemName: "hand.raised.fill")
                .font(.system(size: 11, weight: .bold))
                .foregroundColor(Color.orange)
        }
    }
}

/// The assistant wants a yes before it does something that cannot be undone.
struct ConfirmCard: View {
    @EnvironmentObject private var model: AppModel
    let question: Confirmation

    var body: some View {
        Card {
            VStack(alignment: .leading, spacing: 10) {
                Label("Allow this?", systemImage: "exclamationmark.shield.fill")
                    .font(.headline)
                    .foregroundColor(Color.orange)
                Text(question.command)
                    .font(.system(size: 14, weight: .medium, design: .monospaced))
                    .foregroundColor(Theme.white)
                    .fixedSize(horizontal: false, vertical: true)
                if !question.reason.isEmpty {
                    Text("It \(question.reason).")
                        .font(.footnote)
                        .foregroundColor(Theme.mist)
                        .fixedSize(horizontal: false, vertical: true)
                }
                HStack(spacing: 10) {
                    Button("Don't allow") {
                        model.answer(question, allow: false)
                    }
                    .buttonStyle(OutlineButtonStyle())
                    Button("Allow") {
                        model.answer(question, allow: true)
                    }
                    .buttonStyle(AccentButtonStyle())
                }
            }
        }
    }
}

/// Things to try, before the first request.
struct Suggestions: View {
    let pick: (String) -> Void

    private let ideas = [
        "What can you do?",
        "What time is it?",
        "Open the calculator",
        "Build me a workflow that answers WhatsApp messages",
    ]

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("TRY SAYING")
                .font(.system(size: 11, weight: .semibold, design: .monospaced))
                .kerning(1.5)
                .foregroundColor(Theme.mist)
            ForEach(ideas, id: \.self) { idea in
                Button {
                    pick(idea)
                } label: {
                    HStack {
                        Text(idea)
                            .font(.system(size: 15, weight: .regular, design: .rounded))
                            .foregroundColor(Theme.white.opacity(0.9))
                            .multilineTextAlignment(.leading)
                        Spacer(minLength: 8)
                        Image(systemName: "arrow.up.right")
                            .font(.system(size: 11, weight: .semibold))
                            .foregroundColor(Theme.mist)
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 11)
                    .background(Theme.panel)
                    .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                    .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(Theme.line, lineWidth: 1))
                }
            }
        }
    }
}

/// Earlier requests of this session, newest first.
struct HistoryView: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ZStack {
                Backdrop()
                if model.live.requests.isEmpty {
                    Text("Nothing yet. What you ask shows up here.")
                        .font(.subheadline)
                        .foregroundColor(Theme.mist)
                        .padding(32)
                } else {
                    ScrollView {
                        VStack(alignment: .leading, spacing: 14) {
                            ForEach(model.live.requests.reversed()) { request in
                                Card {
                                    RequestView(request: request)
                                }
                            }
                        }
                        .padding(16)
                    }
                }
            }
            .navigationTitle("Earlier")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") {
                        dismiss()
                    }
                }
            }
        }
    }
}
#endif
