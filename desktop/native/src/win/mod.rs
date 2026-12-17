//! The Windows calls: everything here builds only for Windows.
//!
//! The logic these modules carry out (which controls to show, which key
//! events type a text, when the talk keys count as held) lives in the
//! portable modules beside this one and is tested on any system. What is
//! here has been compiled for Windows but not yet run on a Windows machine:
//! `upgrade doctor` checks each part on the computer it runs on.

pub mod audio;
pub mod confirm;
pub mod desktop;
pub mod doctor;
pub mod hotkey;
pub mod input;
pub mod overlay;
pub mod system;
