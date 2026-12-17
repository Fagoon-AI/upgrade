#if canImport(UIKit)
import SwiftUI
import UpgradeKit

/// The first screen: pair with a computer, or sign in to a hosted Upgrade.
struct ConnectView: View {
    @EnvironmentObject private var model: AppModel

    @State private var showScanner = false
    @State private var showByHand = false
    @State private var showSignIn = false
    @State private var removing: SavedConnection?

    var body: some View {
        ZStack {
            Backdrop()
            ScrollView {
                VStack(spacing: 18) {
                    OrbView(mood: .standby, meter: model.meter)
                        .frame(width: 190, height: 190)
                        .padding(.top, 12)

                    VStack(spacing: 6) {
                        Text("UPGRADE")
                            .font(.system(size: 22, weight: .semibold, design: .monospaced))
                            .kerning(8)
                            .foregroundColor(Theme.white)
                        Text("Your assistant, wherever you are in the house.")
                            .font(.system(size: 15, weight: .regular, design: .rounded))
                            .foregroundColor(Theme.mist)
                            .multilineTextAlignment(.center)
                    }

                    status

                    if !model.connections.isEmpty {
                        saved
                    }

                    Card {
                        VStack(alignment: .leading, spacing: 12) {
                            Label("Pair with your computer", systemImage: "desktopcomputer")
                                .font(.headline)
                                .foregroundColor(Theme.white)
                            Text("On your computer, open Upgrade, go to Live and choose Pair a phone. "
                                 + "Then scan the code it shows. The phone and the computer have to be on the same Wi-Fi.")
                                .font(.subheadline)
                                .foregroundColor(Theme.mist)
                                .fixedSize(horizontal: false, vertical: true)
                            Button {
                                showScanner = true
                            } label: {
                                Label("Scan the code", systemImage: "qrcode.viewfinder")
                            }
                            .buttonStyle(AccentButtonStyle())
                            Button("Type it in instead") {
                                showByHand = true
                            }
                            .buttonStyle(OutlineButtonStyle())
                        }
                    }

                    Card {
                        VStack(alignment: .leading, spacing: 12) {
                            Label("Use an Upgrade on the internet", systemImage: "globe")
                                .font(.headline)
                                .foregroundColor(Theme.white)
                            Text("If your Upgrade runs on a server with its own address, sign in with your account.")
                                .font(.subheadline)
                                .foregroundColor(Theme.mist)
                                .fixedSize(horizontal: false, vertical: true)
                            Button("Sign in") {
                                showSignIn = true
                            }
                            .buttonStyle(OutlineButtonStyle())
                        }
                    }
                }
                .padding(.horizontal, 20)
                .padding(.bottom, 32)
            }
        }
        .disabled(model.working != nil)
        .sheet(isPresented: $showScanner) {
            ScannerSheet { text in
                showScanner = false
                model.pair(with: text)
            }
        }
        .sheet(isPresented: $showByHand) {
            ByHandSheet { address, code in
                showByHand = false
                model.pairByHand(address: address, code: code)
            }
        }
        .sheet(isPresented: $showSignIn) {
            SignInSheet { address, email, password in
                showSignIn = false
                model.signIn(address: address, email: email, password: password)
            }
        }
        .sheet(item: $model.check) { check in
            FingerprintSheet(check: check)
                .environmentObject(model)
        }
        .confirmationDialog("Remove this connection?", isPresented: removingShown, titleVisibility: .visible) {
            Button("Remove", role: .destructive) {
                if let connection = removing { model.forget(connection) }
                removing = nil
            }
            Button("Cancel", role: .cancel) {
                removing = nil
            }
        } message: {
            Text("The phone forgets how to reach it. You can pair or sign in again at any time.")
        }
    }

    private var removingShown: Binding<Bool> {
        Binding(get: { removing != nil }, set: { shown in
            if !shown { removing = nil }
        })
    }

    /// What is going on with a pairing or sign-in, or what went wrong.
    @ViewBuilder
    private var status: some View {
        if let working = model.working {
            HStack(spacing: 10) {
                ProgressView()
                    .tint(Theme.cyan)
                Text(working)
                    .font(.subheadline)
                    .foregroundColor(Theme.white)
            }
            .padding(.vertical, 4)
        } else if let problem = model.problem {
            Card {
                HStack(alignment: .top, spacing: 10) {
                    Image(systemName: "exclamationmark.triangle.fill")
                        .foregroundColor(Theme.danger)
                    Text(problem)
                        .font(.subheadline)
                        .foregroundColor(Theme.white)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 0)
                    Button {
                        model.problem = nil
                    } label: {
                        Image(systemName: "xmark")
                            .font(.system(size: 12, weight: .bold))
                            .foregroundColor(Theme.mist)
                    }
                    .accessibilityLabel("Dismiss")
                }
            }
        }
    }

    /// The computers and servers this phone already knows.
    private var saved: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("YOUR CONNECTIONS")
                .font(.system(size: 11, weight: .semibold, design: .monospaced))
                .kerning(1.5)
                .foregroundColor(Theme.mist)
            ForEach(model.connections) { connection in
                HStack(spacing: 12) {
                    Button {
                        model.connect(to: connection)
                    } label: {
                        HStack(spacing: 12) {
                            Image(systemName: connection.kind == .paired ? "desktopcomputer" : "globe")
                                .font(.system(size: 17))
                                .foregroundColor(Theme.cyan)
                                .frame(width: 26)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(connection.name)
                                    .font(.system(size: 16, weight: .medium, design: .rounded))
                                    .foregroundColor(Theme.white)
                                    .lineLimit(1)
                                Text(connection.kind == .paired ? "Paired computer" : (connection.email ?? "Signed in"))
                                    .font(.caption)
                                    .foregroundColor(Theme.mist)
                                    .lineLimit(1)
                            }
                            Spacer(minLength: 0)
                        }
                    }
                    Button {
                        removing = connection
                    } label: {
                        Image(systemName: "trash")
                            .font(.system(size: 14))
                            .foregroundColor(Theme.mist)
                            .frame(width: 36, height: 36)
                    }
                    .accessibilityLabel("Remove \(connection.name)")
                }
                .padding(.leading, 14)
                .padding(.trailing, 6)
                .padding(.vertical, 8)
                .background(Theme.panel)
                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(Theme.line, lineWidth: 1))
            }
        }
    }
}

