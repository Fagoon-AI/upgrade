//! Asking before a risky action: a Yes/No box on top of everything.
//!
//! The same question is shown in the web app; whichever is answered first
//! counts, and the box is closed when it is no longer needed.

use std::collections::HashMap;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use windows::core::PCWSTR;
use windows::Win32::Foundation::{LPARAM, WPARAM};
use windows::Win32::UI::WindowsAndMessaging::{
    FindWindowW, GetForegroundWindow, MessageBoxW, PostMessageW, SetForegroundWindow, IDNO, IDYES, MB_DEFBUTTON2,
    MB_ICONWARNING, MB_SETFOREGROUND, MB_TOPMOST, MB_YESNO, WM_COMMAND,
};

use super::system::wide;
use crate::confirm::{question, Answer, Confirm, TITLE};
use crate::logging as log;

/// A question left open this long counts as "no" (the server stops waiting at 60 seconds).
const TIMEOUT: Duration = Duration::from_secs(60);

/// One open box: its window title (which is how it is found again) and
/// whether it was closed from here rather than answered.
struct Open {
    title: String,
    dismissed: Arc<AtomicBool>,
}

#[derive(Default)]
pub struct MessageBoxConfirm {
    open: Arc<Mutex<HashMap<String, Open>>>,
}

impl MessageBoxConfirm {
    pub fn new() -> Self {
        Self::default()
    }
}

/// Close a box as if "No" was pressed, without reporting an answer.
fn close(title: &str, dismissed: &AtomicBool) {
    dismissed.store(true, Ordering::SeqCst);
    let title = wide(title);
    unsafe {
        if let Ok(window) = FindWindowW(None, PCWSTR(title.as_ptr())) {
            if !window.0.is_null() {
                let _ = PostMessageW(Some(window), WM_COMMAND, WPARAM(IDNO.0 as usize), LPARAM(0));
            }
        }
    }
}

impl Confirm for MessageBoxConfirm {
    fn ask(&mut self, id: &str, command: &str, reason: &str, on_answer: Answer) {
        let id = id.to_string();
        let title = format!("{TITLE} ({id})");
        let dismissed = Arc::new(AtomicBool::new(false));
        if let Ok(mut open) = self.open.lock() {
            open.insert(id.clone(), Open { title: title.clone(), dismissed: dismissed.clone() });
        }
        let (text, open) = (question(command, reason), self.open.clone());
        let spawned = thread::Builder::new().name("confirm-box".into()).spawn(move || {
            let (answered, flag, timer_title) = (Arc::new(AtomicBool::new(false)), dismissed.clone(), title.clone());
            let finished = answered.clone();
            let _ = thread::Builder::new().name("confirm-timeout".into()).spawn(move || {
                thread::sleep(TIMEOUT);
                if !finished.load(Ordering::SeqCst) {
                    close(&timer_title, &flag);
                }
            });
            let (text, caption) = (wide(&text), wide(&title));
            let answer = unsafe {
                let previous = GetForegroundWindow();
                let answer = MessageBoxW(
                    None,
                    PCWSTR(text.as_ptr()),
                    PCWSTR(caption.as_ptr()),
                    MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2 | MB_SETFOREGROUND | MB_TOPMOST,
                );
                if !previous.0.is_null() {
                    // Give the keyboard back to the window the action is for.
                    let _ = SetForegroundWindow(previous);
                }
                answer
            };
            answered.store(true, Ordering::SeqCst);
            if let Ok(mut open) = open.lock() {
                open.remove(&id);
            }
            if !dismissed.load(Ordering::SeqCst) {
                on_answer(id, answer == IDYES);
            }
        });
        if let Err(e) = spawned {
            log::warn("companion.confirm", &format!("could not show the confirmation box: {e}"));
        }
    }

    fn dismiss(&mut self, id: Option<&str>) {
        let Ok(open) = self.open.lock() else { return };
        for (key, state) in open.iter() {
            if id.is_none() || id == Some(key.as_str()) {
                close(&state.title, &state.dismissed);
            }
        }
    }
}
