//! Microphone and speaker: the cases of `desktop/companion/tests/test_audio.py`
//! with the same expectations, and the parts hands-free listening added (the
//! chime, a microphone that plays a WAV file).

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use upgrade_native::audio::{
    chime, chunk_bytes, frames, parse_wav, peak, ChunkSink, DeviceMicrophone, DeviceSpeaker, FileMicrophone,
    InputDevice, InputStream, Microphone, OutputDevice, OutputStream, RecordingSpeaker, SampleAligner, Speaker,
    SpeakerEvent, Wav, CHUNK_MS,
};

#[test]
fn chunk_size_is_100_ms_of_16_bit_mono() {
    assert_eq!(chunk_bytes(16000, CHUNK_MS), 3200);
    assert_eq!(chunk_bytes(22050, CHUNK_MS) % 2, 0);
}

#[test]
fn frames_split_evenly_with_a_short_tail() {
    let pcm: Vec<u8> = (0..10).collect();
    let pieces: Vec<&[u8]> = frames(&pcm, 4).unwrap().collect();
    assert_eq!(pieces, vec![&pcm[0..4], &pcm[4..8], &pcm[8..10]]);
    assert_eq!(frames(&[], 4).unwrap().count(), 0);
    assert!(frames(&pcm, 3).is_err());
}

#[test]
fn sample_aligner_rejoins_split_samples() {
    let mut aligner = SampleAligner::new();
    assert_eq!(aligner.feed(&[1, 2, 3]), vec![1, 2]);
    assert_eq!(aligner.feed(&[4]), vec![3, 4]);
    assert_eq!(aligner.feed(&[]), Vec::<u8>::new());
    aligner.feed(&[5]);
    aligner.reset();
    assert_eq!(aligner.feed(&[6, 7]), vec![6, 7]);
}

#[test]
fn peak_is_the_loudest_sample() {
    assert_eq!(peak(&[]), 0);
    let mut pcm = 100i16.to_le_bytes().to_vec();
    pcm.extend((-2000i16).to_le_bytes());
    assert_eq!(peak(&pcm), 2000);
}

#[derive(Default)]
struct InputLog {
    opened: Vec<(u32, usize)>,
    started: bool,
    closed: bool,
}

struct FakeInput(Arc<Mutex<InputLog>>);

struct FakeInputStream {
    log: Arc<Mutex<InputLog>>,
    sink: ChunkSink,
}

impl InputDevice for FakeInput {
    fn open(&self, rate: u32, block_frames: usize, on_chunk: ChunkSink) -> Result<Box<dyn InputStream>, String> {
        self.0.lock().unwrap().opened.push((rate, block_frames));
        Ok(Box::new(FakeInputStream { log: self.0.clone(), sink: on_chunk }))
    }
}

impl InputStream for FakeInputStream {
    fn start(&mut self) -> Result<(), String> {
        self.log.lock().unwrap().started = true;
        for _ in 0..3 {
            (self.sink)([1u8, 0].repeat(1600));
        }
        Ok(())
    }

    fn close(&mut self) {
        let mut log = self.log.lock().unwrap();
        (log.started, log.closed) = (false, true);
    }
}

#[test]
fn microphone_streams_chunks_at_16_khz_mono() {
    let log = Arc::new(Mutex::new(InputLog::default()));
    let chunks = Arc::new(Mutex::new(Vec::<Vec<u8>>::new()));
    let mut mic = DeviceMicrophone::new(Box::new(FakeInput(log.clone())));
    let sink = |chunks: &Arc<Mutex<Vec<Vec<u8>>>>| -> ChunkSink {
        let chunks = chunks.clone();
        Box::new(move |chunk| chunks.lock().unwrap().push(chunk))
    };
    mic.start(sink(&chunks)).unwrap();
    assert!(mic.recording());
    assert_eq!(mic.rate(), 16000);
    assert_eq!(log.lock().unwrap().opened, vec![(16000, 1600)]); // 16 kHz, 100 ms blocks (16-bit mono by contract)
    assert_eq!(*chunks.lock().unwrap(), vec![[1u8, 0].repeat(1600); 3]);
    mic.start(sink(&chunks)).unwrap(); // already recording: nothing new opens
    assert_eq!(log.lock().unwrap().opened.len(), 1);
    mic.stop();
    assert!(!mic.recording() && log.lock().unwrap().closed);
    mic.stop(); // stopping twice is fine
}

struct BrokenInput;

impl InputDevice for BrokenInput {
    fn open(&self, _: u32, _: usize, _: ChunkSink) -> Result<Box<dyn InputStream>, String> {
        Err("no input device".into())
    }
}

