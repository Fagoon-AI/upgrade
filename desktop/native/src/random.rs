//! Random bytes from the operating system, and the two text forms the desktop
//! app's secrets use.

/// Fill `buffer` with random bytes from the operating system's generator.
pub fn fill(buffer: &mut [u8]) -> Result<(), String> {
    #[cfg(windows)]
    {
        use windows::Win32::Security::Cryptography::{BCryptGenRandom, BCRYPT_USE_SYSTEM_PREFERRED_RNG};
        // SAFETY: the buffer is valid for its whole length for the duration of the call.
        let status = unsafe { BCryptGenRandom(None, buffer, BCRYPT_USE_SYSTEM_PREFERRED_RNG) };
        if status.is_ok() {
            Ok(())
        } else {
            Err(format!("Windows could not make random numbers ({status:?})"))
        }
    }
    #[cfg(not(windows))]
    {
        use std::io::Read;
        std::fs::File::open("/dev/urandom").and_then(|mut f| f.read_exact(buffer)).map_err(|e| format!("could not read /dev/urandom: {e}"))
    }
}

const URL_SAFE: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";

/// Base64 with the URL-safe alphabet ("-" and "_"), with or without the "=" padding.
pub fn base64_url(bytes: &[u8], padding: bool) -> String {
    let mut out = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for chunk in bytes.chunks(3) {
        let n = (chunk[0] as u32) << 16 | (*chunk.get(1).unwrap_or(&0) as u32) << 8 | *chunk.get(2).unwrap_or(&0) as u32;
        out.push(URL_SAFE[(n >> 18) as usize & 63] as char);
        out.push(URL_SAFE[(n >> 12) as usize & 63] as char);
        if chunk.len() > 1 {
            out.push(URL_SAFE[(n >> 6) as usize & 63] as char);
        } else if padding {
            out.push('=');
        }
        if chunk.len() > 2 {
            out.push(URL_SAFE[n as usize & 63] as char);
        } else if padding {
            out.push('=');
        }
    }
    out
}

/// Python's `secrets.token_urlsafe(n)`: `n` random bytes as URL-safe text, no padding.
pub fn token_urlsafe(bytes: usize) -> Result<String, String> {
    let mut buffer = vec![0u8; bytes];
    fill(&mut buffer)?;
    Ok(base64_url(&buffer, false))
}

/// A new key in the form `cryptography.fernet.Fernet.generate_key()` makes:
/// 32 random bytes as URL-safe base64 with padding.
pub fn fernet_key() -> Result<String, String> {
    let mut buffer = [0u8; 32];
    fill(&mut buffer)?;
    Ok(base64_url(&buffer, true))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn base64_matches_pythons() {
        // base64.urlsafe_b64encode(...) in Python
        assert_eq!(base64_url(b"", true), "");
        assert_eq!(base64_url(b"f", true), "Zg==");
        assert_eq!(base64_url(b"fo", true), "Zm8=");
        assert_eq!(base64_url(b"foo", true), "Zm9v");
        assert_eq!(base64_url(b"foob", false), "Zm9vYg");
        assert_eq!(base64_url(&[0xfb, 0xff, 0xfe], true), "-__-");
    }

    #[test]
    fn secrets_have_the_length_pythons_have_and_differ() {
        let a = token_urlsafe(32).unwrap();
        let b = token_urlsafe(32).unwrap();
        assert_eq!(a.len(), 43);
        assert_ne!(a, b);
        assert_eq!(token_urlsafe(24).unwrap().len(), 32);
        assert_eq!(token_urlsafe(48).unwrap().len(), 64);
        let key = fernet_key().unwrap();
        assert_eq!(key.len(), 44);
        assert!(key.ends_with('='));
    }
}
