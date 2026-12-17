//! SendInput's events and the choice of controls: the cases of
//! `desktop/companion/tests/test_input_and_screen.py`, with the same expectations.

use serde_json::json;
use upgrade_native::input::{
    expected_input_size, key_input, mouse_input, normalize_absolute, text_inputs, vk_input, InputEvent, INPUT_KEYBOARD,
    INPUT_MOUSE, KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE, OUR_TAG,
};
use upgrade_native::screen::{choose_elements, element_dict, role_of, RawElement, MAX_ELEMENTS};

fn no_scan(_: u16) -> u16 {
    0
}

#[test]
fn input_structure_has_the_size_windows_expects() {
    // 64-bit Windows: 4 (type) + 4 (padding) + 32 (union). 32-bit: 4 + 24.
    assert_eq!(expected_input_size(), if std::mem::size_of::<usize>() == 8 { 40 } else { 28 });
}

#[test]
fn inputs_are_keyboard_or_mouse_events_and_carry_our_tag() {
    // The tag itself is put on every event where it is handed to Windows (win::input).
    assert_eq!(OUR_TAG, 0x5550_4752);
    assert_eq!(key_input(0x41, 0, 0).kind(), INPUT_KEYBOARD);
    assert_eq!(mouse_input(0x0002, 0, 0, 0).kind(), INPUT_MOUSE);
    assert_eq!(key_input(0x41, 0, 0).key().unwrap().vk, 0x41);
}

#[test]
fn text_inputs_unicode_and_line_breaks() {
    let events: Vec<_> = text_inputs("a\n", &no_scan).iter().map(|e| e.key().unwrap()).collect();
    assert_eq!(events.len(), 4);
    assert_eq!((events[0].scan, events[0].flags), ('a' as u16, KEYEVENTF_UNICODE));
    assert_eq!(events[1].flags, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP);
    assert_eq!((events[2].vk, events[2].flags), (0x0D, 0)); // Enter down
    assert_eq!((events[3].vk, events[3].flags), (0x0D, KEYEVENTF_KEYUP));
    assert_eq!(text_inputs("a\r\nb", &no_scan).len(), 6); // CRLF is one Enter
    assert_eq!(text_inputs("\t", &no_scan)[0].key().unwrap().vk, 0x09);
}

#[test]
fn text_inputs_outside_the_basic_plane_use_surrogate_pairs() {
    let scans: Vec<u16> = text_inputs("😀", &no_scan).iter().map(|e| e.key().unwrap().scan).collect();
    assert_eq!(scans, vec![0xD83D, 0xD83D, 0xDE00, 0xDE00]);
}

#[test]
fn enter_and_tab_carry_their_scan_codes() {
    let scan_of = |vk: u16| if vk == 0x0D { 0x1C } else { 0x0F };
    let events: Vec<_> = text_inputs("\n\t", &scan_of).iter().map(|e| e.key().unwrap()).collect();
    assert_eq!(events.iter().map(|e| e.scan).collect::<Vec<_>>(), vec![0x1C, 0x1C, 0x0F, 0x0F]);
}

#[test]
fn extended_keys_are_flagged() {
    let InputEvent::Key(delete) = vk_input(0x2E, false, 0x53) else { panic!("a key event") };
    assert_eq!(delete.flags, KEYEVENTF_EXTENDEDKEY);
    let InputEvent::Key(up) = vk_input(0x2E, true, 0x53) else { panic!("a key event") };
    assert_eq!(up.flags, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP);
    let InputEvent::Key(a) = vk_input(0x41, false, 0x1E) else { panic!("a key event") };
    assert_eq!((a.flags, a.scan), (0, 0x1E));
}

#[test]
fn normalize_absolute_maps_pixels_to_the_whole_desktop() {
    assert_eq!(normalize_absolute(0.0, 0.0, 0, 0, 1920, 1080), (0, 0));
    assert_eq!(normalize_absolute(1919.0, 1079.0, 0, 0, 1920, 1080), (65535, 65535));
    assert_eq!(normalize_absolute(-1920.0, 0.0, -1920, 0, 3840, 1080), (0, 0)); // a monitor to the left
    assert_eq!(normalize_absolute(5000.0, 5000.0, 0, 0, 1920, 1080), (65535, 65535));
}

fn raw(role: Option<&str>, name: &str) -> RawElement {
    let mut element = RawElement::new(role, name);
    (element.width, element.height) = (10.0, 10.0);
    element
}

#[test]
fn choose_elements_keeps_named_controls_and_unnamed_edits() {
    let mut hidden = raw(Some("button"), "Hidden");
    hidden.width = 0.0;
    let items = vec![
        raw(Some("button"), "Save"),
        raw(Some("button"), ""),
        raw(Some("edit"), ""),
        raw(Some("text"), "Hello"),
        hidden,
        raw(None, "pane"),
    ];
    let chosen: Vec<(String, String)> =
        choose_elements(&items).iter().map(|&i| (items[i].role.clone().unwrap(), items[i].name.clone())).collect();
    let expected = [("button", "Save"), ("edit", ""), ("text", "Hello")];
    assert_eq!(chosen, expected.map(|(role, name)| (role.to_string(), name.to_string())));
}

#[test]
fn choose_elements_drops_labels_in_big_windows_and_caps_the_list() {
    let mut items = vec![raw(Some("text"), "label")];
    items.extend((0..200).map(|i| raw(Some("button"), &format!("b{i}"))));
    let mut search = raw(Some("edit"), "Search");
    search.focused = true;
    items.push(search);
    let chosen = choose_elements(&items);
    assert_eq!(chosen.len(), MAX_ELEMENTS);
    assert!(chosen.iter().all(|&i| items[i].role.as_deref() != Some("text")));
    assert_eq!(items[*chosen.last().unwrap()].name, "Search"); // the focused edit survives the cap
    assert_eq!(items[chosen[0]].name, "b0"); // screen order is kept
}

#[test]
fn element_dict_hides_password_values_and_trims() {
    assert_eq!(
        element_dict(3, "edit", "Password", "hunter2", true, true, true),
        json!({"id": 3, "role": "edit", "name": "Password", "value": "", "enabled": true, "focused": true, "password": true})
    );
    let long = element_dict(1, "edit", &"n".repeat(500), &"v".repeat(500), true, false, false);
    assert_eq!(long["value"].as_str().unwrap().len(), 200);
    assert_eq!(long["name"].as_str().unwrap().len(), 120);
}

#[test]
fn control_types_have_the_names_the_brain_knows() {
    assert_eq!(role_of(50000), Some("button"));
    assert_eq!(role_of(50004), Some("edit"));
    assert_eq!(role_of(50011), Some("menu item"));
    assert_eq!(role_of(50033), None); // a pane is not a control
}