/// Pairing without the camera: the address and the code, typed.
struct ByHandSheet: View {
    let done: (String, String) -> Void

    @Environment(\.dismiss) private var dismiss
    @State private var address = ""
    @State private var code = ""

    var body: some View {
        NavigationStack {
            ZStack {
                Backdrop()
                ScrollView {
                    VStack(alignment: .leading, spacing: 14) {
                        Text("Under the code, the computer shows its address and a six-digit number. Type both here.")
                            .font(.subheadline)
                            .foregroundColor(Theme.mist)
                            .fixedSize(horizontal: false, vertical: true)
                        TextField("Address, like 192.168.1.20:8443", text: $address)
                            .keyboardType(.URL)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled(true)
                            .fieldStyle()
                        TextField("Code", text: $code)
                            .keyboardType(.numberPad)
                            .font(.system(size: 22, weight: .medium, design: .monospaced))
                            .fieldStyle()
                        Button("Find my computer") {
                            done(address, code)
                        }
                        .buttonStyle(AccentButtonStyle())
                        .disabled(address.isEmpty || code.isEmpty)
                        .opacity(address.isEmpty || code.isEmpty ? 0.4 : 1)
                    }
                    .padding(20)
                }
            }
            .navigationTitle("Type it in")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") {
                        dismiss()
                    }
                }
            }
        }
    }
}

/// Before pairing by hand: is this really the user's computer? The code that
/// was scanned answers that by itself; typed, the user compares.
struct FingerprintSheet: View {
    @EnvironmentObject private var model: AppModel
    let check: FingerprintCheck

    private let columns = Array(repeating: GridItem(.flexible(), spacing: 8), count: 4)

    var body: some View {
        NavigationStack {
            ZStack {
                Backdrop()
                ScrollView {
                    VStack(alignment: .leading, spacing: 16) {
                        Text("Something answered at \(Address.host(of: check.address)). To be sure it is your computer, "
                             + "choose \"Typing it in?\" under the code there, and compare it with this:")
                            .font(.subheadline)
                            .foregroundColor(Theme.mist)
                            .fixedSize(horizontal: false, vertical: true)
                        LazyVGrid(columns: columns, spacing: 8) {
                            ForEach(Array(Fingerprint.grouped(check.fingerprint).enumerated()), id: \.offset) { group in
                                Text(group.element)
                                    .font(.system(size: 17, weight: .medium, design: .monospaced))
                                    .foregroundColor(Theme.white)
                                    .frame(maxWidth: .infinity)
                                    .padding(.vertical, 8)
                                    .background(Theme.panel)
                                    .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                            }
                        }
                        Button("They are the same") {
                            model.confirm(check)
                        }
                        .buttonStyle(AccentButtonStyle())
                        Button("They are different") {
                            model.check = nil
                            model.problem = "That was not your computer. Check the address and try again."
                        }
                        .buttonStyle(OutlineButtonStyle(tint: Theme.danger))
                    }
                    .padding(20)
                }
            }
            .navigationTitle("Is this your computer?")
            .navigationBarTitleDisplayMode(.inline)
        }
        .interactiveDismissDisabled(true)
    }
}

/// Signing in to an Upgrade that has its own address on the internet.
struct SignInSheet: View {
    let done: (String, String, String) -> Void

    @Environment(\.dismiss) private var dismiss
    @State private var address = ""
    @State private var email = ""
    @State private var password = ""

    private var incomplete: Bool {
        address.isEmpty || email.isEmpty || password.isEmpty
    }

    var body: some View {
        NavigationStack {
            ZStack {
                Backdrop()
                ScrollView {
                    VStack(alignment: .leading, spacing: 14) {
                        Text("The address has to start with https, so that your password travels safely.")
                            .font(.subheadline)
                            .foregroundColor(Theme.mist)
                            .fixedSize(horizontal: false, vertical: true)
                        TextField("Address, like upgrade.example.com", text: $address)
                            .keyboardType(.URL)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled(true)
                            .fieldStyle()
                        TextField("Email", text: $email)
                            .keyboardType(.emailAddress)
                            .textContentType(.username)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled(true)
                            .fieldStyle()
                        SecureField("Password", text: $password)
                            .textContentType(.password)
                            .fieldStyle()
                        Button("Sign in") {
                            done(address, email, password)
                        }
                        .buttonStyle(AccentButtonStyle())
                        .disabled(incomplete)
                        .opacity(incomplete ? 0.4 : 1)
                    }
                    .padding(20)
                }
            }
            .navigationTitle("Sign in")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") {
                        dismiss()
                    }
                }
            }
        }
    }
}
#endif
