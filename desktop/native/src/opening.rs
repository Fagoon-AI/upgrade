//! Working out what `open "name"` means: a web address, a file or folder, or an app.
//!
//! Pure logic (the file-system check, the environment and the app index are
//! passed in), tested on any OS. A port of
//! `desktop/companion/upgrade_companion/opening.py` with the same rules, in
//! the same order; the patterns that file writes as regular expressions are
//! spelled out as small matchers here.

use std::path::{Path, PathBuf};

use crate::difflib;

/// Only these may be handed to the shell as an address.
pub const ALLOWED_SCHEMES: [&str; 4] = ["http://", "https://", "mailto:", "ms-settings:"];

/// "notes.txt" is a file, not the site notes.txt.
const FILE_EXTENSIONS: &[&str] = &[
    "txt", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "pdf", "csv", "json", "xml", "yaml", "yml", "md", "log",
    "ini", "cfg", "conf", "bat", "cmd", "ps1", "exe", "msi", "lnk", "png", "jpg", "jpeg", "gif", "bmp", "svg",
    "webp", "ico", "mp3", "wav", "flac", "mp4", "mkv", "mov", "avi", "zip", "rar", "7z", "tar", "gz", "py", "js",
    "ts", "html", "htm", "css", "c", "h", "cpp", "cs", "java", "go", "rs", "rb", "php", "sh", "sql", "db", "bak",
    "tmp", "rtf", "odt", "ods", "epub",
];

/// Folders people name out loud -> folder under the user's profile.
const KNOWN_FOLDERS: &[(&str, &str)] = &[
    ("desktop", "Desktop"), ("documents", "Documents"), ("my documents", "Documents"), ("downloads", "Downloads"),
    ("pictures", "Pictures"), ("photos", "Pictures"), ("music", "Music"), ("videos", "Videos"),
];

/// Apps every Windows has, by the names people use -> what to launch.
/// Used when the Start menu index has no match (or could not be read).
const BUILTIN_APPS: &[(&str, &str)] = &[
    ("notepad", "notepad.exe"), ("calculator", "calc.exe"), ("calc", "calc.exe"), ("paint", "mspaint.exe"),
    ("file explorer", "explorer.exe"), ("explorer", "explorer.exe"), ("files", "explorer.exe"),
    ("command prompt", "cmd.exe"), ("cmd", "cmd.exe"), ("powershell", "powershell.exe"), ("terminal", "wt.exe"),
    ("task manager", "taskmgr.exe"), ("control panel", "control.exe"), ("settings", "ms-settings:"),
    ("snipping tool", "snippingtool.exe"), ("wordpad", "write.exe"), ("registry editor", "regedit.exe"),
    ("edge", "msedge.exe"), ("microsoft edge", "msedge.exe"), ("chrome", "chrome.exe"),
    ("google chrome", "chrome.exe"), ("firefox", "firefox.exe"), ("word", "winword.exe"), ("excel", "excel.exe"),
    ("powerpoint", "powerpnt.exe"), ("outlook", "outlook.exe"), ("onenote", "onenote.exe"),
    ("teams", "ms-teams.exe"), ("vs code", "code"), ("visual studio code", "code"), ("spotify", "spotify.exe"),
];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Url,
    Path,
    App,
}

impl Kind {
    pub fn as_str(self) -> &'static str {
        match self {
            Kind::Url => "url",
            Kind::Path => "path",
            Kind::App => "app",
        }
    }
}

/// What a target is, and the address, the path, or the app name to look up.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Target {
    pub kind: Kind,
    pub value: String,
}

impl Target {
    fn new(kind: Kind, value: impl Into<String>) -> Self {
        Target { kind, value: value.into() }
    }
}

/// What `classify` needs to know about the computer.
pub struct Env<'a> {
    pub exists: &'a dyn Fn(&str) -> bool,
    pub home: PathBuf,
    pub var: &'a dyn Fn(&str) -> Option<String>,
    /// Windows path rules: `%NAME%` is a variable too.
    pub windows: bool,
}

impl Env<'_> {
    /// This computer: its files, its environment, the user's profile folder.
    pub fn system() -> Env<'static> {
        Env {
            exists: &|path: &str| Path::new(path).exists(),
            home: home_dir(),
            var: &|name: &str| std::env::var(name).ok(),
            windows: cfg!(windows),
        }
    }
}

