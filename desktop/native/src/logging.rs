//! The companion's log: one line per event, in the shape the Python
//! companion's log has ("2026-01-31 14:05:09,123 INFO companion.client: ..."),
//! to the console or to a file.

use std::fs::{File, OpenOptions};
use std::io::Write;
use std::path::Path;
use std::sync::atomic::{AtomicU8, Ordering};
use std::sync::Mutex;

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Level {
    Debug = 10,
    Info = 20,
    Warning = 30,
    Error = 40,
}

impl Level {
    fn name(self) -> &'static str {
        match self {
            Level::Debug => "DEBUG",
            Level::Info => "INFO",
            Level::Warning => "WARNING",
            Level::Error => "ERROR",
        }
    }

    /// "debug", "INFO", "warn"... as given on the command line.
    pub fn parse(name: &str) -> Option<Level> {
        Some(match name.trim().to_ascii_uppercase().as_str() {
            "DEBUG" => Level::Debug,
            "INFO" => Level::Info,
            "WARNING" | "WARN" => Level::Warning,
            "ERROR" | "CRITICAL" => Level::Error,
            _ => return None,
        })
    }
}

static LEVEL: AtomicU8 = AtomicU8::new(Level::Info as u8);
static FILE: Mutex<Option<File>> = Mutex::new(None);

pub fn set_level(level: Level) {
    LEVEL.store(level as u8, Ordering::Relaxed);
}

/// Write the log to this file (added to, never cleared) instead of the console.
pub fn to_file(path: &Path) -> std::io::Result<()> {
    let file = OpenOptions::new().create(true).append(true).open(path)?;
    *FILE.lock().unwrap_or_else(|e| e.into_inner()) = Some(file);
    Ok(())
}

pub fn enabled(level: Level) -> bool {
    level as u8 >= LEVEL.load(Ordering::Relaxed)
}

pub fn log(level: Level, target: &str, message: &str) {
    if !enabled(level) {
        return;
    }
    let t = crate::clock::local_now();
    let line = format!(
        "{:04}-{:02}-{:02} {:02}:{:02}:{:02},{:03} {} {}: {}",
        t.year, t.month, t.day, t.hour, t.minute, t.second, t.millisecond, level.name(), target, message
    );
    let mut file = FILE.lock().unwrap_or_else(|e| e.into_inner());
    match file.as_mut() {
        Some(file) => {
            let _ = writeln!(file, "{line}");
        }
        // println!, not a direct write: the test harness captures it.
        None => println!("{line}"),
    }
}

pub fn debug(target: &str, message: &str) {
    log(Level::Debug, target, message);
}

pub fn info(target: &str, message: &str) {
    log(Level::Info, target, message);
}

pub fn warn(target: &str, message: &str) {
    log(Level::Warning, target, message);
}

pub fn error(target: &str, message: &str) {
    log(Level::Error, target, message);
}
