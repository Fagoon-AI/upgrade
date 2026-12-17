#if canImport(UIKit)
import SwiftUI
import UpgradeKit

/// The assistant's settings on this phone, and the connection it is reached
/// through.
struct SettingsView: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.dismiss) private var dismiss

    /// The longest names the computer accepts.
    private static let assistantMax = 24
    private static let userMax = 40

    @State private var assistant = ""
    @State private var user = ""
    @State private var showAddress = false
    @State private var address = ""
    @State private var addressRefused = false
    @State private var askForget = false

    var body: some View {
        NavigationStack {
            ZStack {
                Backdrop()
                ScrollView {
                    VStack(alignment: .leading, spacing: 16) {
                        if !model.isOnline {
                            Text("Not connected right now. The settings of the assistant can be changed once it is back.")
                                .font(.footnote)
                                .foregroundColor(Theme.danger)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        names
                        voice
                        safety
                        connection
                        Text(version)
                            .font(.caption)
                            .foregroundColor(Theme.mist.opacity(0.7))
                            .frame(maxWidth: .infinity)
                            .padding(.top, 4)
                    }
                    .padding(16)
                }
            }
            .navigationTitle("Settings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") {
                        dismiss()
                    }
                }
            }
            .onAppear {
                assistant = model.live.profile.assistant
                user = model.live.profile.user
            }
            .confirmationDialog(forgetQuestion, isPresented: $askForget, titleVisibility: .visible) {
                Button(forgetLabel, role: .destructive) {
                    if let saved = model.active {
                        model.forget(saved)
                    }
                    dismiss()
                }
                Button("Cancel", role: .cancel) {}
            }
        }
    }

    // MARK: Names

    private var names: some View {
        Card {
            VStack(alignment: .leading, spacing: 10) {
                heading("Your assistant")
                label("Its name")
                TextField("Upgrade", text: $assistant)
                    .textInputAutocapitalization(.words)
                    .autocorrectionDisabled(true)
                    .submitLabel(.done)
                    .fieldStyle()
                    .onChange(of: assistant) { value in
                        if value.count > Self.assistantMax {
                            assistant = String(value.prefix(Self.assistantMax))
                        }
                    }
                label("What it calls you")
                TextField("Your name", text: $user)
                    .textInputAutocapitalization(.words)
                    .autocorrectionDisabled(true)
                    .submitLabel(.done)
                    .fieldStyle()
                    .onChange(of: user) { value in
                        if value.count > Self.userMax {
                            user = String(value.prefix(Self.userMax))
                        }
                    }
                if namesChanged {
                    Button("Save") {
                        model.saveProfile(assistant: assistant, user: user)
                        assistant = model.live.profile.assistant
                        user = model.live.profile.user
                    }
                    .buttonStyle(AccentButtonStyle())
                    .disabled(!model.isOnline)
                    .opacity(model.isOnline ? 1 : 0.4)
                }
                note("The name is also what it listens for: \"\(wakePhrase)\".")
            }
        }
    }

    private var namesChanged: Bool {
        let name = assistant.trimmingCharacters(in: .whitespacesAndNewlines)
        let who = user.trimmingCharacters(in: .whitespacesAndNewlines)
        return (!name.isEmpty && name != model.live.profile.assistant) || who != model.live.profile.user
    }

    private var wakePhrase: String {
        let name = assistant.trimmingCharacters(in: .whitespacesAndNewlines)
        return name.isEmpty ? model.live.profile.wakePhrase : "Hey \(name)"
    }

    // MARK: Voice

    private var voice: some View {
        Card {
            VStack(alignment: .leading, spacing: 12) {
                heading("Voice")
                Toggle("Speak answers on this phone", isOn: speak)
                    .tint(Theme.cyan)
                    .foregroundColor(Theme.white)
                    .disabled(!model.isOnline || !model.live.speech.tts)
                if model.isOnline, !model.live.speech.tts {
                    note("The voice is not installed where the assistant runs, so answers are shown as text.")
                }
                Divider().overlay(Theme.line)
                Toggle("Listen for \"\(model.live.profile.wakePhrase)\"", isOn: wakeWord)
                    .tint(Theme.cyan)
                    .foregroundColor(Theme.white)
                    .disabled(model.isOnline && !model.live.speech.wake)
                if model.isOnline, !model.live.speech.wake {
                    note("The wake word is not installed where the assistant runs. Tap the orb to talk instead.")
                } else {
                    note("While Upgrade is open, this phone keeps its microphone on and sends what it hears to "
                         + "where the assistant runs, which listens for the phrase. It stops when you leave the app.")
                }
            }
        }
    }

    private var speak: Binding<Bool> {
        Binding(get: { model.live.settings.speak }, set: { model.setSpeak($0) })
    }

    private var wakeWord: Binding<Bool> {
        Binding(get: { model.active?.listensForWakeWord ?? false }, set: { model.setWakeWord($0) })
    }

    // MARK: Safety

    private var safety: some View {
        Card {
            VStack(alignment: .leading, spacing: 12) {
                heading("Safety")
                Toggle("Ask before risky actions", isOn: confirmations)
                    .tint(Theme.cyan)
                    .foregroundColor(Theme.white)
                    .disabled(!model.isOnline)
                note("Deleting, sending, paying and the like wait for your yes. This is one setting for the "
                     + "assistant everywhere, not only on this phone.")
            }
        }
    }

    private var confirmations: Binding<Bool> {
        Binding(get: { model.live.settings.confirmations }, set: { model.setConfirmations($0) })
    }

    // MARK: The connection

    private var connection: some View {
        Card {
            VStack(alignment: .leading, spacing: 12) {
                heading("Connection")
                if let active = model.active {
                    row("Name", active.name)
                    row(active.kind == .paired ? "Paired with" : "Signed in at", Address.host(of: place(of: active)))
                    if active.kind == .hosted, let email = active.email, !email.isEmpty {
                        row("As", email)
                    }
                    if model.isOnline {
                        row("Computer control",
                            model.live.computer.connected ? computerName : "No computer connected")
                        if let brain = model.live.model {
                            row("Model", brain.name)
                        }
                    }

                    if active.kind == .paired {
                        Divider().overlay(Theme.line)
                        if showAddress {
                            TextField("New address, like 192.168.1.20:8443", text: $address)
                                .keyboardType(.URL)
                                .textInputAutocapitalization(.never)
                                .autocorrectionDisabled(true)
                                .fieldStyle()
                            if addressRefused {
                                Text("That does not look like an address.")
                                    .font(.footnote)
                                    .foregroundColor(Theme.danger)
                            }
                            Button("Use this address") {
                                if model.changeAddress(to: address) {
                                    dismiss()
                                } else {
                                    addressRefused = true
                                }
                            }
                            .buttonStyle(OutlineButtonStyle())
                            .disabled(address.isEmpty)
                            .opacity(address.isEmpty ? 0.4 : 1)
                            note("The pairing stays: only the place to look for the computer changes.")
                        } else {
                            Button("The computer's address changed") {
                                showAddress = true
                            }
                            .buttonStyle(OutlineButtonStyle())
                        }
                    }

                    Divider().overlay(Theme.line)
                    Button("Switch to another connection") {
                        model.leave()
                        dismiss()
                    }
                    .buttonStyle(OutlineButtonStyle())
                    Button(forgetLabel) {
                        askForget = true
                    }
                    .buttonStyle(OutlineButtonStyle(tint: Theme.danger))
                    if active.kind == .paired {
                        note("To take this phone off the computer's list as well, open Upgrade there, choose "
                             + "\"Pair a phone\" and remove it.")
                    }
                }
            }
        }
    }

    private func place(of connection: SavedConnection) -> String {
        connection.lastGoodAddress ?? connection.addresses.first ?? ""
    }

    private var computerName: String {
        let name = model.live.computer.name
        return name.isEmpty ? "Connected" : name
    }

    private var forgetLabel: String {
        model.active?.kind == .hosted ? "Sign out" : "Unpair this phone"
    }

    private var forgetQuestion: String {
        model.active?.kind == .hosted
            ? "Sign out of this Upgrade?"
            : "Unpair this phone? To use it again you will scan a new code."
    }

    private var version: String {
        let number = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String
        return number.map { "Upgrade for iPhone \($0)" } ?? "Upgrade for iPhone"
    }

    // MARK: Small pieces

    private func heading(_ text: String) -> some View {
        Text(text)
            .font(.headline)
            .foregroundColor(Theme.white)
    }

    private func label(_ text: String) -> some View {
        Text(text)
            .font(.footnote.weight(.medium))
            .foregroundColor(Theme.mist)
    }

    private func note(_ text: String) -> some View {
        Text(text)
            .font(.footnote)
            .foregroundColor(Theme.mist)
            .fixedSize(horizontal: false, vertical: true)
    }

    private func row(_ name: String, _ value: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Text(name)
                .font(.subheadline)
                .foregroundColor(Theme.mist)
            Spacer(minLength: 8)
            Text(value)
                .font(.subheadline.weight(.medium))
                .foregroundColor(Theme.white)
                .multilineTextAlignment(.trailing)
                .lineLimit(2)
        }
    }
}
#endif
