//! Small Windows helpers the other modules share.

use windows::core::PWSTR;
use windows::Win32::System::Com::{CoInitializeEx, COINIT_MULTITHREADED};
use windows::Win32::System::SystemInformation::{ComputerNamePhysicalDnsHostname, GetComputerNameExW};

/// A string as Windows wants it: UTF-16 with a closing zero.
pub fn wide(text: &str) -> Vec<u16> {
    text.encode_utf16().chain(std::iter::once(0)).collect()
}

/// The text in a UTF-16 buffer, up to its first zero.
pub fn from_wide(buffer: &[u16]) -> String {
    let end = buffer.iter().position(|&unit| unit == 0).unwrap_or(buffer.len());
    String::from_utf16_lossy(&buffer[..end])
}

/// This computer's name, as Windows shows it.
pub fn computer_name() -> Option<String> {
    let mut size = 0u32;
    unsafe {
        // The first call only says how long the name is.
        let _ = GetComputerNameExW(ComputerNamePhysicalDnsHostname, None, &mut size);
        if size == 0 {
            return None;
        }
        let mut buffer = vec![0u16; size as usize + 1];
        GetComputerNameExW(ComputerNamePhysicalDnsHostname, Some(PWSTR(buffer.as_mut_ptr())), &mut size).ok()?;
        Some(from_wide(&buffer))
    }
}

/// Join the multithreaded apartment on this thread. Calling it again is harmless.
pub fn join_mta() {
    unsafe {
        let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
    }
}

/// A COM object that travels to another thread.
///
/// Every thread that touches one has joined the multithreaded apartment
/// (`join_mta`), where an object may be called from any thread.
pub struct Mta<T>(T);

unsafe impl<T> Send for Mta<T> {}

impl<T> Mta<T> {
    pub fn new(value: T) -> Self {
        Mta(value)
    }

    /// A method, not the field: a closure that calls it captures the whole
    /// wrapper (which may cross threads), not the object inside.
    pub fn get(&self) -> &T {
        &self.0
    }
}
