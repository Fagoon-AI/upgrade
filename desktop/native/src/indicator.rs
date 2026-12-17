//! The on-screen indicator: what it shows, decided here from the brain's
//! messages (pure, tested anywhere). How it is drawn is in `indicator_draw`;
//! the window is `win::overlay`.
//!
//! Hidden in standby. It appears while the assistant is listening for a
//! request, thinking, acting or speaking, with one line of text: what was
//! heard, the step that is running, or the outcome.

use std::time::{Duration, Instant};

use serde_json::Value;

/// How long the outcome stays on the screen after a request ends.
pub const LINGER: Duration = Duration::from_millis(4000);
/// The caption is one line; longer text is cut to this many characters.
pub const MAX_CAPTION: usize = 110;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Phase {
    /// Standby: nothing on the screen.
    Hidden,
    /// Taking a request (awake after the wake word or a tap, or the talk keys are held).
    Listening,
    Thinking,
    Acting,
    Speaking,
    /// A question is open ("Allow it?").
    Waiting,
    /// The request just ended; its outcome is shown for a moment.
    Done,
}

impl Phase {
    pub fn name(self) -> &'static str {
        match self {
            Phase::Hidden => "hidden",
            Phase::Listening => "listening",
            Phase::Thinking => "thinking",
            Phase::Acting => "acting",
            Phase::Speaking => "speaking",
            Phase::Waiting => "waiting",
            Phase::Done => "done",
        }
    }
}

/// What the indicator shows right now.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct View {
    pub phase: Phase,
    pub caption: String,
}

impl View {
    pub fn hidden() -> Self {
        View { phase: Phase::Hidden, caption: String::new() }
    }
}

/// Something that can show a `View` (the overlay window; a recorder in tests).
pub trait Display: Send {
    fn show(&mut self, view: &View);
}

/// One line, without line breaks, cut to `MAX_CAPTION` characters.
pub fn one_line(text: &str) -> String {
    let flat = text.split_whitespace().collect::<Vec<_>>().join(" ");
    if flat.chars().count() <= MAX_CAPTION {
        return flat;
    }
    let mut cut: String = flat.chars().take(MAX_CAPTION - 1).collect();
    cut.truncate(cut.trim_end().len());
    cut.push('…');
    cut
}

/// Follows the brain's messages and says what to show.
#[derive(Debug, Clone)]
pub struct Model {
    status: String,
    awake: bool,
    recording: bool,
    caption: String,
    linger_until: Option<Instant>,
}

impl Default for Model {
    fn default() -> Self {
        Self::new()
    }
}

impl Model {
    pub fn new() -> Self {
        Model { status: "idle".into(), awake: false, recording: false, caption: String::new(), linger_until: None }
    }

    /// The connection is gone: back to nothing.
    pub fn reset(&mut self) {
        *self = Self::new();
    }

    /// The talk keys went down (true) or came up (false).
    pub fn set_recording(&mut self, recording: bool) {
        if recording && !self.recording {
            self.caption.clear();
            self.linger_until = None;
        }
        self.recording = recording;
    }

    /// One message from the brain.
    pub fn on_message(&mut self, data: &Value, now: Instant) {
        let text = |key: &str| data.get(key).and_then(Value::as_str).unwrap_or("");
        match text("type") {
            "status" => {
                let state = text("state");
                if state != "idle" && self.status == "idle" {
                    self.linger_until = None;
                }
                self.status = state.to_string();
            }
            "listening" => {
                let awake = text("mode") == "awake" && text("source") == "computer";
                if awake && !self.awake {
                    self.caption.clear();
                    self.linger_until = None;
                }
                self.awake = awake;
            }
            "transcript" => {
                if !text("text").trim().is_empty() {
                    self.caption = format!("“{}”", text("text").trim());
                }
            }
            "step" => {
                if text("state") == "running" && !text("command").trim().is_empty() {
                    self.caption = text("command").to_string();
                }
            }
            "confirm" => {
                if !text("command").trim().is_empty() {
                    self.caption = format!("Allow: {}?", text("command").trim());
                }
            }
            "say" => {
                if !text("text").trim().is_empty() {
                    self.caption = text("text").to_string();
                }
            }
            "done" => {
                if !text("summary").trim().is_empty() {
                    self.caption = text("summary").to_string();
                }
                self.linger_until = Some(now + LINGER);
            }
            "error" => {
                if !text("message").trim().is_empty() {
                    self.caption = text("message").to_string();
                }
                self.linger_until = Some(now + LINGER);
            }
            _ => {}
        }
    }

