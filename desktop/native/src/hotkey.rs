//! Hold-to-talk and stop keys.
//!
//! Hold the talk keys (Ctrl+Win by default) to speak, let go to send. Press Esc
//! twice quickly to stop what the agent is doing.
//!
//! `TalkKeys` is the logic (pure, tested anywhere); `win::hook` feeds it from a
//! Windows low-level keyboard hook, which sees keys whatever window has focus
//! and never swallows them. A port of the logic half of
//! `desktop/companion/upgrade_companion/hotkey.py`.

use std::collections::HashSet;

use crate::keys::{parse_talk_keys, KeyError, VK_ESCAPE};

pub const DEFAULT_TALK_KEYS: &str = "ctrl+win";
pub const DOUBLE_ESC_SECONDS: f64 = 0.6;
const WIN_KEYS: [u16; 2] = [0x5B, 0x5C];

/// What the keys say.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Hotkey {
    /// The talk keys went down.
    TalkStart,
    /// One of them came up.
    TalkEnd,
    /// Esc twice.
    Stop,
}

impl Hotkey {
    pub fn name(self) -> &'static str {
        match self {
            Hotkey::TalkStart => "talk.start",
            Hotkey::TalkEnd => "talk.end",
            Hotkey::Stop => "stop",
        }
    }
}

/// Turns key-down/key-up events into talk.start, talk.end and stop.
#[derive(Debug, Clone)]
pub struct TalkKeys {
    pub groups: Vec<Vec<u16>>,
    pub uses_win: bool,
    pub double_esc: f64,
    pub down: HashSet<u16>,
    pub talking: bool,
    last_esc: f64,
}

impl TalkKeys {
    pub fn new(talk_keys: &str) -> Result<Self, KeyError> {
        let groups = parse_talk_keys(talk_keys)?;
        let uses_win = groups.iter().any(|group| group.iter().any(|vk| WIN_KEYS.contains(vk)));
        Ok(TalkKeys {
            groups,
            uses_win,
            double_esc: DOUBLE_ESC_SECONDS,
            down: HashSet::new(),
            talking: false,
            last_esc: f64::NEG_INFINITY,
        })
    }

    fn all_held(&self) -> bool {
        self.groups.iter().all(|group| group.iter().any(|vk| self.down.contains(vk)))
    }

    /// Feed one key event at time `now` (seconds on any steady clock); returns
    /// what it means, if anything. Injected keys (the companion's own typing,
    /// other automation) are ignored.
    pub fn on_key(&mut self, vk: u16, is_down: bool, injected: bool, now: f64) -> Option<Hotkey> {
        if injected {
            return None;
        }
        if is_down {
            let repeat = self.down.contains(&vk);
            self.down.insert(vk);
            if vk == VK_ESCAPE && !repeat {
                if now - self.last_esc <= self.double_esc {
                    self.last_esc = f64::NEG_INFINITY;
                    return Some(Hotkey::Stop);
                }
                self.last_esc = now;
            }
            if !self.talking && self.all_held() {
                self.talking = true;
                return Some(Hotkey::TalkStart);
            }
            return None;
        }
        self.down.remove(&vk);
        if self.talking && !self.all_held() {
            self.talking = false;
            return Some(Hotkey::TalkEnd);
        }
        None
    }

    /// Drop keys the system says are no longer held (a key-up we never saw,
    /// e.g. after Win+L locked the screen); ends a talk in progress if so.
    pub fn sync(&mut self, is_held: &dyn Fn(u16) -> bool) -> Option<Hotkey> {
        self.down.retain(|vk| is_held(*vk));
        if self.talking && !self.all_held() {
            self.talking = false;
            return Some(Hotkey::TalkEnd);
        }
        None
    }

    /// Forget held keys (e.g. after the screen was locked); ends a talk in progress.
    pub fn reset(&mut self) -> Option<Hotkey> {
        self.down.clear();
        if self.talking {
            self.talking = false;
            return Some(Hotkey::TalkEnd);
        }
        None
    }
}
