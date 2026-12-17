//! The key names and shortcut parsing: the cases of
//! `desktop/companion/tests/test_keys.py`, with the same expectations.

use upgrade_native::keys::{
    key, modifier_group, parse_chord, parse_keys, parse_talk_keys, Chord, VK_ALT, VK_CONTROL, VK_SHIFT, VK_WIN,
};

fn chord(modifiers: &[u16], keys: &[u16]) -> Chord {
    Chord { modifiers: modifiers.to_vec(), keys: keys.to_vec() }
}

fn one(text: &str) -> Chord {
    parse_chord(text).unwrap_or_else(|e| panic!("{text:?}: {e}"))
}

#[test]
fn simple_shortcut() {
    assert_eq!(parse_keys("ctrl+s").unwrap(), vec![chord(&[VK_CONTROL], &[b'S' as u16])]);
}

#[test]
fn modifier_aliases_and_case() {
    assert_eq!(one("Control+Shift+S"), chord(&[VK_CONTROL, VK_SHIFT], &[b'S' as u16]));
    assert_eq!(one("alt+F4"), chord(&[VK_ALT], &[0x73]));
    assert_eq!(one("option+f4"), one("alt+f4"));
    assert_eq!(one("cmd+d"), one("win+d"));
    assert_eq!(one("win+d"), chord(&[VK_WIN], &[b'D' as u16]));
}

#[test]
fn single_keys() {
    assert_eq!(one("enter"), chord(&[], &[0x0D]));
    assert_eq!(one("return"), one("enter"));
    assert_eq!(one("esc"), one("escape"));
    assert_eq!(one("escape"), chord(&[], &[0x1B]));
    assert_eq!(one("delete").keys, vec![0x2E]); // the Delete key, not Backspace
    assert_eq!(one("backspace").keys, vec![0x08]);
    assert_eq!(one("page down"), one("pagedown"));
    assert_eq!(one("pagedown"), one("pgdn"));
    assert_eq!(one("f12").keys, vec![0x7B]);
    assert_eq!(one("7").keys, vec![b'7' as u16]);
}

#[test]
fn media_and_volume_keys() {
    assert_eq!(one("volumeup").keys, vec![0xAF]);
    assert_eq!(one("volume_down").keys, vec![0xAE]);
    assert_eq!(one("mute").keys, vec![0xAD]);
    assert_eq!(one("play pause").keys, vec![0xB3]);
    assert_eq!(one("next track").keys, vec![0xB0]);
}

#[test]
fn lone_modifier_is_a_tap() {
    assert_eq!(one("win"), chord(&[], &[VK_WIN]));
    assert_eq!(one("ctrl+shift"), chord(&[VK_CONTROL], &[VK_SHIFT]));
}

#[test]
fn plus_key() {
    let plus = key("plus").unwrap();
    assert_eq!(one("ctrl++"), one("ctrl+plus"));
    assert_eq!(one("ctrl+plus"), chord(&[VK_CONTROL], &[plus]));
    assert_eq!(one("+"), chord(&[], &[plus]));
}

#[test]
fn spaces_around_plus_and_sequences() {
    assert_eq!(parse_keys("ctrl + s").unwrap(), parse_keys("ctrl+s").unwrap());
    assert_eq!(parse_keys("alt+f, s").unwrap(), vec![one("alt+f"), one("s")]);
    assert_eq!(parse_keys("ctrl+k ctrl+s").unwrap(), vec![one("ctrl+k"), one("ctrl+s")]);
}

#[test]
fn press_order_modifiers_down_first_up_last() {
    let s = b'S' as u16;
    assert_eq!(
        one("ctrl+shift+s").presses(),
        vec![(VK_CONTROL, false), (VK_SHIFT, false), (s, false), (s, true), (VK_SHIFT, true), (VK_CONTROL, true)]
    );
}

#[test]
fn unknown_keys_are_refused() {
    for bad in ["", "   ", "ctrl+banana", "hyper+x"] {
        assert!(parse_keys(bad).is_err(), "{bad:?} should be refused");
    }
    // "ctrl+" reads as ctrl and the plus key.
    assert_eq!(one("ctrl+"), one("ctrl+plus"));
    // The messages are the Python companion's.
    assert_eq!(parse_keys("ctrl+banana").unwrap_err().to_string(), "unknown key 'banana' in 'ctrl+banana'");
    assert_eq!(parse_keys("").unwrap_err().to_string(), "no key given");
}

#[test]
fn talk_keys() {
    let groups = parse_talk_keys("ctrl+win").unwrap();
    assert_eq!(groups, vec![modifier_group(VK_CONTROL).unwrap().to_vec(), modifier_group(VK_WIN).unwrap().to_vec()]);
    assert!(groups[0].contains(&0xA3) && groups[1].contains(&0x5C)); // the right-hand keys count too
    assert_eq!(parse_talk_keys("f9").unwrap(), vec![vec![0x78]]);
}