/// The user's profile folder.
pub fn home_dir() -> PathBuf {
    let names: &[&str] = if cfg!(windows) { &["USERPROFILE", "HOME"] } else { &["HOME", "USERPROFILE"] };
    for name in names {
        if let Some(value) = std::env::var_os(name) {
            if !value.is_empty() {
                return PathBuf::from(value);
            }
        }
    }
    PathBuf::from(".")
}

/// Python's `str.casefold()`, near enough for names: lower case, plus the
/// letters whose folded form is not their lower-case form.
pub fn casefold(text: &str) -> String {
    let lower = text.to_lowercase();
    if lower.chars().any(|c| matches!(c, 'ß' | 'ς' | 'ſ')) {
        return lower.replace('ß', "ss").replace('ς', "σ").replace('ſ', "s");
    }
    lower
}

fn is_word(c: char) -> bool {
    c.is_alphanumeric() || c == '_'
}

/// Take "the ", "my ", "a " or "an " off the front and " app", " folder"... off the end, once.
fn strip_filler(text: &str) -> &str {
    let mut rest = text;
    for article in ["the", "my", "an", "a"] {
        if let Some(after) = rest.strip_prefix(article) {
            let trimmed = after.trim_start();
            if trimmed.len() < after.len() {
                rest = trimmed;
                break;
            }
        }
    }
    for word in ["app", "application", "program", "folder", "window"] {
        if let Some(before) = rest.strip_suffix(word) {
            let trimmed = before.trim_end();
            if trimmed.len() < before.len() {
                rest = trimmed;
                break;
            }
        }
    }
    rest
}

fn unquote(text: &str) -> &str {
    text.trim().trim_matches(|c| c == '"' || c == '\'').trim()
}

/// "the Calculator app" -> "calculator".
pub fn clean_name(name: &str) -> String {
    let spaced = unquote(name).split_whitespace().collect::<Vec<_>>().join(" ");
    let mut out = casefold(&spaced);
    loop {
        let next = strip_filler(&out).trim().to_string();
        if next == out {
            return out;
        }
        out = next;
    }
}

/// After a host: nothing, or a port, then nothing or a path, query or fragment
/// without spaces. (`(?::\d{1,5})?(?:[/?#]\S*)?$`)
fn port_and_path(rest: &str) -> bool {
    let mut rest = rest;
    if let Some(after) = rest.strip_prefix(':') {
        let digits = after.bytes().take_while(|b| b.is_ascii_digit()).count();
        if (1..=5).contains(&digits) {
            let tail = &after[digits..];
            if tail.is_empty() || tail.starts_with(['/', '?', '#']) {
                rest = tail;
            } else {
                return false;
            }
        } else {
            return false;
        }
    }
    rest.is_empty() || (rest.starts_with(['/', '?', '#']) && !rest.chars().any(char::is_whitespace))
}

/// localhost:3000, 127.0.0.1:8000/docs
fn is_local_address(text: &str) -> bool {
    let end = text.find([':', '/', '?', '#']).unwrap_or(text.len());
    let (host, rest) = text.split_at(end);
    let numbers = || {
        let parts: Vec<&str> = host.split('.').collect();
        parts.len() == 4 && parts.iter().all(|p| (1..=3).contains(&p.len()) && p.bytes().all(|b| b.is_ascii_digit()))
    };
    (host.eq_ignore_ascii_case("localhost") || numbers()) && port_and_path(rest)
}

/// A bare domain name ("docs.python.org/3"): its last label, or None.
fn domain_ending(text: &str) -> Option<&str> {
    let end = text.find(|c: char| !(c.is_ascii_alphanumeric() || c == '-' || c == '.')).unwrap_or(text.len());
    let (host, rest) = text.split_at(end);
    if !port_and_path(rest) {
        return None;
    }
    let mut labels: Vec<&str> = host.split('.').collect();
    let ending = labels.pop()?;
    if labels.is_empty() || !(2..=24).contains(&ending.len()) || !ending.bytes().all(|b| b.is_ascii_alphabetic()) {
        return None;
    }
    let label_ok = |label: &&str| {
        let bytes = label.as_bytes();
        (1..=63).contains(&bytes.len())
            && bytes[0].is_ascii_alphanumeric()
            && bytes[bytes.len() - 1].is_ascii_alphanumeric()
    };
    labels.iter().all(label_ok).then_some(ending)
}

/// Something with a scheme of two letters or more in front ("c:" is a drive).
fn has_scheme(lowered: &str) -> bool {
    let mut chars = lowered.chars();
    if !chars.next().is_some_and(|c| c.is_ascii_lowercase()) {
        return false;
    }
    let mut count = 0;
    for c in chars {
        if c.is_ascii_lowercase() || c.is_ascii_digit() || matches!(c, '+' | '.' | '-') {
            count += 1;
        } else {
            return c == ':' && count >= 1;
        }
    }
    false
}

