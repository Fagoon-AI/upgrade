//! Working out what `open "name"` means: the cases of
//! `desktop/companion/tests/test_opening.py`, with the same expectations.

use std::collections::HashSet;
use std::path::PathBuf;

use upgrade_native::opening::{builtin_app, classify, clean_name, match_app, Env, Kind, Target};

const HOME: &str = "/home/someone";

fn target(kind: Kind, value: &str) -> Target {
    Target { kind, value: value.to_string() }
}

fn classify_with(text: &str, existing: &[&str]) -> Target {
    let existing: HashSet<String> = existing.iter().map(|s| s.to_string()).collect();
    let exists = move |path: &str| existing.contains(path);
    let var = |_: &str| None;
    classify(text, &Env { exists: &exists, home: PathBuf::from(HOME), var: &var, windows: true })
}

#[test]
fn web_addresses() {
    for (text, url) in [
        ("https://example.com/a?b=1", "https://example.com/a?b=1"),
        ("http://example.com", "http://example.com"),
        ("youtube.com", "https://youtube.com"),
        ("www.example.org/path", "https://www.example.org/path"),
        ("docs.python.org/3/library", "https://docs.python.org/3/library"),
        ("localhost:3000", "http://localhost:3000"),
        ("127.0.0.1:8000/docs", "http://127.0.0.1:8000/docs"),
        ("mailto:someone@example.com", "mailto:someone@example.com"),
        ("ms-settings:display", "ms-settings:display"),
    ] {
        assert_eq!(classify_with(text, &[]), target(Kind::Url, url), "{text}");
    }
}

#[test]
fn other_schemes_are_never_opened_as_addresses() {
    for text in ["javascript:alert(1)", "file:///c:/windows/system32/cmd.exe", "shell:startup", "ms-msdt:/id x"] {
        assert_eq!(classify_with(text, &[]).kind, Kind::App, "{text}");
    }
}

#[test]
fn file_names_are_not_websites() {
    assert_eq!(classify_with("notes.txt", &[]), target(Kind::App, "notes.txt"));
    assert_eq!(classify_with("report.pdf", &[]).kind, Kind::App);
    assert_eq!(classify_with("setup.exe", &[]).kind, Kind::App);
}

#[test]
fn existing_paths() {
    let existing = [r"C:\Users\me\notes.txt", r"\\server\share"];
    assert_eq!(classify_with(r"C:\Users\me\notes.txt", &existing), target(Kind::Path, r"C:\Users\me\notes.txt"));
    assert_eq!(classify_with(r"\\server\share", &existing).kind, Kind::Path);
    assert_eq!(classify_with(r"C:\missing\file.txt", &existing).kind, Kind::App); // falls through to a search
}

#[test]
fn known_folders_and_files_in_them() {
    let home = PathBuf::from(HOME);
    let downloads = home.join("Downloads").to_string_lossy().into_owned();
    let notes = home.join("Documents").join("notes.txt").to_string_lossy().into_owned();
    let existing = [downloads.as_str(), notes.as_str()];
    assert_eq!(classify_with("downloads", &existing), target(Kind::Path, &downloads));
    assert_eq!(classify_with("the Downloads folder", &existing), target(Kind::Path, &downloads));
    assert_eq!(classify_with("notes.txt", &existing), target(Kind::Path, &notes));
    assert_eq!(classify_with("pictures", &existing), target(Kind::App, "pictures")); // no such folder here
}

#[test]
fn app_names_are_cleaned() {
    assert_eq!(classify_with("Notepad", &[]), target(Kind::App, "notepad"));
    assert_eq!(classify_with("\"the Calculator app\"", &[]), target(Kind::App, "calculator"));
    assert_eq!(clean_name("  My  Spotify application "), "spotify");
}

const APPS: [&str; 11] = [
    "Notepad", "Calculator", "Word", "WordPad", "Microsoft Edge", "Google Chrome", "Visual Studio Code", "Excel",
    "Paint", "Snipping Tool", "File Explorer",
];

#[test]
fn match_app_finds_what_was_said() {
    for (said, app) in [
        ("notepad", "Notepad"),
        ("NOTEPAD", "Notepad"),
        ("the calculator app", "Calculator"),
        ("word", "Word"), // exact, not WordPad
        ("wordpad", "WordPad"),
        ("edge", "Microsoft Edge"), // a whole word of a longer name
        ("chrome", "Google Chrome"),
        ("visual studio", "Visual Studio Code"),
        ("calculater", "Calculator"), // a spelling slip
        ("explorer", "File Explorer"),
    ] {
        assert_eq!(match_app(said, &APPS), Some(app), "{said}");
    }
}

#[test]
fn match_app_no_match() {
    for said in ["photoshop", "pad", "", "x"] {
        assert_eq!(match_app(said, &APPS), None, "{said:?}");
    }
}

#[test]
fn match_prefers_the_shortest_name_that_starts_with_it() {
    let names = ["Visual Studio Installer", "Visual Studio 2022", "Blend for Visual Studio"];
    assert_eq!(match_app("visual studio", &names), Some("Visual Studio 2022"));
}

#[test]
fn builtin_apps() {
    assert_eq!(builtin_app("Calculator"), Some("calc.exe"));
    assert_eq!(builtin_app("the settings app"), Some("ms-settings:"));
    assert_eq!(builtin_app("task manager"), Some("taskmgr.exe"));
    assert_eq!(builtin_app("minecraft"), None);
}

#[test]
fn variables_and_the_home_folder_are_filled_in() {
    let exists = |path: &str| path == r"C:\Users\me\Desktop\a.txt" || path == r"C:\Users\me";
    let var = |name: &str| match name {
        "USERPROFILE" => Some(r"C:\Users\me".to_string()),
        _ => None,
    };
    let env = Env { exists: &exists, home: PathBuf::from(r"C:\Users\me"), var: &var, windows: true };
    assert_eq!(classify(r"%USERPROFILE%\Desktop\a.txt", &env), target(Kind::Path, r"C:\Users\me\Desktop\a.txt"));
    assert_eq!(classify(r"~\Desktop\a.txt", &env), target(Kind::Path, r"C:\Users\me\Desktop\a.txt"));
    assert_eq!(classify("~", &env), target(Kind::Path, r"C:\Users\me"));
    assert_eq!(classify(r"%NOSUCH%\a.txt", &env).kind, Kind::App);
}
