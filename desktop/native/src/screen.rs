//! What the brain is shown of a window: which controls, in what form.
//!
//! Pure (tested anywhere). A port of `element_dict` and `choose_elements` in
//! `desktop/companion/upgrade_companion/windows.py`, with the same roles,
//! limits and choices.

use serde_json::{json, Value};

pub const MAX_ELEMENTS: usize = 120;
pub const MAX_NAME: usize = 120;
pub const MAX_VALUE: usize = 200;
/// Text labels are only included when the window has fewer controls than this.
pub const SHORT_LIST: usize = 40;
pub const MAX_LABELS: usize = 20;

/// UI Automation control type -> the role name the brain sees.
pub fn role_of(control_type: i32) -> Option<&'static str> {
    Some(match control_type {
        50000 => "button",
        50002 => "checkbox",
        50003 => "combobox",
        50004 => "edit",
        50005 => "link",
        50007 => "list item",
        50009 => "menu",
        50011 => "menu item",
        50013 => "radio button",
        50015 => "slider",
        50016 => "spinner",
        50019 => "tab item",
        50020 => "text",
        50024 => "tree item",
        50029 => "data item",
        50030 => "document",
        50031 => "split button",
        _ => return None,
    })
}

pub fn is_text_role(role: &str) -> bool {
    role == "text"
}

pub fn is_edit_role(role: &str) -> bool {
    matches!(role, "edit" | "document" | "combobox" | "spinner")
}

fn first_chars(text: &str, limit: usize) -> &str {
    match text.char_indices().nth(limit) {
        Some((at, _)) => &text[..at],
        None => text,
    }
}

/// One control as the protocol describes it. A password's value is never sent.
pub fn element_dict(id: i64, role: &str, name: &str, value: &str, enabled: bool, focused: bool, password: bool) -> Value {
    json!({
        "id": id,
        "role": role,
        "name": first_chars(name, MAX_NAME),
        "value": if password { "" } else { first_chars(value, MAX_VALUE) },
        "enabled": enabled,
        "focused": focused,
        "password": password,
    })
}

/// A screen with no controls.
pub fn screen(window: &str, app: &str, elements: Vec<Value>) -> Value {
    json!({"window": window, "app": app, "elements": elements})
}

/// One thing found in a window, before choosing.
#[derive(Debug, Clone, PartialEq)]
pub struct RawElement {
    pub role: Option<String>,
    pub name: String,
    pub value: String,
    pub enabled: bool,
    pub focused: bool,
    pub password: bool,
    pub width: f64,
    pub height: f64,
}

impl RawElement {
    pub fn new(role: Option<&str>, name: &str) -> Self {
        RawElement {
            role: role.map(str::to_string),
            name: name.to_string(),
            value: String::new(),
            enabled: true,
            focused: false,
            password: false,
            width: 1.0,
            height: 1.0,
        }
    }
}

/// Pick what to show the brain from everything on screen: the positions in
/// `raw` of the chosen items, in screen order.
///
/// Keeps interactive controls that have a name (edits may be unnamed), adds
/// text labels only when the window is small, and caps the list. When the cap
/// bites, the focused control and edits win.
pub fn choose_elements(raw: &[RawElement]) -> Vec<usize> {
    let mut controls: Vec<usize> = Vec::new();
    let mut labels: Vec<usize> = Vec::new();
    for (index, item) in raw.iter().enumerate() {
        let Some(role) = item.role.as_deref().filter(|r| !r.is_empty()) else { continue };
        if item.width <= 0.0 || item.height <= 0.0 {
            continue;
        }
        let named = !item.name.trim().is_empty();
        if is_text_role(role) {
            if named {
                labels.push(index);
            }
        } else if named || is_edit_role(role) {
            controls.push(index);
        }
    }
    if controls.len() > MAX_ELEMENTS {
        let must = |i: &usize| raw[*i].focused || raw[*i].role.as_deref().is_some_and(is_edit_role);
        let mut keep: Vec<usize> = controls.iter().copied().filter(must).take(MAX_ELEMENTS).collect();
        for &index in &controls {
            if keep.len() >= MAX_ELEMENTS {
                break;
            }
            if !keep.contains(&index) {
                keep.push(index);
            }
        }
        controls.retain(|index| keep.contains(index));
    }
    let mut chosen = controls.clone();
    if controls.len() < SHORT_LIST {
        chosen.extend(labels.iter().take(MAX_LABELS));
    }
    chosen.sort_unstable();
    chosen
}
