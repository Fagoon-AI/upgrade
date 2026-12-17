//! Asking the user before a risky action.
//!
//! The same question is shown in the web app; whichever is answered first
//! counts, and the box is closed when it is no longer needed. The box itself
//! is `win::confirm::ConfirmBox`; the wording is here (pure). A port of
//! `desktop/companion/upgrade_companion/confirm.py`.

pub const TITLE: &str = "Upgrade needs your OK";

/// The text of the Yes/No box.
pub fn question(command: &str, reason: &str) -> String {
    let mut lines = vec!["Upgrade wants to:".to_string(), String::new(), format!("    {command}")];
    if !reason.is_empty() {
        lines.push(String::new());
        lines.push(if reason.ends_with('.') { format!("This {reason}") } else { format!("This {reason}.") });
    }
    lines.push(String::new());
    lines.push("Allow it?".to_string());
    lines.join("\n")
}

/// Called with the question's id and the answer, from the box's thread.
pub type Answer = Box<dyn FnOnce(String, bool) + Send>;

/// One question at a time. `ask` returns at once; the answer arrives through
/// `on_answer` unless the box was dismissed first.
pub trait Confirm: Send {
    fn ask(&mut self, id: &str, command: &str, reason: &str, on_answer: Answer);
    /// Close the open box(es): the question was answered elsewhere or no longer matters.
    fn dismiss(&mut self, id: Option<&str>);
}

#[cfg(test)]
mod tests {
    use super::question;

    #[test]
    fn the_question_names_the_action_and_the_reason() {
        assert_eq!(
            question("press \"Send\"", "sends a message"),
            "Upgrade wants to:\n\n    press \"Send\"\n\nThis sends a message.\n\nAllow it?"
        );
        assert_eq!(question("key alt+f4", "closes the window."), "Upgrade wants to:\n\n    key alt+f4\n\nThis closes the window.\n\nAllow it?");
        assert_eq!(question("open notepad", ""), "Upgrade wants to:\n\n    open notepad\n\nAllow it?");
    }
}