/// Looks like a path: a drive, a share, ~, %NAME%, ./ or ../ in front, or a backslash anywhere.
fn pathlike(text: &str) -> bool {
    let chars: Vec<char> = text.chars().collect();
    let sep = |i: usize| matches!(chars.get(i), Some('\\') | Some('/'));
    if chars.len() >= 3 && chars[0].is_ascii_alphabetic() && chars[1] == ':' && sep(2) {
        return true;
    }
    if text.starts_with("\\\\") || text.starts_with('~') {
        return true;
    }
    if chars.first() == Some(&'%') {
        let name = chars[1..].iter().take_while(|c| is_word(**c)).count();
        if name >= 1 && chars.get(1 + name) == Some(&'%') {
            return true;
        }
    }
    if chars.first() == Some(&'.') && (sep(1) || (chars.get(1) == Some(&'.') && sep(2))) {
        return true;
    }
    text.contains('\\')
}

/// `~` and `~\rest` become the user's folder. (`~name`, another user's folder, is left alone.)
fn expand_user(text: &str, env: &Env) -> String {
    let Some(rest) = text.strip_prefix('~') else { return text.to_string() };
    if !(rest.is_empty() || rest.starts_with('/') || (env.windows && rest.starts_with('\\'))) {
        return text.to_string();
    }
    let home = if env.windows {
        (env.var)("USERPROFILE").or_else(|| {
            let path = (env.var)("HOMEPATH")?;
            Some(format!("{}{}", (env.var)("HOMEDRIVE").unwrap_or_default(), path))
        })
    } else {
        (env.var)("HOME").map(|h| if h.len() > 1 { h.trim_end_matches('/').to_string() } else { h })
    };
    match home {
        Some(home) => format!("{home}{rest}"),
        None => text.to_string(),
    }
}

/// `%NAME%` (Windows), `$NAME` and `${NAME}` become the variable's value; unknown ones stay as written.
fn expand_vars(text: &str, env: &Env) -> String {
    if !text.contains('$') && !(env.windows && text.contains('%')) {
        return text.to_string();
    }
    let chars: Vec<char> = text.chars().collect();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < chars.len() {
        let c = chars[i];
        if env.windows && c == '%' {
            if chars.get(i + 1) == Some(&'%') {
                out.push('%');
                i += 2;
                continue;
            }
            match chars[i + 1..].iter().position(|&x| x == '%') {
                Some(len) => {
                    let name: String = chars[i + 1..i + 1 + len].iter().collect();
                    match (env.var)(&name) {
                        Some(value) => out.push_str(&value),
                        None => {
                            out.push('%');
                            out.push_str(&name);
                            out.push('%');
                        }
                    }
                    i += len + 2;
                }
                None => {
                    out.extend(&chars[i..]);
                    break;
                }
            }
        } else if c == '$' {
            if chars.get(i + 1) == Some(&'{') {
                match chars[i + 2..].iter().position(|&x| x == '}') {
                    Some(len) => {
                        let name: String = chars[i + 2..i + 2 + len].iter().collect();
                        match (env.var)(&name) {
                            Some(value) => out.push_str(&value),
                            None => {
                                out.push_str("${");
                                out.push_str(&name);
                                out.push('}');
                            }
                        }
                        i += len + 3;
                    }
                    None => {
                        out.extend(&chars[i..]);
                        break;
                    }
                }
            } else {
                let len = chars[i + 1..].iter().take_while(|x| x.is_ascii_alphanumeric() || **x == '_').count();
                let name: String = chars[i + 1..i + 1 + len].iter().collect();
                match if name.is_empty() { None } else { (env.var)(&name) } {
                    Some(value) => out.push_str(&value),
                    None => {
                        out.push('$');
                        out.push_str(&name);
                    }
                }
                i += len + 1;
            }
        } else {
            out.push(c);
            i += 1;
        }
    }
    out
}

