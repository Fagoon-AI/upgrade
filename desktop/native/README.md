# Upgrade native (Rust)

The Live companion as one small Windows program, `upgrade.exe` (about 1 MB,
nothing to install beside it). It is the part of Live that runs on the
computer being controlled: it reads the active window, presses and types,
listens for the talk keys, records the microphone, plays the voice, shows what
the assistant is doing, and asks before a risky action.

It replaces the Python companion in `desktop/companion`, which stays in the
installer as a fallback. The desktop app starts the native one when
`companion\upgrade.exe` is there; set `UPGRADE_COMPANION=python` to use the
Python one instead, or `off` for neither.

## Status

| | |
|---|---|
| Logic (what to show from a window, which keys type a text, the talk keys, the connection, hands-free, the indicator's states) | 100 tests, run on Linux |
| Windows calls (`src/win`) | compiled and linked for Windows against the official bindings; **not yet run on a Windows machine** |

So the first thing to do on a Windows computer is the self-test below.

## Layout

| Path | What |
|---|---|
| `src/client.rs` | The connection to Upgrade (`/api/v1/live/session`), reconnecting, push-to-talk and hands-free |
| `src/screen.rs`, `src/input.rs`, `src/keys.rs`, `src/opening.rs`, `src/hotkey.rs`, `src/audio.rs`, `src/indicator.rs`, `src/confirm.rs` | The decisions, free of Windows calls and tested anywhere |
| `src/desktop.rs` | What the companion needs from a computer, and a pretend one for tests |
| `src/win/desktop.rs` | The real computer: UI Automation and SendInput |
| `src/win/audio.rs` | Microphone and speaker (the wave devices) |
| `src/win/hotkey.rs` | The talk keys and Esc twice (a keyboard hook) |
| `src/win/overlay.rs` | The pill at the bottom of the screen |
| `src/win/confirm.rs` | The Yes/No box before a risky action |
| `src/win/doctor.rs` | The self-test |
| `tests/` | The tests, against a pretend server and a pretend computer |

## Build

On Windows, with Rust installed:

```bash
cargo build --release
```

From Linux (this is what `desktop/build/build.sh` does), with the MinGW
toolchain and the Windows target:

```bash
rustup target add x86_64-pc-windows-gnu
```

```bash
cargo build --release --target x86_64-pc-windows-gnu
```

The program is `target/<target>/release/upgrade.exe`. Run the tests with
`cargo test`; they need no Windows.

## Run

The desktop app starts it and passes the shared secret. To try it by hand:

```bash
upgrade.exe doctor
```

prints PASS or FAIL for each thing it needs: reading the active window,
sending a key, the installed apps, the microphone, the speaker, the talk keys,
the indicator, and (when a secret or a token is set) the connection.

```bash
upgrade.exe companion --server ws://127.0.0.1:8000/api/v1/live/session --token <login token>
```

Settings can also come from the environment: `UPGRADE_LIVE_SECRET`,
`UPGRADE_LIVE_SERVER`, `UPGRADE_LIVE_TOKEN`, `UPGRADE_TALK_KEYS` (default
`ctrl+win`), `UPGRADE_COMPANION_LOG` (`debug`, `info`, `warn`, `error`) and
`UPGRADE_COMPANION_LOG_FILE`.

## Not here yet

The desktop launcher (the tray icon that starts the database, the backend and
the web app) is still `desktop/launcher/upgrade_desktop.py`.

## Credits

The key-name table, the SendInput layout and the unicode typing approach
follow the Python companion, parts of which are adapted from Freefall (MIT);
see `desktop/companion/NOTICE`.
