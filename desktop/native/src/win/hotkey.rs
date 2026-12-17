//! The talk keys and Esc twice, from a low-level keyboard hook.
//!
//! The hook lives on its own thread with a message loop. Which key presses
//! count is decided by `crate::hotkey::TalkKeys`; this file feeds it.

use std::cell::RefCell;
use std::sync::mpsc;
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use windows::Win32::Foundation::{HINSTANCE, LPARAM, LRESULT, WPARAM};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::System::Threading::GetCurrentThreadId;
use windows::Win32::UI::Input::KeyboardAndMouse::GetAsyncKeyState;
use windows::Win32::UI::WindowsAndMessaging::{
    CallNextHookEx, GetMessageW, PostThreadMessageW, SetWindowsHookExW, UnhookWindowsHookEx, HC_ACTION, KBDLLHOOKSTRUCT,
    LLKHF_INJECTED, MSG, WH_KEYBOARD_LL, WM_KEYDOWN, WM_KEYUP, WM_QUIT, WM_SYSKEYDOWN, WM_SYSKEYUP,
};

use super::input;
use crate::client::Handle;
use crate::hotkey::{Hotkey, TalkKeys};
use crate::input::OUR_TAG;
use crate::keys::VK_UNASSIGNED;
use crate::logging as log;

struct State {
    logic: TalkKeys,
    handle: Handle,
    started: Instant,
}

thread_local! {
    // Windows calls the hook on the thread that installed it, so its state can live here.
    static STATE: RefCell<Option<State>> = const { RefCell::new(None) };
}

/// The installed hook. Dropping it removes the hook.
pub struct KeyboardHook {
    thread_id: u32,
    thread: Option<JoinHandle<()>>,
}

impl KeyboardHook {
    /// Install the hook. An error says why Windows refused.
    pub fn start(handle: Handle, talk_keys: &str) -> Result<KeyboardHook, String> {
        let logic = TalkKeys::new(talk_keys).map_err(|e| e.to_string())?;
        let (ready, installed) = mpsc::channel();
        let thread = thread::Builder::new()
            .name("keyboard-hook".into())
            .spawn(move || unsafe {
                STATE.with(|state| *state.borrow_mut() = Some(State { logic, handle, started: Instant::now() }));
                let module = GetModuleHandleW(None).map(|module| HINSTANCE(module.0)).ok();
                let hook = match SetWindowsHookExW(WH_KEYBOARD_LL, Some(callback), module, 0) {
                    Ok(hook) => hook,
                    Err(e) => {
                        let _ = ready.send(Err(format!("Windows refused the keyboard hook: {}", e.message())));
                        return;
                    }
                };
                let _ = ready.send(Ok(GetCurrentThreadId()));
                let mut message = MSG::default();
                // The hook is called from inside GetMessageW.
                while GetMessageW(&mut message, None, 0, 0).0 > 0 {}
                let _ = UnhookWindowsHookEx(hook);
                STATE.with(|state| *state.borrow_mut() = None);
            })
            .map_err(|e| format!("could not start the keyboard thread: {e}"))?;
        match installed.recv_timeout(Duration::from_secs(5)) {
            Ok(Ok(thread_id)) => Ok(KeyboardHook { thread_id, thread: Some(thread) }),
            Ok(Err(problem)) => Err(problem),
            Err(_) => Err("the keyboard hook did not start".into()),
        }
    }

    pub fn stop(&mut self) {
        if let Some(thread) = self.thread.take() {
            unsafe {
                let _ = PostThreadMessageW(self.thread_id, WM_QUIT, WPARAM(0), LPARAM(0));
            }
            let _ = thread.join();
        }
    }
}

impl Drop for KeyboardHook {
    fn drop(&mut self) {
        self.stop();
    }
}

/// Called by Windows for every key, before any program sees it. It must be
/// quick (Windows drops hooks that take too long): it only updates the talk
/// keys' state and passes what happened to the companion's own thread.
unsafe extern "system" fn callback(code: i32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    if code == HC_ACTION as i32 && lparam.0 != 0 {
        let info = &*(lparam.0 as *const KBDLLHOOKSTRUCT);
        let message = wparam.0 as u32;
        let is_down = message == WM_KEYDOWN || message == WM_SYSKEYDOWN;
        if is_down || message == WM_KEYUP || message == WM_SYSKEYUP {
            let injected = info.flags.0 & LLKHF_INJECTED.0 != 0 || info.dwExtraInfo == OUR_TAG;
            let vk = info.vkCode as u16;
            STATE.with(|state| {
                // try_borrow: never panic inside a callback Windows called.
                let Ok(mut slot) = state.try_borrow_mut() else { return };
                let Some(state) = slot.as_mut() else { return };
                on_key(state, vk, is_down, injected);
            });
        }
    }
    CallNextHookEx(None, code, wparam, lparam)
}

fn on_key(state: &mut State, vk: u16, is_down: bool, injected: bool) {
    if is_down && !injected && state.logic.down.iter().any(|held| *held != vk) {
        // A key-up can be lost (the lock screen, a window running as
        // administrator): drop the keys that are no longer really held.
        let held = |key: u16| key == vk || (unsafe { GetAsyncKeyState(key as i32) } as u16 & 0x8000) != 0;
        if let Some(ended) = state.logic.sync(&held) {
            state.handle.hotkey(ended);
        }
    }
    let now = state.started.elapsed().as_secs_f64();
    if let Some(event) = state.logic.on_key(vk, is_down, injected, now) {
        if event == Hotkey::TalkStart && state.logic.uses_win {
            mask_win_key();
        }
        state.handle.hotkey(event);
    }
}

/// Holding Ctrl+Win and letting go would open the Start menu. A press of an
/// unassigned key while Win is down makes Windows treat it as a shortcut
/// instead (the usual trick). Sent from another thread, so the hook returns at once.
fn mask_win_key() {
    let _ = thread::Builder::new().name("mask-win".into()).spawn(|| {
        if let Err(problem) = input::tap(VK_UNASSIGNED) {
            log::debug("companion.hotkey", &format!("could not mask the Win key: {problem}"));
        }
    });
}