/// Decide what a spoken or typed target is. Order: an address with a scheme,
/// an existing path, a bare domain, a well-known folder or a file in one, else an app.
pub fn classify(target: &str, env: &Env) -> Target {
    let text = unquote(target);
    let lowered = text.to_lowercase();
    if is_local_address(text) {
        return Target::new(Kind::Url, format!("http://{text}"));
    }
    if has_scheme(&lowered) {
        // Something with a scheme. Only safe ones are opened; the rest is treated as an app name.
        if ALLOWED_SCHEMES.iter().any(|scheme| lowered.starts_with(scheme)) {
            return Target::new(Kind::Url, text);
        }
        return Target::new(Kind::App, clean_name(text));
    }
    if pathlike(text) {
        let expanded = expand_vars(&expand_user(text, env), env);
        if (env.exists)(&expanded) {
            return Target::new(Kind::Path, expanded);
        }
    }
    if lowered.starts_with("www.") && !text.contains(' ') {
        return Target::new(Kind::Url, format!("https://{text}"));
    }
    if let Some(ending) = domain_ending(text) {
        if !FILE_EXTENSIONS.contains(&ending.to_ascii_lowercase().as_str()) {
            return Target::new(Kind::Url, format!("https://{text}"));
        }
    }
    let name = clean_name(text);
    if let Some((_, folder)) = KNOWN_FOLDERS.iter().find(|(said, _)| *said == name) {
        let path = env.home.join(folder).to_string_lossy().into_owned();
        if (env.exists)(&path) {
            return Target::new(Kind::Path, path);
        }
    }
    if text.contains('.') && !text.contains('/') {
        // "notes.txt": look where people keep files.
        for folder in ["Desktop", "Documents", "Downloads"] {
            let candidate = env.home.join(folder).join(text).to_string_lossy().into_owned();
            if (env.exists)(&candidate) {
                return Target::new(Kind::Path, candidate);
            }
        }
    }
    Target::new(Kind::App, name)
}

/// The entry of `names` (app display names) that `name` most likely means, or None.
///
/// Exact match first, then a name that starts with it or contains it as whole
/// words ("word" -> "Word 2021", not "WordPad"... which only a longer query
/// matches), then a close spelling ("calculater").
pub fn match_app<'a, S: AsRef<str>>(name: &str, names: &'a [S]) -> Option<&'a str> {
    match_app_with_cutoff(name, names, 0.78)
}

pub fn match_app_with_cutoff<'a, S: AsRef<str>>(name: &str, names: &'a [S], cutoff: f64) -> Option<&'a str> {
    let wanted = clean_name(name);
    if wanted.is_empty() {
        return None;
    }
    // Cleaned name -> the first display name that cleans to it, in the order given.
    let mut cleaned: Vec<(String, &'a str)> = Vec::new();
    for original in names {
        let key = clean_name(original.as_ref());
        if !cleaned.iter().any(|(k, _)| *k == key) {
            cleaned.push((key, original.as_ref()));
        }
    }
    if let Some((_, original)) = cleaned.iter().find(|(k, _)| *k == wanted) {
        return Some(original);
    }
    let mut partial: Vec<&(String, &'a str)> = cleaned.iter().filter(|(k, _)| contains_words(k, &wanted)).collect();
    if !partial.is_empty() {
        // Prefer names that start with the query, then the shortest (least extra words).
        partial.sort_by(|a, b| {
            (!a.0.starts_with(&wanted), a.0.chars().count(), &a.0).cmp(&(!b.0.starts_with(&wanted), b.0.chars().count(), &b.0))
        });
        return Some(partial[0].1);
    }
    let keys: Vec<&str> = cleaned.iter().map(|(k, _)| k.as_str()).collect();
    let close = difflib::closest(&wanted, &keys, cutoff)?;
    cleaned.iter().find(|(k, _)| k == close).map(|(_, original)| *original)
}

/// Whether `text` contains `wanted` with no letter, digit or underscore right before or after it.
fn contains_words(text: &str, wanted: &str) -> bool {
    let mut from = 0;
    while let Some(found) = text[from..].find(wanted) {
        let start = from + found;
        let end = start + wanted.len();
        let before = text[..start].chars().next_back();
        let after = text[end..].chars().next();
        if !before.is_some_and(is_word) && !after.is_some_and(is_word) {
            return true;
        }
        from = start + text[start..].chars().next().map_or(1, char::len_utf8);
    }
    false
}

/// What to launch for a built-in Windows app name, if it is one.
pub fn builtin_app(name: &str) -> Option<&'static str> {
    let wanted = clean_name(name);
    if let Some((_, launch)) = BUILTIN_APPS.iter().find(|(said, _)| *said == wanted) {
        return Some(launch);
    }
    let keys: Vec<&str> = BUILTIN_APPS.iter().map(|(said, _)| *said).collect();
    let close = difflib::closest(&wanted, &keys, 0.85)?;
    BUILTIN_APPS.iter().find(|(said, _)| *said == close).map(|(_, launch)| *launch)
}
