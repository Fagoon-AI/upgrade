#if canImport(UIKit)
import AVFoundation
import SwiftUI
import UIKit

/// The camera, looking for the pairing code on the computer's screen.
struct ScannerSheet: View {
    /// Called once, with what the code held.
    let found: (String) -> Void

    private enum Access {
        case asking, allowed, refused
    }

    @Environment(\.dismiss) private var dismiss
    @State private var access = Access.asking

    var body: some View {
        NavigationStack {
            ZStack {
                Color.black.ignoresSafeArea()
                switch access {
                case .asking:
                    ProgressView()
                        .tint(Theme.cyan)
                case .allowed:
                    CameraView(found: found)
                        .ignoresSafeArea(edges: .bottom)
                    RoundedRectangle(cornerRadius: 24, style: .continuous)
                        .stroke(Theme.accent, lineWidth: 3)
                        .frame(width: 240, height: 240)
                    VStack {
                        Spacer()
                        Text("Point the camera at the code on your computer")
                            .font(.subheadline.weight(.medium))
                            .foregroundColor(Theme.white)
                            .padding(.horizontal, 16)
                            .padding(.vertical, 10)
                            .background(Color.black.opacity(0.6))
                            .clipShape(Capsule())
                            .padding(.bottom, 36)
                    }
                case .refused:
                    VStack(spacing: 14) {
                        Image(systemName: "camera.fill")
                            .font(.system(size: 34))
                            .foregroundColor(Theme.mist)
                        Text("Upgrade is not allowed to use the camera.")
                            .font(.headline)
                            .foregroundColor(Theme.white)
                        Text("Turn it on in Settings, or go back and type the code in.")
                            .font(.subheadline)
                            .foregroundColor(Theme.mist)
                            .multilineTextAlignment(.center)
                        Button("Open Settings") {
                            if let url = URL(string: UIApplication.openSettingsURLString) {
                                UIApplication.shared.open(url)
                            }
                        }
                        .buttonStyle(OutlineButtonStyle())
                        .frame(maxWidth: 220)
                    }
                    .padding(32)
                }
            }
            .navigationTitle("Scan the code")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") {
                        dismiss()
                    }
                }
            }
            .onAppear(perform: ask)
        }
    }

    private func ask() {
        switch AVCaptureDevice.authorizationStatus(for: .video) {
        case .authorized:
            access = .allowed
        case .notDetermined:
            AVCaptureDevice.requestAccess(for: .video) { granted in
                DispatchQueue.main.async {
                    access = granted ? .allowed : .refused
                }
            }
        default:
            access = .refused
        }
    }
}

/// The camera picture, in SwiftUI.
struct CameraView: UIViewControllerRepresentable {
    let found: (String) -> Void

    func makeUIViewController(context: Context) -> CameraController {
        let controller = CameraController()
        controller.found = found
        return controller
    }

    func updateUIViewController(_ controller: CameraController, context: Context) {
        controller.found = found
    }
}

/// Runs the camera and reports the first QR code it reads.
final class CameraController: UIViewController, AVCaptureMetadataOutputObjectsDelegate {
    var found: ((String) -> Void)?

    private let session = AVCaptureSession()
    private let work = DispatchQueue(label: "ai.fagoon.upgrade.camera")
    private var preview: AVCaptureVideoPreviewLayer?
    private var reported = false

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .black
        guard let camera = AVCaptureDevice.default(for: .video),
              let input = try? AVCaptureDeviceInput(device: camera),
              session.canAddInput(input) else { return }
        session.addInput(input)
        let output = AVCaptureMetadataOutput()
        guard session.canAddOutput(output) else { return }
        session.addOutput(output)
        output.setMetadataObjectsDelegate(self, queue: DispatchQueue.main)
        // The types are known only once the output is on the session.
        if output.availableMetadataObjectTypes.contains(.qr) {
            output.metadataObjectTypes = [.qr]
        }
        let layer = AVCaptureVideoPreviewLayer(session: session)
        layer.videoGravity = .resizeAspectFill
        layer.frame = view.bounds
        view.layer.addSublayer(layer)
        preview = layer
    }

    override func viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        preview?.frame = view.bounds
    }

    override func viewWillAppear(_ animated: Bool) {
        super.viewWillAppear(animated)
        reported = false
        let session = self.session
        // Starting the camera blocks: not on the main thread.
        work.async {
            if !session.isRunning { session.startRunning() }
        }
    }

    override func viewWillDisappear(_ animated: Bool) {
        super.viewWillDisappear(animated)
        let session = self.session
        work.async {
            if session.isRunning { session.stopRunning() }
        }
    }

    func metadataOutput(_ output: AVCaptureMetadataOutput, didOutput metadataObjects: [AVMetadataObject],
                        from connection: AVCaptureConnection) {
        guard !reported else { return }
        for object in metadataObjects {
            guard let code = object as? AVMetadataMachineReadableCodeObject, code.type == .qr,
                  let text = code.stringValue, !text.isEmpty else { continue }
            reported = true
            UINotificationFeedbackGenerator().notificationOccurred(.success)
            found?(text)
            return
        }
    }
}
#endif
