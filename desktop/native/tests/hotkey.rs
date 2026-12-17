//! Hold-to-talk and Esc twice: the cases of
//! `desktop/companion/tests/test_hotkey.py`, with the same expectations.

use upgrade_native::hotkey::{Hotkey, TalkKeys, DEFAULT_TALK_KEYS};

const CTRL: u16 = 0xA2;
const RCTRL: u16 = 0xA3;
const WIN: u16 = 0x5B;
const ESC: u16 = 0x1B;
const A: u16 = 0x41;

fn keys(talk: &str) -> TalkKeys {
    TalkKeys::new(talk).unwrap()
}

#[test]
fn hold_both_keys_to_talk_release_either_to_send() {
    let mut keys = keys("ctrl+win");
    assert_eq!(keys.on_key(CTRL, true, false, 0.0), None);
    assert_eq!(keys.on_key(WIN, true, false, 0.1), Some(Hotkey::TalkStart));
    assert_eq!(keys.on_key(WIN, true, false, 0.2), None); // auto-repeat
    assert_eq!(keys.on_key(A, true, false, 0.3), None); // other keys don't end it
    assert_eq!(keys.on_key(A, false, false, 0.4), None);
    assert_eq!(keys.on_key(CTRL, false, false, 1.0), Some(Hotkey::TalkEnd));
    assert_eq!(keys.on_key(WIN, false, false, 1.1), None);
}

#[test]
fn right_hand_modifier_counts() {
    let mut keys = keys("ctrl+win");
    keys.on_key(RCTRL, true, false, 0.0);
    assert_eq!(keys.on_key(WIN, true, false, 0.0), Some(Hotkey::TalkStart));
}

#[test]
fn one_key_alone_does_nothing() {
    let mut keys = keys("ctrl+win");
    assert_eq!(keys.on_key(CTRL, true, false, 0.0), None);
    assert_eq!(keys.on_key(CTRL, false, false, 0.5), None);
}

#[test]
fn single_talk_key() {
    let mut keys = keys("f9");
    assert_eq!(keys.on_key(0x78, true, false, 0.0), Some(Hotkey::TalkStart));
    assert_eq!(keys.on_key(0x78, false, false, 1.0), Some(Hotkey::TalkEnd));
}

#[test]
fn escape_twice_quickly_stops() {
    let mut keys = keys(DEFAULT_TALK_KEYS);
    assert_eq!(keys.on_key(ESC, true, false, 10.0), None);
    keys.on_key(ESC, false, false, 10.05);
    assert_eq!(keys.on_key(ESC, true, false, 10.4), Some(Hotkey::Stop));
    keys.on_key(ESC, false, false, 10.45);
    assert_eq!(keys.on_key(ESC, true, false, 10.5), None); // a third press starts over
}

#[test]
fn escape_twice_slowly_or_held_does_not_stop() {
    let mut slow = keys(DEFAULT_TALK_KEYS);
    slow.on_key(ESC, true, false, 0.0);
    slow.on_key(ESC, false, false, 0.1);
    assert_eq!(slow.on_key(ESC, true, false, 2.0), None);
    let mut held = keys(DEFAULT_TALK_KEYS);
    held.on_key(ESC, true, false, 0.0);
    assert_eq!(held.on_key(ESC, true, false, 0.1), None); // auto-repeat of one long press
}

#[test]
fn injected_keys_are_ignored() {
    let mut keys = keys("ctrl+win");
    assert_eq!(keys.on_key(CTRL, true, true, 0.0), None);
    assert_eq!(keys.on_key(WIN, true, true, 0.0), None);
    assert!(!keys.talking);
    assert_eq!(keys.on_key(ESC, true, true, 1.0), None);
    assert_eq!(keys.on_key(ESC, true, true, 1.1), None);
}

#[test]
fn sync_forgets_keys_whose_release_was_missed() {
    let mut keys = keys("ctrl+win");
    keys.on_key(WIN, true, false, 0.0); // Win+L: the key-up never arrives
    assert_eq!(keys.sync(&|_| false), None);
    assert_eq!(keys.on_key(CTRL, true, false, 60.0), None); // Ctrl alone must not start a talk
    keys.on_key(WIN, true, false, 61.0);
    assert!(keys.talking);
    assert_eq!(keys.sync(&|vk| vk == CTRL), Some(Hotkey::TalkEnd));
}

#[test]
fn reset_ends_a_talk() {
    let mut keys = keys("f9");
    keys.on_key(0x78, true, false, 0.0);
    assert_eq!(keys.reset(), Some(Hotkey::TalkEnd));
    assert_eq!(keys.reset(), None);
}

#[test]
fn the_talk_keys_know_whether_they_use_the_windows_key() {
    assert!(keys("ctrl+win").uses_win);
    assert!(!keys("f9").uses_win);
    assert!(TalkKeys::new("ctrl+banana").is_err());
}