    pub fn view(&self, now: Instant) -> View {
        let phase = if self.recording {
            Phase::Listening
        } else {
            match self.status.as_str() {
                "thinking" => Phase::Thinking,
                "acting" => Phase::Acting,
                "speaking" => Phase::Speaking,
                "waiting" => Phase::Waiting,
                "listening" => Phase::Listening,
                _ if self.awake => Phase::Listening,
                _ if self.linger_until.is_some_and(|until| now < until) => Phase::Done,
                _ => Phase::Hidden,
            }
        };
        let caption = match phase {
            Phase::Hidden => String::new(),
            _ if !self.caption.trim().is_empty() => one_line(&self.caption),
            Phase::Listening => "Listening…".into(),
            Phase::Thinking => "Thinking…".into(),
            Phase::Acting => "Working…".into(),
            Phase::Waiting => "Waiting for your OK".into(),
            Phase::Done => "Done".into(),
            Phase::Speaking => String::new(),
        };
        View { phase, caption }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn hidden_in_standby_and_shown_while_working() {
        let now = Instant::now();
        let mut model = Model::new();
        assert_eq!(model.view(now), View::hidden());
        model.on_message(&json!({"type": "listening", "mode": "standby", "source": "computer"}), now);
        assert_eq!(model.view(now).phase, Phase::Hidden);
        model.on_message(&json!({"type": "listening", "mode": "awake", "source": "computer"}), now);
        assert_eq!(model.view(now), View { phase: Phase::Listening, caption: "Listening…".into() });
        model.on_message(&json!({"type": "transcript", "text": "open notepad", "source": "voice"}), now);
        model.on_message(&json!({"type": "listening", "mode": "standby", "source": "computer"}), now);
        model.on_message(&json!({"type": "status", "state": "thinking"}), now);
        assert_eq!(model.view(now), View { phase: Phase::Thinking, caption: "“open notepad”".into() });
        model.on_message(&json!({"type": "status", "state": "acting"}), now);
        model.on_message(&json!({"type": "step", "n": 1, "command": "open \"notepad\"", "state": "running"}), now);
        assert_eq!(model.view(now), View { phase: Phase::Acting, caption: "open \"notepad\"".into() });
        model.on_message(&json!({"type": "step", "n": 1, "command": "open \"notepad\"", "state": "done"}), now);
        model.on_message(&json!({"type": "done", "ok": true, "summary": "Opened Notepad."}), now);
        model.on_message(&json!({"type": "status", "state": "idle"}), now);
        assert_eq!(model.view(now), View { phase: Phase::Done, caption: "Opened Notepad.".into() });
        assert_eq!(model.view(now + LINGER), View::hidden());
    }

    #[test]
    fn a_viewer_listening_is_not_shown_here_and_the_talk_keys_are() {
        let now = Instant::now();
        let mut model = Model::new();
        model.on_message(&json!({"type": "listening", "mode": "awake", "source": "viewer"}), now);
        assert_eq!(model.view(now).phase, Phase::Hidden);
        model.set_recording(true);
        assert_eq!(model.view(now), View { phase: Phase::Listening, caption: "Listening…".into() });
        model.set_recording(false);
        assert_eq!(model.view(now).phase, Phase::Hidden);
    }

    #[test]
    fn the_caption_is_one_short_line() {
        assert_eq!(one_line("  two\n lines\there "), "two lines here");
        let long = "word ".repeat(60);
        let cut = one_line(&long);
        assert_eq!(cut.chars().count() <= MAX_CAPTION, true);
        assert!(cut.ends_with('…'));
        let now = Instant::now();
        let mut model = Model::new();
        model.on_message(&json!({"type": "status", "state": "speaking"}), now);
        model.on_message(&json!({"type": "say", "text": "Hello\nthere", "audio": true}), now);
        assert_eq!(model.view(now), View { phase: Phase::Speaking, caption: "Hello there".into() });
    }
}
