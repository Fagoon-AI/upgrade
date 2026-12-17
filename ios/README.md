# Upgrade for iPhone

Your Upgrade assistant on your phone. You talk to it or type, it answers, and
what it does on your computer shows up step by step. The phone holds no AI of
its own: it is a remote for the assistant that runs on your computer (or on an
Upgrade server), so everything the assistant can do there, it can do from here.

- **Tap the orb** to talk hands-free, or **hold it** while you speak.
- **Type** a request instead, at the bottom.
- Risky actions (deleting, sending, paying) wait for your **Allow** or **Don't allow**.
- Optional: keep listening for "Hey *name*" while the app is open.

## Where this stands

Read this first, so nothing surprises you.

| Part | Checked how |
| --- | --- |
| Shared logic (`Sources/UpgradeKit`): the Live protocol, session state, pairing links, audio helpers | 97 unit tests, run on Linux |
| The computer's side of pairing (in the Upgrade backend) | Unit tests, plus a simulated phone against a running Upgrade |
| The app itself (`Sources/Upgrade`): screens, microphone, speaker, camera, Keychain | Type-checked on Linux against stand-ins for Apple's frameworks (see below). **Never built with Apple's SDK and never run on a phone.** |

So the first `xtool dev` may stop on compile errors where Apple's real
frameworks differ from the stand-ins, and the first run on a phone may show
problems that only real hardware shows. Both are expected at this stage.

## What you need

- An iPhone with iOS 16 or later, and its USB cable.
- A computer with Linux, Windows (through WSL 2) or macOS.
- An Apple ID. A free one works; with a free one, Apple makes an installed app
  stop opening after 7 days, and you install it again the same way.
- Upgrade 2.2.0 or later running on your computer, and the phone on the same
  Wi-Fi network.

## 1. Set up xtool (once)

[xtool](https://xtool.sh) builds iPhone apps and installs them without Xcode's
window. Follow its own guide, which is kept up to date:
<https://xtool.sh/documentation/xtooldocs/installation-linux> (Linux and
Windows) or <https://xtool.sh/documentation/xtooldocs/installation-macos>.

In short, on Linux or WSL:

1. Install the Swift toolchain version the guide names, and `usbmuxd`.
2. Download `Xcode.xip` from Apple in a browser (the guide names the version).
   It is a large download and needs your Apple ID.
3. Download the `xtool` AppImage and put it on your `PATH`.
4. Run the setup. It asks for your Apple ID and for the path to `Xcode.xip`:

   ```bash
   xtool setup
   ```

On Windows the phone's USB connection also has to be passed into WSL; the
guide explains how (usbipd).

## 2. Build and install

Connect the phone by USB, unlock it, and from this folder run:

```bash
xtool dev
```

The first time, the phone asks a few things:

1. **Trust This Computer?** Tap Trust and enter your passcode. If xtool stopped
   with an error meanwhile, run `xtool dev` again.
2. **Developer Mode.** If xtool says it is off: Settings > Privacy & Security >
   Developer Mode, turn it on, and restart the phone when asked.
3. **Trust the developer.** Settings > General > VPN & Device Management > your
   Apple ID > Trust.

After that, Upgrade is on the home screen. `xtool dev` again rebuilds and
reinstalls it.

## 3. Pair it with your computer

1. On the computer, open Upgrade, go to **Live**, and choose **Pair a phone**.
   A code appears. It is good for five minutes and works once.
2. The first time, Windows asks whether Upgrade may accept connections. Allow
   it on private networks; otherwise the phone cannot reach the computer.
3. On the phone, open Upgrade, choose **Scan the code**, and point the camera
   at the screen. (The iPhone's own Camera app works too.)

No camera? Choose **Type it in instead** and enter the address and the six
digits shown under the code. The phone then shows a row of letters and digits;
check that it matches the one on the computer under "Typing it in?" before you
confirm. That is how you know it is your computer answering.

To remove a phone later: the same **Pair a phone** dialog lists paired phones,
each with a Remove button.

### An Upgrade on the internet

If your Upgrade runs on a server with a proper `https://` address, choose
**Use an Upgrade on the internet** and sign in with that address, your email
and your password. There is no pairing in that case.

## How the connection is protected

- The phone talks to a separate port on your computer (8443 unless you set
  `UPGRADE_PHONE_PORT`), which only opens after you pair a phone. That port
  answers two things: redeeming a pairing code, and the assistant's session.
  The rest of Upgrade is not reachable through it.
- The computer makes its own certificate. The pairing code carries the
  certificate's fingerprint, and the phone refuses any computer that shows a
  different one, so nobody else on the Wi-Fi can pose as your computer.
- The phone gets its own key at pairing and keeps it in the iPhone's Keychain.
  The computer stores only a hash of it. Removing the phone on the computer
  makes the key useless.

## If something does not work

- **The phone cannot find the computer.** Same Wi-Fi? Is a VPN on, on either
  side? Did Windows get permission in its firewall (step 2 above)? Some guest
  and office networks keep devices from seeing each other.
- **It worked yesterday.** The computer may have a new address on the network.
  In the app: Settings > The computer's address changed. The pairing stays.
- **"Your computer no longer knows this phone."** It was removed on the
  computer, or the computer's Upgrade data was reset. Pair again.
- **No voice.** The microphone permission is in Settings > Upgrade on the
  phone. Speech also has to be installed where the assistant runs; the app says
  so when it is not, and typing still works.

## Checking the code without a Mac

Both checks need only a Swift toolchain for Linux.

The shared logic has unit tests:

```bash
swift test
```

The whole app can be type-checked against small stand-ins for SwiftUI, UIKit,
AVFoundation, Security and CryptoKit:

```bash
Tools/linux-check/check.sh
```

That catches misspelt names, wrong types and missing cases across all the
app's files. It cannot catch a place where a stand-in differs from Apple's real
framework: only `xtool dev` (or Xcode) can. When you use something from an
Apple framework that the stand-ins do not have yet, add it to
`Tools/linux-check/Stubs`.

## How the project is laid out

| Path | What it is |
| --- | --- |
| `Package.swift`, `xtool.yml`, `Info.plist` | The project: a Swift package that xtool turns into an app |
| `Sources/UpgradeKit` | Everything that needs no Apple framework; builds and is tested on Linux |
| `Sources/Upgrade` | The app: screens, audio, camera, connection |
| `Resources/AppIcon.png` | The icon |
| `Tests/UpgradeKitTests` | Unit tests for `UpgradeKit` |
| `Tools/linux-check` | The type-check described above |
