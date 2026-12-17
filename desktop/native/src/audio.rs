//! Microphone and speaker. Audio is PCM: 16-bit signed little-endian, mono.
//!
//! The framing helpers, the player's queueing and the stand-in devices are
//! pure and tested anywhere; the real devices are in `win::audio`. A port of
//! `desktop/companion/upgrade_companion/audio.py`, plus what hands-free
//! listening needs: a chime made here (no sound file) and a microphone that
//! plays a WAV file, for tests.

use std::path::Path;
use std::sync::atomic::{AtomicBool, AtomicU64, AtomicUsize, Ordering};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, Sender};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use crate::logging as log;
use crate::protocol::SAMPLE_RATE;

pub const CHUNK_MS: u32 = 100;
/// A held recording is cut off after this long (a key that got stuck).
pub const MAX_RECORDING_SECONDS: u32 = 120;

/// Bytes of one chunk: `ms` milliseconds of 16-bit mono at `rate`.
pub fn chunk_bytes(rate: u32, ms: u32) -> usize {
    (rate * ms / 1000 * 2) as usize
}

/// Split PCM into pieces of `size` bytes (an even number); the last may be shorter.
pub fn frames(pcm: &[u8], size: usize) -> Result<std::slice::Chunks<'_, u8>, String> {
    if size == 0 || size % 2 != 0 {
        return Err("frame size must be a positive even number of bytes".into());
    }
    Ok(pcm.chunks(size))
}

/// WebSocket frames can split a 16-bit sample in two; this hands back whole samples.
#[derive(Debug, Default)]
pub struct SampleAligner {
    odd: Option<u8>,
}

impl SampleAligner {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn feed(&mut self, data: &[u8]) -> Vec<u8> {
        let mut whole = Vec::with_capacity(data.len() + 1);
        whole.extend(self.odd.take());
        whole.extend_from_slice(data);
        if whole.len() % 2 == 1 {
            self.odd = whole.pop();
        }
        whole
    }

    pub fn reset(&mut self) {
        self.odd = None;
    }
}

/// The loudest sample (0..32768): a quick "is the microphone hearing anything".
pub fn peak(pcm: &[u8]) -> i32 {
    pcm.chunks_exact(2).map(|s| (i16::from_le_bytes([s[0], s[1]]) as i32).abs()).max().unwrap_or(0)
}

/// Where microphone audio goes: called with each chunk, on the audio thread.
pub type ChunkSink = Box<dyn FnMut(Vec<u8>) + Send>;

pub trait Microphone: Send {
    /// Samples per second of what it records.
    fn rate(&self) -> u32;
    /// Record until `stop`, handing each chunk to `on_chunk`. Nothing new starts while recording.
    fn start(&mut self, on_chunk: ChunkSink) -> Result<(), String>;
    fn stop(&mut self);
    fn recording(&self) -> bool;
}

/// Plays speech as it arrives: begin(rate), feed(bytes)..., end(). stop() cuts it off.
pub trait Speaker: Send {
    fn begin(&mut self, rate: u32);
    fn feed(&mut self, data: &[u8]);
    /// No more audio is coming; what is queued still plays.
    fn end(&mut self);
    /// Stop playing now.
    fn stop(&mut self);
    /// Whether something is still playing.
    fn active(&self) -> bool;
}

// --- the devices under the microphone and the speaker ---

/// An open recording stream.
pub trait InputStream: Send {
    fn start(&mut self) -> Result<(), String>;
    /// Stop and release the device.
    fn close(&mut self);
}

/// Something that can record: 16-bit mono at `rate`, `block_frames` samples per chunk.
pub trait InputDevice: Send {
    fn open(&self, rate: u32, block_frames: usize, on_chunk: ChunkSink) -> Result<Box<dyn InputStream>, String>;
}

/// An open playback stream.
pub trait OutputStream: Send {
    /// Play this (blocks while the device is busy with what came before).
    fn write(&mut self, pcm: &[u8]) -> Result<(), String>;
    /// Let what was written play out, then release the device.
    fn finish(&mut self);
    /// Drop what has not played yet and release the device.
    fn abort(&mut self);
}

/// Something that can play 16-bit mono at a given rate.
pub trait OutputDevice: Send + Sync {
    fn open(&self, rate: u32) -> Result<Box<dyn OutputStream>, String>;
}

/// Records while started and hands each chunk on.
pub struct DeviceMicrophone {
    rate: u32,
    device: Box<dyn InputDevice>,
    stream: Option<Box<dyn InputStream>>,
}

