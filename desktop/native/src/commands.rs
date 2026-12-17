//! Carrying out what the brain asks of the computer: one `observe` or
//! `command` in, one `result` (with the settled screen) out.
//!
//! Runs on the desktop thread. A port of `_work`, `_target`, `_retry_by_name`
//! and `_act` in `desktop/companion/upgrade_companion/client.py`, with the
//! same checks and the same messages.

use serde_json::{json, Map, Value};

use crate::desktop::{Desktop, DesktopError, Outcome};
use crate::logging as log;

const LOG: &str = "companion.client";

/// How Python's `str()` writes a JSON value.
pub fn py_str(value: &Value) -> String {
    match value {
        Value::String(text) => text.clone(),
        Value::Null => "None".into(),
        Value::Bool(true) => "True".into(),
        Value::Bool(false) => "False".into(),
        other => other.to_string(),
    }
}

/// How Python's `repr()` writes a JSON value.
pub fn py_repr(value: &Value) -> String {
    match value {
        Value::String(text) => crate::keys::py_repr(text),
        other => py_str(other),
    }
}

/// Whether Python would treat the value as true (`if value:`).
fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().is_some_and(|f| f != 0.0),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

/// A whole number, the way the brain sends element ids (true and 2.0 are not).
fn integer(value: Option<&Value>) -> Option<i64> {
    match value {
        Some(Value::Number(n)) if n.is_i64() || n.is_u64() => n.as_i64(),
        _ => None,
    }
}

/// Do the command (if any), then read the screen: the body of a `result`.
pub fn work(desktop: &mut dyn Desktop, command: Option<&Map<String, Value>>) -> Value {
    let (mut ok, mut error) = (true, String::new());
    if let Some(command) = command {
        match act(desktop, command) {
            Ok(()) => desktop.settle(),
            Err(DesktopError::Command(message)) => {
                ok = false;
                error = message;
            }
            Err(DesktopError::Other(message)) => {
                let kind = command.get("kind").map(py_repr).unwrap_or_else(|| "None".into());
                log::error(LOG, &format!("command failed: {kind}: {message}"));
                ok = false;
                error = format!("Something went wrong on the computer: {message}");
            }
        }
    }
    let mut result = json!({"ok": ok, "error": error});
    match desktop.observe() {
        Ok(screen) => result["screen"] = screen,
        Err(e) => {
            log::error(LOG, &format!("could not read the screen: {e}"));
            if ok && command.is_none() {
                result = json!({"ok": false, "error": format!("Could not read the screen: {e}")});
            }
        }
    }
    result
}

/// The element a command is about: its id, or else the control with its name.
fn target(desktop: &mut dyn Desktop, command: &Map<String, Value>, required: bool) -> Outcome<Option<i64>> {
    let mut element = integer(command.get("element"));
    if element.is_none() {
        if let Some(name) = command.get("name").filter(|name| truthy(name)) {
            element = desktop.find(&py_str(name));
        }
    }
    if element.is_none() && required {
        return Err(DesktopError::command("No control was named."));
    }
    Ok(element)
}

/// Do `action` on the element; if it has gone, look again for a control of that name.
fn retry_by_name(
    desktop: &mut dyn Desktop, command: &Map<String, Value>, element: i64,
    action: &dyn Fn(&mut dyn Desktop, i64) -> Outcome,
) -> Outcome {
    match action(desktop, element) {
        Err(DesktopError::Command(message)) => {
            let gone = Err(DesktopError::Command(message));
            let name = command.get("name").filter(|name| truthy(name)).map(py_str).unwrap_or_default();
            if name.is_empty() {
                return gone;
            }
            desktop.observe()?;
            match desktop.find(&name) {
                Some(found) => action(desktop, found),
                None => gone,
            }
        }
        other => other,
    }
}

fn act(desktop: &mut dyn Desktop, command: &Map<String, Value>) -> Outcome {
    match command.get("kind").and_then(Value::as_str) {
        Some("press") => {
            let element = target(desktop, command, true)?.ok_or_else(|| DesktopError::command("No control was named."))?;
            retry_by_name(desktop, command, element, &|desktop, element| desktop.press(element))
        }
        Some("type") => {
            let Some(text) = command.get("text").and_then(Value::as_str) else {
                return Err(DesktopError::command("No text was given to type."));
            };
            match target(desktop, command, false)? {
                None => desktop.type_text(None, text),
                Some(element) => {
                    retry_by_name(desktop, command, element, &|desktop, element| desktop.type_text(Some(element), text))
                }
            }
        }
        Some("key") => match command.get("keys").and_then(Value::as_str).filter(|keys| !keys.trim().is_empty()) {
            Some(keys) => desktop.key(keys),
            None => Err(DesktopError::command("No key was given.")),
        },
        Some("open") => match command.get("target").and_then(Value::as_str).filter(|target| !target.trim().is_empty()) {
            Some(target) => desktop.open(target),
            None => Err(DesktopError::command("Nothing to open.")),
        },
        Some("scroll") => {
            let direction = command.get("direction").and_then(Value::as_str).unwrap_or("");
            if direction != "up" && direction != "down" {
                return Err(DesktopError::command("Scroll up or down?"));
            }
            desktop.scroll(direction, integer(command.get("amount")).unwrap_or(3))
        }
        _ => {
            let kind = command.get("kind").map(py_repr).unwrap_or_else(|| "None".into());
            Err(DesktopError::command(format!("This computer does not know the command {kind}.")))
        }
    }
}
