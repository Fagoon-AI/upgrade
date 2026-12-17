//! What the companion needs from a computer, and a stand-in for tests.
//!
//! The real implementation is `win::desktop::WindowsDesktop`. All methods are
//! called from one worker thread, one at a time. A port of
//! `desktop/companion/upgrade_companion/desktop.py`: the pretend computer has
//! the same window and the same controls.

use std::fmt;
use std::sync::{Arc, Mutex};

use serde_json::{json, Value};

use crate::keys::parse_keys;
use crate::opening::casefold;

/// Why something on the computer did not work.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum DesktopError {
    /// A command could not be carried out; the message is shown to the user as it is.
    Command(String),
    /// Something unexpected; reported as "Something went wrong on the computer: ...".
    Other(String),
}

impl DesktopError {
    pub fn command(message: impl Into<String>) -> Self {
        DesktopError::Command(message.into())
    }

    pub fn other(message: impl Into<String>) -> Self {
        DesktopError::Other(message.into())
    }
}

impl fmt::Display for DesktopError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            DesktopError::Command(message) | DesktopError::Other(message) => f.write_str(message),
        }
    }
}

impl std::error::Error for DesktopError {}

pub type Outcome<T = ()> = Result<T, DesktopError>;

pub trait Desktop: Send {
    /// The active window: {"window", "app", "elements": [{"id", "role", "name",
    /// "value", "enabled", "focused", "password"}]}. Element ids stay valid until
    /// the next observe().
    fn observe(&mut self) -> Outcome<Value>;

    fn press(&mut self, element: i64) -> Outcome;

    /// Put text into the element, or type at the cursor when element is None.
    fn type_text(&mut self, element: Option<i64>, text: &str) -> Outcome;

    fn key(&mut self, keys: &str) -> Outcome;

    /// Open an app, file, folder or web address by name.
    fn open(&mut self, target: &str) -> Outcome;

    fn scroll(&mut self, direction: &str, amount: i64) -> Outcome;

    /// Wait (briefly) until the window stops changing after a command.
    fn settle(&mut self);

    /// The id of the element with this name on the last screen, if any.
    fn find(&mut self, name: &str) -> Option<i64>;
}

/// One call a `FakeDesktop` received.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Call {
    Press(i64),
    Type(Option<i64>, String),
    Key(String),
    Open(String),
    Scroll(String, i64),
}

/// One control of the pretend window.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FakeElement {
    pub id: i64,
    pub role: String,
    pub name: String,
    pub value: String,
    pub enabled: bool,
    pub focused: bool,
    pub password: bool,
    pub pressed: bool,
}

impl FakeElement {
    pub fn new(id: i64, role: &str, name: &str) -> Self {
        FakeElement {
            id,
            role: role.into(),
            name: name.into(),
            value: String::new(),
            enabled: true,
            focused: false,
            password: false,
            pressed: false,
        }
    }
}

/// The pretend computer's state; shared, so a test can look at it while the
/// companion's worker thread uses it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FakeState {
    pub window: String,
    pub app: String,
    pub elements: Vec<FakeElement>,
    pub calls: Vec<Call>,
    /// The next call fails with this message.
    pub fail_next: Option<String>,
}

/// A pretend computer: one window with a few controls. Records every call.
///
/// Typing into an edit sets its value; pressing sets `pressed`; opening
/// something changes the window title. Enough to exercise the client loop.
#[derive(Debug, Clone)]
pub struct FakeDesktop {
    pub state: Arc<Mutex<FakeState>>,
}

impl Default for FakeDesktop {
    fn default() -> Self {
        Self::new()
    }
}

impl FakeDesktop {
    pub fn new() -> Self {
        let mut editor = FakeElement::new(2, "document", "Text editor");
        editor.focused = true;
        let mut secret = FakeElement::new(4, "edit", "Secret");
        secret.password = true;
        secret.value = "hunter2".into();
        Self::with(
            "Untitled - Notepad",
            "notepad.exe",
            vec![FakeElement::new(1, "menu item", "File"), editor, FakeElement::new(3, "button", "Close"), secret],
        )
    }

    pub fn with(window: &str, app: &str, elements: Vec<FakeElement>) -> Self {
        FakeDesktop {
            state: Arc::new(Mutex::new(FakeState {
                window: window.into(),
                app: app.into(),
                elements,
                calls: Vec::new(),
                fail_next: None,
            })),
        }
    }

    pub fn calls(&self) -> Vec<Call> {
        self.lock().calls.clone()
    }

    pub fn fail_next(&self, message: &str) {
        self.lock().fail_next = Some(message.into());
    }

    fn lock(&self) -> std::sync::MutexGuard<'_, FakeState> {
        self.state.lock().unwrap_or_else(|e| e.into_inner())
    }
}

const GONE: &str = "That control is no longer on the screen.";

impl FakeState {
    fn record(&mut self, call: Call) -> Outcome {
        self.calls.push(call);
        match self.fail_next.take() {
            Some(message) => Err(DesktopError::Command(message)),
            None => Ok(()),
        }
    }

    fn element(&mut self, id: i64) -> Outcome<&mut FakeElement> {
        self.elements.iter_mut().find(|e| e.id == id).ok_or_else(|| DesktopError::command(GONE))
    }
}

impl Desktop for FakeDesktop {
    fn observe(&mut self) -> Outcome<Value> {
        let state = self.lock();
        let elements: Vec<Value> = state
            .elements
            .iter()
            .map(|e| {
                json!({
                    "id": e.id, "role": e.role, "name": e.name,
                    "value": if e.password { "" } else { e.value.as_str() },
                    "enabled": e.enabled, "focused": e.focused, "password": e.password,
                })
            })
            .collect();
        Ok(json!({"window": state.window, "app": state.app, "elements": elements}))
    }

    fn press(&mut self, element: i64) -> Outcome {
        let mut state = self.lock();
        state.record(Call::Press(element))?;
        state.element(element)?.pressed = true;
        Ok(())
    }

    fn type_text(&mut self, element: Option<i64>, text: &str) -> Outcome {
        let mut state = self.lock();
        state.record(Call::Type(element, text.to_string()))?;
        match element {
            None => {
                if let Some(target) = state.elements.iter_mut().find(|e| e.focused) {
                    target.value.push_str(text);
                }
            }
            Some(id) => state.element(id)?.value = text.to_string(),
        }
        Ok(())
    }

    fn key(&mut self, keys: &str) -> Outcome {
        // The same validation as the real desktop.
        parse_keys(keys).map_err(|e| DesktopError::Other(e.to_string()))?;
        self.lock().record(Call::Key(keys.to_string()))
    }

    fn open(&mut self, target: &str) -> Outcome {
        let mut state = self.lock();
        state.record(Call::Open(target.to_string()))?;
        state.window = target.to_string();
        state.app = format!("{}.exe", target.to_lowercase());
        Ok(())
    }

    fn scroll(&mut self, direction: &str, amount: i64) -> Outcome {
        self.lock().record(Call::Scroll(direction.to_string(), amount))
    }

    fn settle(&mut self) {}

    fn find(&mut self, name: &str) -> Option<i64> {
        let wanted = casefold(name.trim());
        self.lock().elements.iter().find(|e| casefold(&e.name) == wanted).map(|e| e.id)
    }
}
