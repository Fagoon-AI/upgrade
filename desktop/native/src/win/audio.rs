//! The microphone and the speaker, through the Windows wave devices.
//!
//! 16-bit mono PCM in both directions, on the default devices. Windows
//! converts to and from whatever the sound card really runs at. When to
//! record and what to play is decided in `crate::audio`.

use std::collections::VecDeque;
use std::mem::size_of;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, Sender};
use std::sync::Arc;
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use windows::core::PSTR;
use windows::Win32::Foundation::{CloseHandle, HANDLE};
use windows::Win32::Media::Audio::{
    waveInAddBuffer, waveInClose, waveInOpen, waveInPrepareHeader, waveInReset, waveInStart, waveInUnprepareHeader,
    waveOutClose, waveOutOpen, waveOutPrepareHeader, waveOutReset, waveOutUnprepareHeader, waveOutWrite, CALLBACK_EVENT,
    HWAVEIN, HWAVEOUT, WAVEFORMATEX, WAVEHDR, WAVE_FORMAT_PCM, WAVE_MAPPER, WHDR_DONE,
};
use windows::Win32::System::Threading::{CreateEventW, WaitForSingleObject};

use crate::audio::{ChunkSink, InputDevice, InputStream, OutputDevice, OutputStream};

/// Buffers the microphone fills in turn.
const RECORD_BUFFERS: usize = 4;
/// Pieces of speech that may wait in the speaker, so stopping is quick and memory stays small.
const MAX_QUEUED: usize = 4;
const HEADER_SIZE: u32 = size_of::<WAVEHDR>() as u32;

fn pcm_format(rate: u32) -> WAVEFORMATEX {
    WAVEFORMATEX {
        wFormatTag: WAVE_FORMAT_PCM as u16,
        nChannels: 1,
        nSamplesPerSec: rate,
        nAvgBytesPerSec: rate * 2,
        nBlockAlign: 2,
        wBitsPerSample: 16,
        cbSize: 0,
    }
}

// --- the microphone ---

/// The default recording device.
pub struct WaveIn;

impl InputDevice for WaveIn {
    fn open(&self, rate: u32, block_frames: usize, on_chunk: ChunkSink) -> Result<Box<dyn InputStream>, String> {
        Ok(Box::new(Recording {
            rate,
            block_frames: block_frames.max(1),
            sink: Some(on_chunk),
            stop: Arc::new(AtomicBool::new(false)),
            thread: None,
        }))
    }
}

struct Recording {
    rate: u32,
    block_frames: usize,
    sink: Option<ChunkSink>,
    stop: Arc<AtomicBool>,
    thread: Option<JoinHandle<()>>,
}

impl InputStream for Recording {
    fn start(&mut self) -> Result<(), String> {
        let Some(sink) = self.sink.take() else { return Ok(()) };
        let (ready, started) = mpsc::channel();
        let (rate, frames, stop) = (self.rate, self.block_frames, self.stop.clone());
        let thread = thread::Builder::new()
            .name("microphone".into())
            .spawn(move || record(rate, frames, sink, stop, ready))
            .map_err(|e| format!("could not start the microphone thread: {e}"))?;
        self.thread = Some(thread);
        match started.recv_timeout(Duration::from_secs(5)) {
            Ok(result) => result,
            Err(_) => Err("the microphone did not start".into()),
        }
    }

    fn close(&mut self) {
        self.stop.store(true, Ordering::SeqCst);
        if let Some(thread) = self.thread.take() {
            let _ = thread.join();
        }
    }
}

impl Drop for Recording {
    fn drop(&mut self) {
        self.close();
    }
}

/// Record on this thread until `stop`, handing each filled buffer to `sink`.
fn record(rate: u32, frames: usize, mut sink: ChunkSink, stop: Arc<AtomicBool>, ready: Sender<Result<(), String>>) {
    unsafe {
        let event = match CreateEventW(None, false, false, None) {
            Ok(event) => event,
            Err(e) => {
                let _ = ready.send(Err(format!("could not prepare the microphone: {}", e.message())));
                return;
            }
        };
        let format = pcm_format(rate);
        let mut device = HWAVEIN::default();
        let code = waveInOpen(Some(&mut device), WAVE_MAPPER, &format, Some(event.0 as usize), None, CALLBACK_EVENT);
        if code != 0 {
            let _ = ready.send(Err(format!(
                "Windows could not open the microphone (error {code}). Check that one is plugged in and that \
                 Settings > Privacy > Microphone lets desktop apps use it."
            )));
            let _ = CloseHandle(event);
            return;
        }
        let size = frames * 2;
        let mut data: Vec<Vec<u8>> = (0..RECORD_BUFFERS).map(|_| vec![0u8; size]).collect();
        let mut headers: Vec<WAVEHDR> = data
            .iter_mut()
            .map(|buffer| WAVEHDR { lpData: PSTR(buffer.as_mut_ptr()), dwBufferLength: size as u32, ..Default::default() })
            .collect();
        for header in headers.iter_mut() {
            waveInPrepareHeader(device, header, HEADER_SIZE);
            waveInAddBuffer(device, header, HEADER_SIZE);
        }
        let code = waveInStart(device);
        let _ = ready.send(if code == 0 { Ok(()) } else { Err(format!("the microphone would not start (error {code})")) });

        // Windows fills the buffers in the order they were handed over, and
        // each goes back as soon as it is read: so they come round in turn.
        let mut next = 0;
        while code == 0 && !stop.load(Ordering::SeqCst) {
            WaitForSingleObject(event, 200);
            while headers[next].dwFlags & WHDR_DONE != 0 && !stop.load(Ordering::SeqCst) {
                let header = &mut headers[next];
                let recorded = (header.dwBytesRecorded as usize).min(size);
                if recorded > 0 {
                    sink(data[next][..recorded].to_vec());
                }
                header.dwFlags &= !WHDR_DONE;
                header.dwBytesRecorded = 0;
                waveInAddBuffer(device, header, HEADER_SIZE);
                next = (next + 1) % RECORD_BUFFERS;
            }
        }
        waveInReset(device);
        for header in headers.iter_mut() {
            waveInUnprepareHeader(device, header, HEADER_SIZE);
        }
        waveInClose(device);
        let _ = CloseHandle(event);
    }
}

