//! The Live protocol, as far as the computer client needs it.
//!
//! Mirrors `src/services/live/protocol.py` (the companion ships without the
//! backend code): one WebSocket to /api/v1/live/session, text frames are JSON
//! objects with a "type", binary frames are audio (PCM, 16-bit signed
//! little-endian, mono).

/// The protocol version this client speaks. Version 2 added hands-free
/// listening (`listen.start`, `listen.stop`, `wake`, `listening`) and the
/// assistant's profile.
pub const VERSION: u32 = 2;
/// Samples per second of the microphone audio the brain expects.
pub const SAMPLE_RATE: u32 = 16000;
/// A question nobody answers counts as "no" after this many seconds.
pub const CONFIRM_TIMEOUT: f64 = 60.0;

pub const DEFAULT_SERVER: &str = "ws://127.0.0.1:8000/api/v1/live/session";

/// The largest message accepted from the brain.
pub const MAX_MESSAGE: usize = 8 * 1024 * 1024;