#[test]
fn microphone_without_a_device_says_so() {
    let mut mic = DeviceMicrophone::new(Box::new(BrokenInput));
    assert_eq!(mic.start(Box::new(|_| {})), Err("no input device".to_string()));
    assert!(!mic.recording());
}

#[derive(Default)]
struct OutputLog {
    rates: Vec<u32>,
    written: Vec<u8>,
    aborted: bool,
    finished: bool,
}

struct FakeOutput {
    log: Arc<Mutex<OutputLog>>,
    /// While set, the device is "busy playing": writes wait.
    busy: Arc<AtomicBool>,
}

struct FakeOutputStream {
    log: Arc<Mutex<OutputLog>>,
    busy: Arc<AtomicBool>,
}

impl OutputDevice for FakeOutput {
    fn open(&self, rate: u32) -> Result<Box<dyn OutputStream>, String> {
        self.log.lock().unwrap().rates.push(rate);
        Ok(Box::new(FakeOutputStream { log: self.log.clone(), busy: self.busy.clone() }))
    }
}

impl OutputStream for FakeOutputStream {
    fn write(&mut self, pcm: &[u8]) -> Result<(), String> {
        let until = Instant::now() + Duration::from_secs(2);
        while self.busy.load(Ordering::SeqCst) && Instant::now() < until {
            thread::sleep(Duration::from_millis(2));
        }
        self.log.lock().unwrap().written.extend_from_slice(pcm);
        Ok(())
    }

    fn finish(&mut self) {
        self.log.lock().unwrap().finished = true;
    }

    fn abort(&mut self) {
        self.log.lock().unwrap().aborted = true;
    }
}

fn wait_until(check: impl Fn() -> bool) -> bool {
    let until = Instant::now() + Duration::from_secs(2);
    while Instant::now() < until {
        if check() {
            return true;
        }
        thread::sleep(Duration::from_millis(10));
    }
    false
}

fn fake_output() -> (Arc<Mutex<OutputLog>>, Arc<AtomicBool>, DeviceSpeaker) {
    let log = Arc::new(Mutex::new(OutputLog::default()));
    let busy = Arc::new(AtomicBool::new(false));
    let speaker = DeviceSpeaker::new(Arc::new(FakeOutput { log: log.clone(), busy: busy.clone() }));
    (log, busy, speaker)
}

#[test]
fn speaker_plays_what_it_is_fed_at_the_given_rate() {
    let (log, _, mut speaker) = fake_output();
    speaker.begin(22050);
    speaker.feed(&[1, 2, 3]); // a sample split across two frames
    speaker.feed(&[4]);
    speaker.end();
    assert!(wait_until(|| !speaker.active()));
    let log = log.lock().unwrap();
    assert_eq!(log.rates, vec![22050]);
    assert_eq!(log.written, vec![1, 2, 3, 4]);
    assert!(log.finished && !log.aborted);
}

#[test]
fn speaker_stop_cuts_playback_short() {
    let (log, busy, mut speaker) = fake_output();
    speaker.begin(16000);
    assert!(wait_until(|| !log.lock().unwrap().rates.is_empty()));
    busy.store(true, Ordering::SeqCst); // the device is busy playing
    speaker.feed(&vec![0u8; 16000 * 2 * 5]); // five seconds of audio
    thread::sleep(Duration::from_millis(50));
    let stopper = {
        let busy = busy.clone();
        thread::spawn(move || {
            thread::sleep(Duration::from_millis(50));
            busy.store(false, Ordering::SeqCst);
        })
    };
    speaker.stop();
    stopper.join().unwrap();
    assert!(wait_until(|| log.lock().unwrap().aborted));
    assert!(log.lock().unwrap().written.len() < 16000 * 2 * 5);
    assert!(!speaker.active());
    speaker.feed(&[0, 0]); // after stop: ignored, no error
}

struct BrokenOutput;

impl OutputDevice for BrokenOutput {
    fn open(&self, _: u32) -> Result<Box<dyn OutputStream>, String> {
        Err("no output device".into())
    }
}

#[test]
fn speaker_without_a_device_does_not_fail() {
    let mut speaker = DeviceSpeaker::new(Arc::new(BrokenOutput));
    speaker.begin(16000);
    speaker.feed(&[0, 0]);
    speaker.end();
    assert!(wait_until(|| !speaker.active()));
}

