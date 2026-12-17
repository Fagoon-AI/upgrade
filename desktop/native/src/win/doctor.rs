//! `upgrade doctor`: check each thing the companion needs on this computer
//! and say what works. Run it on the Windows computer itself.

use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::sleep;
use std::time::{Duration, Instant};

use windows::Win32::UI::Input::KeyboardAndMouse::INPUT;

use super::audio::{WaveIn, WaveOut};
use super::desktop::WindowsDesktop;
use super::{input, overlay::Overlay};
use crate::audio::{peak, DeviceMicrophone, DeviceSpeaker, Microphone, Speaker};
use crate::client::{self, Options};
use crate::desktop::Desktop;
use crate::hotkey::TalkKeys;
use crate::indicator::{Display, Phase, View};
use crate::input::expected_input_size;
use crate::keys::{parse_keys, VK_UNASSIGNED};
use crate::protocol::SAMPLE_RATE;

fn check(name: &str, run: impl FnOnce() -> Result<String, String>) -> bool {
    match run() {
        Ok(detail) if detail.is_empty() => println!("PASS  {name}"),
        Ok(detail) => println!("PASS  {name}: {detail}"),
        Err(problem) => {
            println!("FAIL  {name}: {problem}");
            return false;
        }
    }
    true
}

/// Run every check; the number of the ones that failed.
pub fn run(connection: Option<&Options>, talk_keys: &str) -> usize {
    println!(
        "Upgrade companion doctor (version {}, {}-bit Windows program)",
        env!("CARGO_PKG_VERSION"),
        std::mem::size_of::<usize>() * 8
    );
    let mut results = Vec::new();

    results.push(check("Input layout", || {
        let (size, expected) = (std::mem::size_of::<INPUT>(), expected_input_size());
        if size == expected {
            Ok(format!("{size} bytes"))
        } else {
            Err(format!("INPUT is {size} bytes, Windows expects {expected}"))
        }
    }));

    results.push(check("Key names", || {
        for combo in ["ctrl+s", "alt+f4", "win+d", "ctrl+shift+escape", "volumeup"] {
            parse_keys(combo).map_err(|e| e.to_string())?;
        }
        TalkKeys::new(talk_keys).map(|_| format!("talk keys: {talk_keys}")).map_err(|e| e.to_string())
    }));

    let mut desktop = WindowsDesktop::new();
    results.push(check("Read the active window (UI Automation)", || {
        let started = Instant::now();
        let screen = desktop.observe().map_err(|e| e.to_string())?;
        let took = started.elapsed().as_secs_f64();
        let elements = screen["elements"].as_array().cloned().unwrap_or_default();
        let window = screen["window"].as_str().unwrap_or("");
        if window.is_empty() && elements.is_empty() {
            return Err("no active window could be read".into());
        }
        let names: Vec<String> = elements
            .iter()
            .take(5)
            .map(|e| format!("{} \"{}\"", e["role"].as_str().unwrap_or(""), e["name"].as_str().unwrap_or("")))
            .collect();
        Ok(format!(
            "window \"{window}\" ({}), {} controls in {took:.2} s: {}",
            screen["app"].as_str().unwrap_or(""),
            elements.len(),
            names.join(", ")
        ))
    }));

    results.push(check("Send a key (SendInput)", || {
        input::tap(VK_UNASSIGNED).map(|_| "sent a key that does nothing".to_string())
    }));

    results.push(check("Installed apps", || {
        // Opening by name falls back to the Start menu search, so this is the list it tries first.
        let started = Instant::now();
        while started.elapsed() < Duration::from_secs(40) {
            if let Some(count) = desktop.app_count() {
                return if count > 0 { Ok(format!("{count} apps")) } else { Err("no installed apps were found in the Start menu".into()) };
            }
            sleep(Duration::from_millis(200));
        }
        Err("listing the installed apps took too long".into())
    }));

    results.push(check("Microphone", || {
        let heard: Arc<Mutex<Vec<u8>>> = Arc::new(Mutex::new(Vec::new()));
        let chunks = Arc::new(AtomicUsize::new(0));
        let (sink, count) = (heard.clone(), chunks.clone());
        let mut microphone = DeviceMicrophone::new(Box::new(WaveIn));
        microphone.start(Box::new(move |chunk: Vec<u8>| {
            count.fetch_add(1, Ordering::SeqCst);
            if let Ok(mut all) = sink.lock() {
                all.extend_from_slice(&chunk);
            }
        }))?;
        sleep(Duration::from_millis(700));
        microphone.stop();
        let data = heard.lock().map(|all| all.clone()).unwrap_or_default();
        if data.is_empty() {
            return Err("the microphone opened but gave no sound data".into());
        }
        Ok(format!("{} samples in {} pieces, loudest {} of 32768", data.len() / 2, chunks.load(Ordering::SeqCst), peak(&data)))
    }));

    results.push(check("Speaker", || {
        let mut speaker = DeviceSpeaker::new(Arc::new(WaveOut));
        speaker.begin(SAMPLE_RATE);
        speaker.feed(&vec![0u8; (SAMPLE_RATE as usize / 5) * 2]); // 0.2 s of silence
        speaker.end();
        sleep(Duration::from_millis(600));
        let still = speaker.active();
        speaker.stop();
        if still {
            Err("the silence did not finish playing".into())
        } else {
            Ok("opened and played 0.2 s of silence".into())
        }
    }));

    results.push(check("Talk keys (keyboard hook)", || {
        // A companion that is never run: the hook only needs somewhere to report to.
        let companion = client::Companion::new(Options::default(), Box::new(crate::desktop::FakeDesktop::new()));
        let mut hook = super::hotkey::KeyboardHook::start(companion.handle(), talk_keys)?;
        hook.stop();
        Ok(format!("hold {talk_keys} to talk, Esc twice to stop"))
    }));

    results.push(check("Indicator (the pill on the screen)", || {
        let mut overlay = Overlay::start()?;
        overlay.show(&View { phase: Phase::Listening, caption: "This is the doctor's test".into() });
        sleep(Duration::from_millis(900));
        overlay.show(&View::hidden());
        Ok("shown for a moment at the bottom of the screen".into())
    }));

    if let Some(options) = connection {
        results.push(check(&format!("Connection to {}", options.server), || client::check(options)));
    }

    let failed = results.iter().filter(|ok| !**ok).count();
    if failed == 0 {
        println!("All checks passed.");
    } else {
        println!("{failed} check(s) failed.");
    }
    failed
}
