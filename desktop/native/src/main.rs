//! Upgrade's native Windows program: the Live companion.
//!
//!     upgrade companion [--server ws://...] [--token T] [--talk-keys ctrl+win]
//!                       [--no-voice] [--log-level info] [--log-file PATH]
//!     upgrade doctor    check that everything works on this computer
//!
//! The desktop app starts `upgrade companion` and hands it the shared secret
//! in UPGRADE_LIVE_SECRET. Settings can also come from the environment:
//! UPGRADE_LIVE_SERVER, UPGRADE_LIVE_TOKEN, UPGRADE_TALK_KEYS,
//! UPGRADE_COMPANION_LOG (the level) and UPGRADE_COMPANION_LOG_FILE.

fn main() {
    std::process::exit(app::run());
}

/// What the command line asked for.
#[derive(Debug, Default, PartialEq, Eq)]
#[cfg_attr(not(windows), allow(dead_code))]
struct Args {
    command: String,
    server: Option<String>,
    token: Option<String>,
    talk_keys: Option<String>,
    log_level: Option<String>,
    log_file: Option<String>,
    no_voice: bool,
    help: bool,
}

const USAGE: &str = "usage: upgrade [companion|doctor] [--server ws://...] [--token T] [--talk-keys ctrl+win] \
[--no-voice] [--log-level debug|info|warn|error] [--log-file PATH]";

#[cfg_attr(not(windows), allow(dead_code))]
fn parse(args: impl IntoIterator<Item = String>) -> Result<Args, String> {
    let mut parsed = Args { command: "companion".into(), ..Args::default() };
    let mut args = args.into_iter();
    while let Some(arg) = args.next() {
        // Both "--name value" and "--name=value".
        let (name, mut inline) = match arg.split_once('=') {
            Some((name, value)) if name.starts_with("--") => (name.to_string(), Some(value.to_string())),
            _ => (arg.clone(), None),
        };
        let mut value = |what: &str| inline.take().or_else(|| args.next()).ok_or_else(|| format!("{what} needs a value"));
        match name.as_str() {
            "companion" | "run" => parsed.command = "companion".into(),
            "doctor" => parsed.command = "doctor".into(),
            "--server" => parsed.server = Some(value("--server")?),
            "--token" => parsed.token = Some(value("--token")?),
            "--talk-keys" => parsed.talk_keys = Some(value("--talk-keys")?),
            "--log-level" => parsed.log_level = Some(value("--log-level")?),
            "--log-file" => parsed.log_file = Some(value("--log-file")?),
            "--no-voice" => parsed.no_voice = true,
            "-h" | "--help" | "help" => parsed.help = true,
            other => return Err(format!("unknown argument: {other}")),
        }
    }
    Ok(parsed)
}

#[cfg(not(windows))]
mod app {
    pub fn run() -> i32 {
        eprintln!("This program controls Windows; this computer runs {}.\n{}", std::env::consts::OS, super::USAGE);
        1
    }
}

#[cfg(windows)]
mod app {
    use std::path::Path;
    use std::sync::{Arc, OnceLock};

    use upgrade_native::audio::{DeviceMicrophone, DeviceSpeaker};
    use upgrade_native::client::{Companion, Handle, Options};
    use upgrade_native::hotkey::DEFAULT_TALK_KEYS;
    use upgrade_native::logging as log;
    use upgrade_native::protocol::DEFAULT_SERVER;
    use upgrade_native::win::audio::{WaveIn, WaveOut};
    use upgrade_native::win::confirm::MessageBoxConfirm;
    use upgrade_native::win::desktop::WindowsDesktop;
    use upgrade_native::win::doctor;
    use upgrade_native::win::hotkey::KeyboardHook;
    use upgrade_native::win::overlay::Overlay;
    use windows::core::BOOL;
    use windows::Win32::System::Console::SetConsoleCtrlHandler;

    const LOG: &str = "companion";

    /// The running companion, for Ctrl+C.
    static RUNNING: OnceLock<Handle> = OnceLock::new();

    fn env(name: &str) -> Option<String> {
        std::env::var(name).ok().filter(|value| !value.trim().is_empty())
    }

    unsafe extern "system" fn on_console_close(_kind: u32) -> BOOL {
        if let Some(handle) = RUNNING.get() {
            handle.close();
        }
        BOOL(1)
    }

