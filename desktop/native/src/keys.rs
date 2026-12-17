//! Key names and shortcuts ("ctrl+shift+s", "alt+f4", "win+d", "enter") as Windows virtual keys.
//!
//! Pure data and parsing: nothing here touches Windows, so it is tested on any OS.
//! A port of `desktop/companion/upgrade_companion/keys.py`, same names and rules.
//!
//! The key-name table started from Freefall's act/windows.py and act/keys.py
//! (MIT License, Copyright (c) 2026 Freefall contributors; see ../NOTICE),
//! renamed to Windows conventions (delete is the Delete key, backspace is Backspace).

use std::fmt;

// The left-hand keys.
pub const VK_SHIFT: u16 = 0xA0;
pub const VK_CONTROL: u16 = 0xA2;
pub const VK_ALT: u16 = 0xA4;
pub const VK_WIN: u16 = 0x5B;
pub const VK_RETURN: u16 = 0x0D;
pub const VK_TAB: u16 = 0x09;
pub const VK_ESCAPE: u16 = 0x1B;
/// Does nothing; used to mask a lone Win press.
pub const VK_UNASSIGNED: u16 = 0xE8;

/// The virtual key of a modifier name, if it is one.
pub fn modifier(name: &str) -> Option<u16> {
    Some(match name {
        "ctrl" | "control" | "ctl" => VK_CONTROL,
        "shift" => VK_SHIFT,
        "alt" | "option" | "opt" => VK_ALT,
        "win" | "windows" | "super" | "meta" | "cmd" | "command" => VK_WIN,
        _ => return None,
    })
}

/// Every physical key that counts as each modifier (for the talk-key hook).
pub fn modifier_group(vk: u16) -> Option<&'static [u16]> {
    Some(match vk {
        VK_CONTROL => &[0x11, 0xA2, 0xA3],
        VK_SHIFT => &[0x10, 0xA0, 0xA1],
        VK_ALT => &[0x12, 0xA4, 0xA5],
        VK_WIN => &[0x5B, 0x5C],
        _ => return None,
    })
}

/// The virtual key of a key name (not a modifier), if there is one.
pub fn key(name: &str) -> Option<u16> {
    let mut chars = name.chars();
    if let (Some(c), None) = (chars.next(), chars.clone().next()) {
        if c.is_ascii_lowercase() {
            return Some(c.to_ascii_uppercase() as u16);
        }
        if c.is_ascii_digit() {
            return Some(c as u16);
        }
    }
    if let Some(number) = name.strip_prefix('f') {
        // f1..f24, written the way Python formats them (no sign, no leading zero).
        if !number.is_empty() && !number.starts_with('0') && number.bytes().all(|b| b.is_ascii_digit()) {
            if let Ok(n) = number.parse::<u16>() {
                if (1..=24).contains(&n) {
                    return Some(0x6F + n);
                }
            }
        }
    }
    Some(match name {
        "enter" | "return" => VK_RETURN,
        "tab" => VK_TAB,
        "space" | "spacebar" => 0x20,
        "backspace" | "back" => 0x08,
        "delete" | "del" => 0x2E,
        "insert" | "ins" => 0x2D,
        "escape" | "esc" => VK_ESCAPE,
        "home" => 0x24,
        "end" => 0x23,
        "pageup" | "pgup" => 0x21,
        "pagedown" | "pgdn" | "pgdown" => 0x22,
        "left" => 0x25,
        "up" => 0x26,
        "right" => 0x27,
        "down" => 0x28,
        "printscreen" | "prtsc" | "prtscn" | "print" => 0x2C,
        "capslock" => 0x14,
        "numlock" => 0x90,
        "scrolllock" => 0x91,
        "pause" => 0x13,
        "menu" | "apps" | "contextmenu" => 0x5D,
        "volumeup" => 0xAF,
        "volumedown" => 0xAE,
        "mute" | "volumemute" => 0xAD,
        "playpause" | "mediaplaypause" | "play" => 0xB3,
        "nexttrack" | "medianext" => 0xB0,
        "prevtrack" | "previoustrack" | "mediaprevious" => 0xB1,
        "mediastop" => 0xB2,
        "browserback" => 0xA6,
        "browserforward" => 0xA7,
        "browserrefresh" => 0xA8,
        "plus" | "=" | "equals" => 0xBB,
        "minus" | "-" => 0xBD,
        "[" => 0xDB,
        "]" => 0xDD,
        "'" => 0xDE,
        ";" => 0xBA,
        "\\" => 0xDC,
        "," | "comma" => 0xBC,
        "/" | "slash" => 0xBF,
        "." | "period" | "dot" => 0xBE,
        "`" => 0xC0,
        _ => return None,
    })
}

/// Keys Windows wants flagged as "extended" in SendInput.
pub fn is_extended(vk: u16) -> bool {
    matches!(
        vk,
        0x2D | 0x2E | 0x24 | 0x23 | 0x21 | 0x22 | 0x25 | 0x26 | 0x27 | 0x28 | 0x90 | 0x2C | 0x5B | 0x5C | 0x5D
            | 0xA3 | 0xA5 | 0xAD | 0xAE | 0xAF | 0xB0 | 0xB1 | 0xB2 | 0xB3 | 0xA6 | 0xA7 | 0xA8
    )
}