impl DeviceMicrophone {
    pub fn new(device: Box<dyn InputDevice>) -> Self {
        DeviceMicrophone { rate: SAMPLE_RATE, device, stream: None }
    }
}

impl Microphone for DeviceMicrophone {
    fn rate(&self) -> u32 {
        self.rate
    }

    fn start(&mut self, on_chunk: ChunkSink) -> Result<(), String> {
        if self.stream.is_some() {
            return Ok(());
        }
        let mut stream = self.device.open(self.rate, (self.rate * CHUNK_MS / 1000) as usize, on_chunk)?;
        if let Err(e) = stream.start() {
            stream.close();
            return Err(e);
        }
        self.stream = Some(stream);
        Ok(())
    }

    fn stop(&mut self) {
        if let Some(mut stream) = self.stream.take() {
            stream.close();
        }
    }

    fn recording(&self) -> bool {
        self.stream.is_some()
    }
}

impl Drop for DeviceMicrophone {
    fn drop(&mut self) {
        self.stop();
    }
}

/// Plays through an output device on its own thread, so feeding never waits for the sound.
pub struct DeviceSpeaker {
    device: Arc<dyn OutputDevice>,
    queue: Option<Sender<Option<Vec<u8>>>>,
    playing: Option<Arc<AtomicBool>>,
    finished: Option<Receiver<()>>,
    generation: Arc<AtomicU64>,
    aligner: SampleAligner,
}

impl DeviceSpeaker {
    pub fn new(device: Arc<dyn OutputDevice>) -> Self {
        DeviceSpeaker {
            device,
            queue: None,
            playing: None,
            finished: None,
            generation: Arc::new(AtomicU64::new(0)),
            aligner: SampleAligner::new(),
        }
    }
}

fn play(device: Arc<dyn OutputDevice>, rate: u32, source: Receiver<Option<Vec<u8>>>, mine: u64, generation: Arc<AtomicU64>) {
    let mut stream = match device.open(rate) {
        Ok(stream) => stream,
        Err(e) => {
            // No speaker: speech is shown as text anyway.
            log::warn("companion.audio", &format!("could not open the speaker: {e}"));
            return;
        }
    };
    let current = || generation.load(Ordering::SeqCst) == mine;
    let piece_size = chunk_bytes(rate, CHUNK_MS).max(2);
    'playing: while current() {
        let data = match source.recv_timeout(Duration::from_millis(200)) {
            Ok(Some(data)) => data,
            Ok(None) | Err(RecvTimeoutError::Disconnected) => break,
            Err(RecvTimeoutError::Timeout) => continue,
        };
        // Small writes, so stop() is quick.
        for piece in data.chunks(piece_size) {
            if !current() {
                break 'playing;
            }
            if let Err(e) = stream.write(piece) {
                log::warn("companion.audio", &format!("playback failed: {e}"));
                break 'playing;
            }
        }
    }
    if current() {
        stream.finish();
    } else {
        stream.abort();
    }
}

impl Speaker for DeviceSpeaker {
    fn begin(&mut self, rate: u32) {
        self.stop();
        self.aligner.reset();
        let (queue, source) = mpsc::channel();
        let (done, finished) = mpsc::channel();
        let playing = Arc::new(AtomicBool::new(true));
        let (device, generation, flag) = (self.device.clone(), self.generation.clone(), playing.clone());
        let mine = generation.load(Ordering::SeqCst);
        let spawned = thread::Builder::new().name("speaker".into()).spawn(move || {
            play(device, rate.max(1), source, mine, generation);
            flag.store(false, Ordering::SeqCst);
            let _ = done.send(());
        });
        if spawned.is_ok() {
            self.queue = Some(queue);
            self.playing = Some(playing);
            self.finished = Some(finished);
        }
    }

    fn feed(&mut self, data: &[u8]) {
        let Some(queue) = &self.queue else { return };
        let whole = self.aligner.feed(data);
        if !whole.is_empty() {
            let _ = queue.send(Some(whole));
        }
    }

    fn end(&mut self) {
        if let Some(queue) = &self.queue {
            let _ = queue.send(None);
        }
    }

    fn stop(&mut self) {
        self.generation.fetch_add(1, Ordering::SeqCst);
        self.playing = None;
        if let Some(queue) = self.queue.take() {
            let _ = queue.send(None);
        }
        if let Some(finished) = self.finished.take() {
            let _ = finished.recv_timeout(Duration::from_secs(1));
        }
    }