    pub fn run() -> i32 {
        let args = match super::parse(std::env::args().skip(1)) {
            Ok(args) => args,
            Err(problem) => {
                eprintln!("{problem}\n{}", super::USAGE);
                return 2;
            }
        };
        if args.help {
            println!("{}", super::USAGE);
            return 0;
        }
        if let Some(level) = args.log_level.or_else(|| env("UPGRADE_COMPANION_LOG")).and_then(|name| log::Level::parse(&name)) {
            log::set_level(level);
        }
        if let Some(file) = args.log_file.or_else(|| env("UPGRADE_COMPANION_LOG_FILE")) {
            if let Err(e) = log::to_file(Path::new(&file)) {
                eprintln!("could not write the log to {file}: {e}");
            }
        }
        let secret = env("UPGRADE_LIVE_SECRET");
        let token = args.token.or_else(|| env("UPGRADE_LIVE_TOKEN"));
        let server = args.server.or_else(|| env("UPGRADE_LIVE_SERVER")).unwrap_or_else(|| DEFAULT_SERVER.to_string());
        let talk_keys = args.talk_keys.or_else(|| env("UPGRADE_TALK_KEYS")).unwrap_or_else(|| DEFAULT_TALK_KEYS.to_string());
        let signed_in = secret.is_some() || token.is_some();
        let options = Options { server, secret, token, name: env("UPGRADE_COMPUTER_NAME") };

        if args.command == "doctor" {
            let failed = doctor::run(signed_in.then_some(&options), &talk_keys);
            return if failed == 0 { 0 } else { 1 };
        }
        if !signed_in {
            eprintln!("No credentials: set UPGRADE_LIVE_SECRET (the desktop app does) or pass --token.");
            return 2;
        }

        let mut companion = Companion::new(options, Box::new(WindowsDesktop::new())).confirm(Box::new(MessageBoxConfirm::new()));
        if !args.no_voice {
            companion = companion
                .microphone(Box::new(DeviceMicrophone::new(Box::new(WaveIn))))
                .speaker(Box::new(DeviceSpeaker::new(Arc::new(WaveOut))));
        }
        match Overlay::start() {
            Ok(overlay) => companion = companion.display(Box::new(overlay)),
            Err(problem) => log::warn(LOG, &format!("no indicator on the screen: {problem}")),
        }
        // The talk keys work as long as this is alive.
        let _hook = if args.no_voice {
            None
        } else {
            match KeyboardHook::start(companion.handle(), &talk_keys) {
                Ok(hook) => {
                    log::info(LOG, &format!("hold {talk_keys} to talk, press Esc twice to stop"));
                    Some(hook)
                }
                Err(problem) => {
                    log::warn(LOG, &format!("the talk keys are off: {problem}"));
                    None
                }
            }
        };
        let _ = RUNNING.set(companion.handle());
        unsafe {
            let _ = SetConsoleCtrlHandler(Some(on_console_close), true);
        }
        companion.run();
        0
    }
}

#[cfg(test)]
mod tests {
    use super::{parse, Args};

    fn args(line: &str) -> Result<Args, String> {
        parse(line.split_whitespace().map(str::to_string))
    }

    #[test]
    fn the_companion_runs_by_default() {
        assert_eq!(args("").unwrap().command, "companion");
        assert_eq!(args("run").unwrap().command, "companion");
        assert_eq!(args("doctor").unwrap().command, "doctor");
    }

    #[test]
    fn options_take_their_value_either_way() {
        let parsed = args("companion --server ws://host:8000/x --talk-keys=ctrl+alt --no-voice --log-level debug").unwrap();
        assert_eq!(parsed.server.as_deref(), Some("ws://host:8000/x"));
        assert_eq!(parsed.talk_keys.as_deref(), Some("ctrl+alt"));
        assert_eq!(parsed.log_level.as_deref(), Some("debug"));
        assert!(parsed.no_voice);
    }

    #[test]
    fn mistakes_are_named() {
        assert_eq!(args("--server").unwrap_err(), "--server needs a value");
        assert_eq!(args("--fly").unwrap_err(), "unknown argument: --fly");
        assert!(args("--help").unwrap().help);
    }
}
