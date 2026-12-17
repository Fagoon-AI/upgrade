//! The keyboard and mouse events the companion sends, as plain data.
//!
//! Working out *which* events type a text or press a shortcut needs no
//! Windows, so it lives here and is tested on any OS; `win::sendinput` turns
//! these into SendInput calls. A port of the pure half of
//! `desktop/companion/upgrade_companion/sendinput.py`.
//!
//! The unicode-typing approach is adapted from Freefall's act/windows.py
//! (MIT License, Copyright (c) 2026 Freefall contributors; see ../NOTICE).

use crate::keys::{is_extended, VK_RETURN, VK_TAB};

/// Every event carries this in dwExtraInfo, so the talk-key hook can tell the
/// companion's own input from the user's. ("UPGR")
pub const OUR_TAG: usize = 0x5550_4752;

pub const INPUT_MOUSE: u32 = 0;
pub const INPUT_KEYBOARD: u32 = 1;
pub const MOUSEEVENTF_MOVE: u32 = 0x0001;
pub const MOUSEEVENTF_LEFTDOWN: u32 = 0x0002;
pub const MOUSEEVENTF_LEFTUP: u32 = 0x0004;
pub const MOUSEEVENTF_WHEEL: u32 = 0x0800;
pub const MOUSEEVENTF_VIRTUALDESK: u32 = 0x4000;
pub const MOUSEEVENTF_ABSOLUTE: u32 = 0x8000;
pub const KEYEVENTF_EXTENDEDKEY: u32 = 0x0001;
pub const KEYEVENTF_KEYUP: u32 = 0x0002;
pub const KEYEVENTF_UNICODE: u32 = 0x0004;
pub const WHEEL_DELTA: i32 = 120;

/// The size Windows expects of its INPUT structure: 4 (type) + 4 (padding) +
/// 32 (union) on 64-bit, 4 + 24 on 32-bit.
pub const fn expected_input_size() -> usize {
    if std::mem::size_of::<usize>() == 8 {
        40
    } else {
        28
    }
}

/// One keyboard event.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct KeyEvent {
    pub vk: u16,
    pub scan: u16,
    pub flags: u32,
}

/// One mouse event.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MouseEvent {
    pub dx: i32,
    pub dy: i32,
    pub data: u32,
    pub flags: u32,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum InputEvent {
    Key(KeyEvent),
    Mouse(MouseEvent),
}

impl InputEvent {
    /// INPUT_KEYBOARD or INPUT_MOUSE.
    pub fn kind(&self) -> u32 {
        match self {
            InputEvent::Key(_) => INPUT_KEYBOARD,
            InputEvent::Mouse(_) => INPUT_MOUSE,
        }
    }

    pub fn key(&self) -> Option<KeyEvent> {
        match self {
            InputEvent::Key(k) => Some(*k),
            InputEvent::Mouse(_) => None,
        }
    }
}

pub fn key_input(vk: u16, scan: u16, flags: u32) -> InputEvent {
    InputEvent::Key(KeyEvent { vk, scan, flags })
}

pub fn mouse_input(flags: u32, dx: i32, dy: i32, data: i32) -> InputEvent {
    InputEvent::Mouse(MouseEvent { dx, dy, data: data as u32, flags })
}

/// A virtual key going down or up, flagged "extended" where Windows wants that.
pub fn vk_input(vk: u16, up: bool, scan: u16) -> InputEvent {
    let mut flags = 0;
    if up {
        flags |= KEYEVENTF_KEYUP;
    }
    if is_extended(vk) {
        flags |= KEYEVENTF_EXTENDEDKEY;
    }
    key_input(vk, scan, flags)
}

/// A pixel of the virtual screen -> SendInput's 0..65535 absolute coordinates.
pub fn normalize_absolute(x: f64, y: f64, left: i32, top: i32, width: i32, height: i32) -> (i32, i32) {
    fn axis(value: f64, origin: i32, span: i32) -> i32 {
        if span <= 1 {
            return 0;
        }
        // Halves round to the even number, as Python's round() does.
        let scaled = ((value - origin as f64) * 65535.0 / (span - 1) as f64).round_ties_even();
        scaled.clamp(0.0, 65535.0) as i32
    }
    (axis(x, left, width), axis(y, top, height))
}

/// The key events that type `text`. Line breaks and tabs go as Enter and Tab
/// (most controls ignore a unicode LF or TAB); everything else as UTF-16 units.
pub fn text_inputs(text: &str, scan_of: &dyn Fn(u16) -> u16) -> Vec<InputEvent> {
    let mut inputs = Vec::with_capacity(text.len() * 2);
    let mut units = [0u16; 2];
    for ch in text.replace("\r\n", "\n").chars() {
        let vk = match ch {
            '\n' | '\r' => Some(VK_RETURN),
            '\t' => Some(VK_TAB),
            _ => None,
        };
        if let Some(vk) = vk {
            inputs.push(key_input(vk, scan_of(vk), 0));
            inputs.push(key_input(vk, scan_of(vk), KEYEVENTF_KEYUP));
            continue;
        }
        for &unit in ch.encode_utf16(&mut units).iter() {
            inputs.push(key_input(0, unit, KEYEVENTF_UNICODE));
            inputs.push(key_input(0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP));
        }
    }
    inputs
}

/// How many events go to Windows in one call when typing, so slow apps don't drop characters.
pub const TEXT_BATCH: usize = 80;