    fn active(&self) -> bool {
        self.playing.as_ref().is_some_and(|flag| flag.load(Ordering::SeqCst))
    }
}

impl Drop for DeviceSpeaker {
    fn drop(&mut self) {
        self.stop();
    }
}

// --- sound made here ---

/// The short sound that says "go ahead, I'm listening": two soft rising notes.
/// Made from sine waves here, so no sound file is shipped.
pub fn chime(rate: u32) -> Vec<u8> {
    const NOTES: [(f64, f64); 2] = [(659.25, 0.0), (987.77, 0.085)]; // (Hz, starts at second)
    const LENGTH: f64 = 0.34;
    const LOUDNESS: f64 = 0.2;
    let samples = (rate as f64 * LENGTH) as usize;
    let mut pcm = Vec::with_capacity(samples * 2);
    for n in 0..samples {
        let t = n as f64 / rate as f64;
        let mut value = 0.0;
        for (hz, start) in NOTES {
            if t < start {
                continue;
            }
            let local = t - start;
            let envelope = (1.0 - (-local * 350.0).exp()) * (-local * 13.0).exp();
            let angle = std::f64::consts::TAU * hz * local;
            value += (angle.sin() + 0.18 * (2.0 * angle).sin()) * envelope;
        }
        // Fade the very end to silence, so it never clicks.
        let tail = ((LENGTH - t) / 0.03).min(1.0);
        let sample = (value * tail * LOUDNESS * 32767.0).clamp(-32767.0, 32767.0) as i16;
        pcm.extend_from_slice(&sample.to_le_bytes());
    }
    pcm
}

// --- stand-ins, for tests and for trying things without a sound card ---

/// The sound in a WAV file, which must be 16-bit mono PCM.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Wav {
    pub rate: u32,
    pub pcm: Vec<u8>,
}

/// Read a WAV file as 16-bit mono PCM; says what is wrong with any other kind.
pub fn read_wav(path: &Path) -> Result<Wav, String> {
    let data = std::fs::read(path).map_err(|e| format!("could not read {}: {e}", path.display()))?;
    parse_wav(&data).map_err(|e| format!("{}: {e}", path.display()))
}

pub fn parse_wav(data: &[u8]) -> Result<Wav, String> {
    if data.len() < 12 || &data[0..4] != b"RIFF" || &data[8..12] != b"WAVE" {
        return Err("not a WAV file".into());
    }
    let u16_at = |at: usize| u16::from_le_bytes([data[at], data[at + 1]]);
    let u32_at = |at: usize| u32::from_le_bytes([data[at], data[at + 1], data[at + 2], data[at + 3]]);
    let mut format: Option<(u16, u16, u32, u16)> = None;
    let mut at = 12;
    while at + 8 <= data.len() {
        let size = u32_at(at + 4) as usize;
        let body = at + 8;
        let end = body.saturating_add(size).min(data.len());
        match &data[at..at + 4] {
            b"fmt " if size >= 16 && body + 16 <= data.len() => {
                format = Some((u16_at(body), u16_at(body + 2), u32_at(body + 4), u16_at(body + 14)));
            }
            b"data" => {
                let (tag, channels, rate, bits) = format.ok_or("the sound comes before its format")?;
                // 1 is PCM; 0xFFFE is the "extensible" form of the same thing.
                if !(tag == 1 || tag == 0xFFFE) || channels != 1 || bits != 16 {
                    return Err(format!("it must be 16-bit mono PCM (this one: format {tag}, {channels} channel(s), {bits}-bit)"));
                }
                let mut pcm = data[body..end].to_vec();
                pcm.truncate(pcm.len() / 2 * 2);
                return Ok(Wav { rate, pcm });
            }
            _ => {}
        }
        at = body + size + (size & 1);
    }
    Err("it has no sound data".into())
}

/// A microphone that plays a recording, in real time, then silence: for
/// trying hands-free listening without a microphone.
pub struct FileMicrophone {
    rate: u32,
    pcm: Arc<Vec<u8>>,
    position: Arc<AtomicUsize>,
    running: Option<Arc<AtomicBool>>,
}

impl FileMicrophone {
    pub fn new(wav: Wav) -> Self {
        FileMicrophone { rate: wav.rate, pcm: Arc::new(wav.pcm), position: Arc::new(AtomicUsize::new(0)), running: None }
    }

    pub fn open(path: &Path) -> Result<Self, String> {
        let wav = read_wav(path)?;
        if wav.rate != SAMPLE_RATE {
            return Err(format!("{}: it must be {SAMPLE_RATE} Hz (this one is {} Hz)", path.display(), wav.rate));
        }
        Ok(Self::new(wav))
    }
}

