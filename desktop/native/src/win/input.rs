//! Keys, text, clicks and wheel turns, through SendInput.
//!
//! Which events make up a text or a shortcut is decided in `crate::input` and
//! `crate::keys`; this file hands them to Windows. Every event carries
//! `OUR_TAG`, so the keyboard hook can tell our typing from the user's.

use std::thread::sleep;
use std::time::Duration;

use windows::Win32::UI::Input::KeyboardAndMouse::{
    MapVirtualKeyW, SendInput, INPUT, INPUT_0, INPUT_KEYBOARD, INPUT_MOUSE, KEYBDINPUT, KEYBD_EVENT_FLAGS, MAPVK_VK_TO_VSC,
    MOUSEINPUT, MOUSE_EVENT_FLAGS, VIRTUAL_KEY,
};
use windows::Win32::UI::WindowsAndMessaging::{
    GetSystemMetrics, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN, SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN,
};

use crate::input::{
    mouse_input, normalize_absolute, text_inputs, vk_input, InputEvent, MOUSEEVENTF_ABSOLUTE, MOUSEEVENTF_LEFTDOWN,
    MOUSEEVENTF_LEFTUP, MOUSEEVENTF_MOVE, MOUSEEVENTF_VIRTUALDESK, MOUSEEVENTF_WHEEL, OUR_TAG, TEXT_BATCH, WHEEL_DELTA,
};
use crate::keys::Chord;

fn native(event: &InputEvent) -> INPUT {
    match event {
        InputEvent::Key(key) => INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wVk: VIRTUAL_KEY(key.vk),
                    wScan: key.scan,
                    dwFlags: KEYBD_EVENT_FLAGS(key.flags),
                    time: 0,
                    dwExtraInfo: OUR_TAG,
                },
            },
        },
        InputEvent::Mouse(mouse) => INPUT {
            r#type: INPUT_MOUSE,
            Anonymous: INPUT_0 {
                mi: MOUSEINPUT {
                    dx: mouse.dx,
                    dy: mouse.dy,
                    mouseData: mouse.data,
                    dwFlags: MOUSE_EVENT_FLAGS(mouse.flags),
                    time: 0,
                    dwExtraInfo: OUR_TAG,
                },
            },
        },
    }
}

/// Hand events to Windows. All of them must be taken, or it is an error.
pub fn send(events: &[InputEvent]) -> Result<(), String> {
    if events.is_empty() {
        return Ok(());
    }
    let inputs: Vec<INPUT> = events.iter().map(native).collect();
    let sent = unsafe { SendInput(&inputs, std::mem::size_of::<INPUT>() as i32) } as usize;
    if sent != inputs.len() {
        return Err(format!(
            "Windows refused the input ({sent} of {} events). The window may belong to a program running as administrator.",
            inputs.len()
        ));
    }
    Ok(())
}

/// The keyboard scan code of a virtual key.
pub fn scan_of(vk: u16) -> u16 {
    (unsafe { MapVirtualKeyW(vk as u32, MAPVK_VK_TO_VSC) } & 0xFF) as u16
}

fn key(vk: u16, up: bool) -> InputEvent {
    vk_input(vk, up, scan_of(vk))
}

/// Press a shortcut. If anything fails midway, the keys are released.
pub fn chord(chord: &Chord) -> Result<(), String> {
    let presses = chord.presses();
    for &(vk, up) in &presses {
        if let Err(problem) = send(&[key(vk, up)]) {
            for &(held, _) in &presses {
                let _ = send(&[key(held, true)]);
            }
            return Err(problem);
        }
        sleep(Duration::from_millis(12));
    }
    Ok(())
}

/// Press and let go of one key.
pub fn tap(vk: u16) -> Result<(), String> {
    send(&[key(vk, false), key(vk, true)])
}

/// Type text at the cursor, in pieces, so slow apps don't drop characters.
pub fn text(text: &str) -> Result<(), String> {
    let events = text_inputs(text, &scan_of);
    for piece in events.chunks(TEXT_BATCH) {
        send(piece)?;
        sleep(Duration::from_millis(10));
    }
    Ok(())
}

/// A pixel of the screen as SendInput wants it (0..65535 over all monitors).
fn absolute(x: f64, y: f64) -> (i32, i32) {
    let metric = |index| unsafe { GetSystemMetrics(index) };
    normalize_absolute(
        x,
        y,
        metric(SM_XVIRTUALSCREEN),
        metric(SM_YVIRTUALSCREEN),
        metric(SM_CXVIRTUALSCREEN),
        metric(SM_CYVIRTUALSCREEN),
    )
}

const MOVE: u32 = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK;

/// Put the pointer on a pixel.
pub fn move_to(x: f64, y: f64) -> Result<(), String> {
    let (nx, ny) = absolute(x, y);
    send(&[mouse_input(MOVE, nx, ny, 0)])
}

/// Click a pixel with the left button.
pub fn click(x: f64, y: f64) -> Result<(), String> {
    move_to(x, y)?;
    sleep(Duration::from_millis(30));
    send(&[mouse_input(MOUSEEVENTF_LEFTDOWN, 0, 0, 0), mouse_input(MOUSEEVENTF_LEFTUP, 0, 0, 0)])
}

/// Turn the wheel: positive scrolls up, negative down.
pub fn wheel(notches: i32) -> Result<(), String> {
    send(&[mouse_input(MOUSEEVENTF_WHEEL, 0, 0, notches * WHEEL_DELTA)])
}