#[test]
fn the_chime_is_short_soft_and_starts_and_ends_in_silence() {
    let sound = chime(16000);
    let seconds = sound.len() as f64 / 2.0 / 16000.0;
    assert!((0.2..0.5).contains(&seconds), "{seconds} s");
    let loudest = peak(&sound);
    assert!((2000..12000).contains(&loudest), "peak {loudest}");
    assert!(peak(&sound[..8]) < 600, "it starts with a click");
    assert!(peak(&sound[sound.len() - 8..]) < 200, "it ends with a click");
    assert_eq!(chime(16000), sound); // the same every time
    assert_eq!(chime(22050).len() / 2, (22050.0 * 0.34) as usize);
}

fn wav(rate: u32, channels: u16, bits: u16, pcm: &[u8]) -> Vec<u8> {
    let mut data = b"RIFF".to_vec();
    data.extend((36 + pcm.len() as u32).to_le_bytes());
    data.extend(b"WAVEfmt ");
    data.extend(16u32.to_le_bytes());
    data.extend(1u16.to_le_bytes());
    data.extend(channels.to_le_bytes());
    data.extend(rate.to_le_bytes());
    data.extend((rate * channels as u32 * bits as u32 / 8).to_le_bytes());
    data.extend((channels * bits / 8).to_le_bytes());
    data.extend(bits.to_le_bytes());
    data.extend(b"data");
    data.extend((pcm.len() as u32).to_le_bytes());
    data.extend(pcm);
    data
}

#[test]
fn wav_files_are_read_and_other_kinds_are_explained() {
    let read = parse_wav(&wav(16000, 1, 16, &[1, 0, 2, 0, 3])).unwrap();
    assert_eq!((read.rate, read.pcm), (16000, vec![1, 0, 2, 0])); // half a sample at the end is dropped
    assert!(parse_wav(&wav(16000, 2, 16, &[0; 8])).unwrap_err().contains("16-bit mono"));
    assert!(parse_wav(&wav(16000, 1, 8, &[0; 8])).unwrap_err().contains("16-bit mono"));
    assert_eq!(parse_wav(b"not a wav file at all").unwrap_err(), "not a WAV file");
    // A chunk before "fmt " (a LIST of tags, with an odd length) is stepped over.
    let mut tagged = wav(16000, 1, 16, &[9, 9]);
    tagged.splice(12..12, b"LIST\x03\x00\x00\x00abc\x00".iter().copied());
    assert_eq!(parse_wav(&tagged).unwrap().pcm, vec![9, 9]);
}

#[test]
fn the_file_microphone_plays_the_recording_in_real_time_then_silence() {
    // 250 ms of sound: two whole chunks and half of a third.
    let pcm: Vec<u8> = [7u8, 0].repeat(4000);
    let mut mic = FileMicrophone::new(Wav { rate: 16000, pcm });
    let (send, chunks) = mpsc::channel();
    let started = Instant::now();
    mic.start(Box::new(move |chunk| {
        let _ = send.send(chunk);
    }))
    .unwrap();
    assert!(mic.recording());
    let got: Vec<Vec<u8>> = (0..4).map(|_| chunks.recv_timeout(Duration::from_secs(2)).unwrap()).collect();
    let took = started.elapsed();
    mic.stop();
    assert!(!mic.recording());
    assert!(took >= Duration::from_millis(350), "four chunks took only {took:?}");
    assert!(got.iter().all(|chunk| chunk.len() == 3200));
    assert_eq!(got[0], [7u8, 0].repeat(1600));
    assert_eq!(got[2][..1600], [7u8, 0].repeat(800)[..]);
    assert!(got[2][1600..].iter().all(|b| *b == 0)); // the recording ended: silence
    assert!(got[3].iter().all(|b| *b == 0));
}

#[test]
fn the_pretend_speaker_notes_what_it_played_and_for_how_long() {
    let mut speaker = RecordingSpeaker::quiet();
    assert!(!speaker.active());
    speaker.begin(16000);
    speaker.feed(&[0u8; 3200]); // 100 ms
    speaker.end();
    assert!(speaker.active());
    assert!(wait_until(|| !speaker.active()));
    speaker.begin(16000);
    speaker.feed(&[0u8; 32000]); // a second
    speaker.stop();
    assert!(!speaker.active());
    assert_eq!(
        speaker.events(),
        vec![
            SpeakerEvent::Begin(16000),
            SpeakerEvent::Feed(vec![0; 3200]),
            SpeakerEvent::End,
            SpeakerEvent::Begin(16000),
            SpeakerEvent::Feed(vec![0; 32000]),
            SpeakerEvent::Stop,
        ]
    );
}