// --- the speaker ---

/// The default playback device.
pub struct WaveOut;

impl OutputDevice for WaveOut {
    fn open(&self, rate: u32) -> Result<Box<dyn OutputStream>, String> {
        unsafe {
            let event = CreateEventW(None, false, false, None).map_err(|e| format!("could not prepare the speaker: {}", e.message()))?;
            let format = pcm_format(rate);
            let mut device = HWAVEOUT::default();
            let code = waveOutOpen(Some(&mut device), WAVE_MAPPER, &format, Some(event.0 as usize), None, CALLBACK_EVENT);
            if code != 0 {
                let _ = CloseHandle(event);
                return Err(format!("Windows could not open the speaker (error {code})"));
            }
            Ok(Box::new(Playing { device, event, queued: VecDeque::new(), open: true }))
        }
    }
}

/// A piece of sound handed to the device. The header must not move while the
/// device holds it, so it is boxed; the sound it points at is kept beside it.
struct Block {
    header: Box<WAVEHDR>,
    _sound: Vec<u8>,
}

struct Playing {
    device: HWAVEOUT,
    event: HANDLE,
    queued: VecDeque<Block>,
    open: bool,
}

// A playback stream belongs to the one thread that plays through it.
unsafe impl Send for Playing {}

impl Playing {
    /// Let go of the pieces the device has finished playing.
    fn reap(&mut self) {
        while let Some(front) = self.queued.front_mut() {
            if front.header.dwFlags & WHDR_DONE == 0 {
                break;
            }
            unsafe {
                waveOutUnprepareHeader(self.device, front.header.as_mut(), HEADER_SIZE);
            }
            self.queued.pop_front();
        }
    }

    fn wait(&self, milliseconds: u32) {
        unsafe {
            WaitForSingleObject(self.event, milliseconds);
        }
    }

    fn close(&mut self) {
        if !self.open {
            return;
        }
        self.open = false;
        unsafe {
            waveOutReset(self.device);
            for block in self.queued.iter_mut() {
                waveOutUnprepareHeader(self.device, block.header.as_mut(), HEADER_SIZE);
            }
            self.queued.clear();
            waveOutClose(self.device);
            let _ = CloseHandle(self.event);
        }
    }
}

impl OutputStream for Playing {
    fn write(&mut self, pcm: &[u8]) -> Result<(), String> {
        if !self.open {
            return Err("the speaker is closed".into());
        }
        if pcm.is_empty() {
            return Ok(());
        }
        self.reap();
        let deadline = Instant::now() + Duration::from_secs(5);
        while self.queued.len() >= MAX_QUEUED {
            if Instant::now() > deadline {
                return Err("the speaker is not taking sound".into());
            }
            self.wait(50);
            self.reap();
        }
        let mut sound = pcm.to_vec();
        let mut header =
            Box::new(WAVEHDR { lpData: PSTR(sound.as_mut_ptr()), dwBufferLength: sound.len() as u32, ..Default::default() });
        unsafe {
            let code = waveOutPrepareHeader(self.device, header.as_mut(), HEADER_SIZE);
            if code != 0 {
                return Err(format!("the speaker refused the sound (error {code})"));
            }
            let code = waveOutWrite(self.device, header.as_mut(), HEADER_SIZE);
            if code != 0 {
                waveOutUnprepareHeader(self.device, header.as_mut(), HEADER_SIZE);
                return Err(format!("the speaker refused the sound (error {code})"));
            }
        }
        self.queued.push_back(Block { header, _sound: sound });
        Ok(())
    }

    fn finish(&mut self) {
        // What is queued is at most a few tenths of a second; allow a generous while for it.
        let deadline = Instant::now() + Duration::from_secs(10);
        self.reap();
        while self.open && !self.queued.is_empty() && Instant::now() < deadline {
            self.wait(50);
            self.reap();
        }
        self.close();
    }

    fn abort(&mut self) {
        self.close();
    }
}

impl Drop for Playing {
    fn drop(&mut self) {
        self.close();
    }
}