impl Microphone for FileMicrophone {
    fn rate(&self) -> u32 {
        self.rate
    }

    fn start(&mut self, mut on_chunk: ChunkSink) -> Result<(), String> {
        if self.running.is_some() {
            return Ok(());
        }
        let running = Arc::new(AtomicBool::new(true));
        let (flag, pcm, position) = (running.clone(), self.pcm.clone(), self.position.clone());
        let size = chunk_bytes(self.rate, CHUNK_MS);
        thread::Builder::new()
            .name("file-microphone".into())
            .spawn(move || {
                let step = Duration::from_millis(CHUNK_MS as u64);
                let mut due = Instant::now() + step;
                while flag.load(Ordering::SeqCst) {
                    let now = Instant::now();
                    if due > now {
                        thread::sleep(due - now);
                    }
                    due += step;
                    if !flag.load(Ordering::SeqCst) {
                        break;
                    }
                    let start = position.fetch_add(size, Ordering::SeqCst).min(pcm.len());
                    let end = (start + size).min(pcm.len());
                    let mut chunk = pcm[start..end].to_vec();
                    chunk.resize(size, 0); // after the recording: silence
                    on_chunk(chunk);
                }
            })
            .map_err(|e| e.to_string())?;
        self.running = Some(running);
        Ok(())
    }

    fn stop(&mut self) {
        if let Some(flag) = self.running.take() {
            flag.store(false, Ordering::SeqCst);
        }
    }

    fn recording(&self) -> bool {
        self.running.is_some()
    }
}

impl Drop for FileMicrophone {
    fn drop(&mut self) {
        self.stop();
    }
}

/// What a `RecordingSpeaker` was asked to do.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SpeakerEvent {
    Begin(u32),
    Feed(Vec<u8>),
    End,
    Stop,
}

/// A speaker without a sound card: it notes what it was asked to play, says so
/// in the log, and counts as "playing" for as long as the sound would last.
#[derive(Clone, Default)]
pub struct RecordingSpeaker {
    pub events: Arc<Mutex<Vec<SpeakerEvent>>>,
    state: Arc<Mutex<RecordingState>>,
    quiet: bool,
}

#[derive(Default)]
struct RecordingState {
    rate: u32,
    bytes: usize,
    until: Option<Instant>,
}

impl RecordingSpeaker {
    pub fn new() -> Self {
        Self::default()
    }

    /// For tests: nothing in the log.
    pub fn quiet() -> Self {
        RecordingSpeaker { quiet: true, ..Self::default() }
    }

    pub fn events(&self) -> Vec<SpeakerEvent> {
        self.events.lock().unwrap().clone()
    }

    fn note(&self, event: SpeakerEvent) {
        self.events.lock().unwrap().push(event);
    }
}

impl Speaker for RecordingSpeaker {
    fn begin(&mut self, rate: u32) {
        self.note(SpeakerEvent::Begin(rate));
        let mut state = self.state.lock().unwrap();
        *state = RecordingState { rate: rate.max(1), bytes: 0, until: None };
    }

    fn feed(&mut self, data: &[u8]) {
        self.note(SpeakerEvent::Feed(data.to_vec()));
        let mut state = self.state.lock().unwrap();
        if state.rate == 0 {
            return;
        }
        state.bytes += data.len();
        let length = Duration::from_secs_f64(data.len() as f64 / 2.0 / state.rate as f64);
        let now = Instant::now();
        state.until = Some(state.until.filter(|until| *until > now).unwrap_or(now) + length);
    }

    fn end(&mut self) {
        self.note(SpeakerEvent::End);
        let state = self.state.lock().unwrap();
        if !self.quiet && state.rate > 0 {
            let seconds = state.bytes as f64 / 2.0 / state.rate as f64;
            log::info("companion.audio", &format!("speaker (pretend): {} bytes at {} Hz, {seconds:.2} s of sound", state.bytes, state.rate));
        }
    }

    fn stop(&mut self) {
        self.note(SpeakerEvent::Stop);
        let mut state = self.state.lock().unwrap();
        if !self.quiet && state.until.is_some_and(|until| until > Instant::now()) {
            log::info("companion.audio", "speaker (pretend): cut off");
        }
        state.until = None;
    }

    fn active(&self) -> bool {
        self.state.lock().unwrap().until.is_some_and(|until| until > Instant::now())
    }
}