/// The shortcut names a key this computer does not have.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct KeyError(pub String);

impl fmt::Display for KeyError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for KeyError {}

/// Keys pressed together: the modifiers go down first and come up last.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Chord {
    pub modifiers: Vec<u16>,
    pub keys: Vec<u16>,
}

impl Chord {
    /// (virtual key, is key-up) in the order to send them.
    pub fn presses(&self) -> Vec<(u16, bool)> {
        let mut out: Vec<(u16, bool)> = self.modifiers.iter().map(|&vk| (vk, false)).collect();
        for &vk in &self.keys {
            out.push((vk, false));
            out.push((vk, true));
        }
        out.extend(self.modifiers.iter().rev().map(|&vk| (vk, true)));
        out
    }
}

/// How Python writes a string in an error message (`repr`), for the common cases.
pub fn py_repr(text: &str) -> String {
    let quote = if text.contains('\'') && !text.contains('"') { '"' } else { '\'' };
    let mut out = String::with_capacity(text.len() + 2);
    out.push(quote);
    for c in text.chars() {
        match c {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == quote => {
                out.push('\\');
                out.push(c);
            }
            c => out.push(c),
        }
    }
    out.push(quote);
    out
}

/// A key name without spaces and underscores: "Page Down" and "page_down" are "pagedown".
fn name(part: &str) -> String {
    part.trim().to_lowercase().chars().filter(|c| !c.is_whitespace() && *c != '_').collect()
}

/// "ctrl+shift+s" -> Chord. A lone modifier ("win") is a tap of that key.
pub fn parse_chord(text: &str) -> Result<Chord, KeyError> {
    let raw = text.trim().to_lowercase();
    if raw.is_empty() {
        return Err(KeyError("no key given".into()));
    }
    // "ctrl++" and "ctrl+plus" both mean Ctrl and the plus key.
    let parts: Vec<String> = if raw == "+" {
        vec!["plus".to_string()]
    } else {
        raw.replace("++", "+plus").split('+').map(|p| if p.is_empty() { "plus".to_string() } else { p.to_string() }).collect()
    };
    let mut modifiers: Vec<u16> = Vec::new();
    let mut keys: Vec<u16> = Vec::new();
    for part in &parts {
        let wanted = name(part);
        if let Some(vk) = modifier(&wanted) {
            if !modifiers.contains(&vk) {
                modifiers.push(vk);
            }
        } else if let Some(vk) = key(&wanted) {
            keys.push(vk);
        } else {
            return Err(KeyError(format!("unknown key {} in {}", py_repr(part.trim()), py_repr(text.trim()))));
        }
    }
    if keys.is_empty() {
        // "win", "alt": tap the modifier itself.
        let last = modifiers.pop().ok_or_else(|| KeyError("no key given".into()))?;
        return Ok(Chord { modifiers, keys: vec![last] });
    }
    Ok(Chord { modifiers, keys })
}

/// One or more shortcuts pressed one after another: "ctrl+a", "alt+f, s", "ctrl+k ctrl+s".
///
/// Spaces around a "+" belong to the shortcut ("ctrl + s"); other spaces and
/// commas separate shortcuts.
pub fn parse_keys(text: &str) -> Result<Vec<Chord>, KeyError> {
    let joined = join_around_plus(text.trim());
    let mut chords = Vec::new();
    for piece in joined.split(|c: char| c.is_whitespace() || c == ',') {
        if !piece.is_empty() {
            chords.push(parse_chord(piece)?);
        }
    }
    if chords.is_empty() {
        return Err(KeyError("no key given".into()));
    }
    Ok(chords)
}

/// Drop the spaces around every "+".
fn join_around_plus(text: &str) -> String {
    let chars: Vec<char> = text.chars().collect();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < chars.len() {
        if chars[i].is_whitespace() {
            let mut j = i;
            while j < chars.len() && chars[j].is_whitespace() {
                j += 1;
            }
            if j < chars.len() && chars[j] == '+' {
                i = j; // the spaces before a plus go
                continue;
            }
            out.extend(&chars[i..j]);
            i = j;
            continue;
        }
        out.push(chars[i]);
        i += 1;
        if chars[i - 1] == '+' {
            while i < chars.len() && chars[i].is_whitespace() {
                i += 1; // and the spaces after it
            }
        }
    }
    out
}

/// The keys to hold for talking, each as the set of physical keys that count.
///
/// "ctrl+win" -> [{either Ctrl}, {either Win}]; "f9" -> [{F9}].
pub fn parse_talk_keys(text: &str) -> Result<Vec<Vec<u16>>, KeyError> {
    let chord = parse_chord(text)?;
    Ok(chord
        .modifiers
        .iter()
        .chain(chord.keys.iter())
        .map(|&vk| modifier_group(vk).map(|g| g.to_vec()).unwrap_or_else(|| vec![vk]))
        .collect())
}
