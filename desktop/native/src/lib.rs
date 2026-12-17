//! Upgrade's native program: the desktop launcher and the Live companion.
//!
//! Everything that is not a Windows call lives in these modules and is tested
//! on any system; the Windows calls are in `win`, which only Windows builds.

pub mod audio;
pub mod client;
pub mod clock;
pub mod commands;
pub mod confirm;
pub mod desktop;
pub mod difflib;
pub mod hotkey;
pub mod indicator;
pub mod input;
pub mod keys;
pub mod logging;
pub mod opening;
pub mod protocol;
pub mod random;
pub mod screen;

#[cfg(windows)]
pub mod win;
