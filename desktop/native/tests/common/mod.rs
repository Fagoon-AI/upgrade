//! A pretend brain for the client tests: an in-process WebSocket server the
//! companion connects to, and stand-ins for its microphone and confirmation box.
#![allow(dead_code)]

use std::net::{TcpListener, TcpStream};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::mpsc;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use tungstenite::{Message, WebSocket};

use upgrade_native::audio::{ChunkSink, Microphone, RecordingSpeaker};
use upgrade_native::client::{Companion, Handle, Options};
use upgrade_native::confirm::{Answer, Confirm};
use upgrade_native::desktop::FakeDesktop;
use upgrade_native::indicator::{Display, View};

/// A microphone that "hears" two chunks the moment it starts, and whatever a test feeds it.
#[derive(Clone, Default)]
pub struct FakeMic {
    pub recording: Arc<AtomicBool>,
    pub starts: Arc<AtomicUsize>,
    pub fail: Arc<AtomicBool>,
    sink: Arc<Mutex<Option<ChunkSink>>>,
}

pub fn first_chunk() -> Vec<u8> {
    [1u8, 0].repeat(1600)
}

pub fn second_chunk() -> Vec<u8> {
    [2u8, 0].repeat(1600)
}

impl FakeMic {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn is_recording(&self) -> bool {
        self.recording.load(Ordering::SeqCst)
    }

    /// More sound, as if the microphone heard it now.
    pub fn feed(&self, chunk: Vec<u8>) {
        if let Some(sink) = self.sink.lock().unwrap().as_mut() {
            sink(chunk);
        }
    }
}

impl Microphone for FakeMic {
    fn rate(&self) -> u32 {
        16000
    }

    fn start(&mut self, mut on_chunk: ChunkSink) -> Result<(), String> {
        if self.fail.load(Ordering::SeqCst) {
            return Err("no microphone".into());
        }
        self.starts.fetch_add(1, Ordering::SeqCst);
        self.recording.store(true, Ordering::SeqCst);
        on_chunk(first_chunk());
        on_chunk(second_chunk());
        *self.sink.lock().unwrap() = Some(on_chunk);
        Ok(())
    }

    fn stop(&mut self) {
        self.recording.store(false, Ordering::SeqCst);
        *self.sink.lock().unwrap() = None;
    }

    fn recording(&self) -> bool {
        self.is_recording()
    }
}

/// A confirmation box that answers at once (or never, with `None`).
#[derive(Clone)]
pub struct FakeConfirm {
    pub answer: Option<bool>,
    pub asked: Arc<Mutex<Vec<(String, String, String)>>>,
    pub dismissed: Arc<AtomicUsize>,
}

impl FakeConfirm {
    pub fn new(answer: Option<bool>) -> Self {
        FakeConfirm { answer, asked: Arc::default(), dismissed: Arc::default() }
    }
}

impl Confirm for FakeConfirm {
    fn ask(&mut self, id: &str, command: &str, reason: &str, on_answer: Answer) {
        self.asked.lock().unwrap().push((id.to_string(), command.to_string(), reason.to_string()));
        if let Some(answer) = self.answer {
            on_answer(id.to_string(), answer);
        }
    }

    fn dismiss(&mut self, _id: Option<&str>) {
        self.dismissed.fetch_add(1, Ordering::SeqCst);
    }
}

/// An indicator that only notes what it was told to show.
#[derive(Clone, Default)]
pub struct FakeDisplay(pub Arc<Mutex<Vec<View>>>);

impl Display for FakeDisplay {
    fn show(&mut self, view: &View) {
        self.0.lock().unwrap().push(view.clone());
    }
}

/// What the companion under test is made of.
pub struct Parts {
    pub desktop: FakeDesktop,
    pub secret: Option<String>,
    pub token: Option<String>,
    pub name: Option<String>,
    pub microphone: Option<FakeMic>,
    pub speaker: Option<RecordingSpeaker>,
    pub confirm: Option<FakeConfirm>,
    pub display: Option<FakeDisplay>,
}

impl Default for Parts {
    fn default() -> Self {
        Parts {
            desktop: FakeDesktop::new(),
            secret: Some("s3cret".into()),
            token: None,
            name: None,
            microphone: None,
            speaker: None,
            confirm: None,
            display: None,
        }
    }
}

impl Parts {
    pub fn build(&self, server: &str) -> Companion {
        let options = Options {
            server: server.to_string(),
            secret: self.secret.clone(),
            token: self.token.clone(),
            name: self.name.clone(),
        };
        let mut companion = Companion::new(options, Box::new(self.desktop.clone()));
        if let Some(microphone) = &self.microphone {
            companion = companion.microphone(Box::new(microphone.clone()));
        }
        if let Some(speaker) = &self.speaker {
            companion = companion.speaker(Box::new(speaker.clone()));
        }
        if let Some(confirm) = &self.confirm {
            companion = companion.confirm(Box::new(confirm.clone()));
        }
        if let Some(display) = &self.display {
            companion = companion.display(Box::new(display.clone()));
        }
        companion
    }
}

#[derive(Debug, Clone, PartialEq)]
pub enum Got {
    Text(Value),
    Bytes(Vec<u8>),
}

impl Got {
    pub fn kind(&self) -> &str {
        match self {
            Got::Text(value) => value["type"].as_str().unwrap_or(""),
            Got::Bytes(_) => "bytes",
        }
    }
}

/// The brain's end of one connection.
pub struct Brain {
    socket: WebSocket<TcpStream>,
}

impl Brain {
    pub fn accept(listener: &TcpListener) -> Brain {
        let (stream, _) = listener.accept().expect("the companion connects");
        stream.set_read_timeout(Some(Duration::from_secs(5))).unwrap();
        Brain { socket: tungstenite::accept(stream).expect("a WebSocket handshake") }
    }

    pub fn send(&mut self, message: Value) {
        self.socket.send(Message::Text(message.to_string().into())).expect("send to the companion");
    }

    pub fn send_text(&mut self, text: &str) {
        self.socket.send(Message::Text(text.to_string().into())).expect("send to the companion");
    }

    pub fn send_bytes(&mut self, data: &[u8]) {
        self.socket.send(Message::Binary(data.to_vec().into())).expect("send to the companion");
    }

    /// The next message, text or audio; fails the test after 5 seconds of nothing.
    pub fn next(&mut self) -> Got {
        loop {
            match self.socket.read().expect("a message from the companion within 5 seconds") {
                Message::Text(text) => return Got::Text(serde_json::from_str(text.as_str()).expect("JSON from the companion")),
                Message::Binary(data) => return Got::Bytes(data.to_vec()),
                _ => {}
            }
        }
    }

    /// The next message, or None when nothing arrives for this long.
    pub fn next_within(&mut self, wait: Duration) -> Option<Got> {
        self.socket.get_ref().set_read_timeout(Some(wait)).unwrap();
        let got = loop {
            match self.socket.read() {
                Ok(Message::Text(text)) => break Some(Got::Text(serde_json::from_str(text.as_str()).unwrap())),
                Ok(Message::Binary(data)) => break Some(Got::Bytes(data.to_vec())),
                Ok(_) => {}
                Err(tungstenite::Error::Io(_)) => break None,
                Err(e) => panic!("the connection failed: {e}"),
            }
        };
        self.socket.get_ref().set_read_timeout(Some(Duration::from_secs(5))).unwrap();
        got
    }

    /// The next text message of this type; anything else on the way is skipped.
    pub fn recv(&mut self, kind: &str) -> Value {
        loop {
            if let Got::Text(value) = self.next() {
                if value["type"] == kind {
                    return value;
                }
            }
        }
    }

    /// The next audio; text on the way is skipped.
    pub fn recv_bytes(&mut self) -> Vec<u8> {
        loop {
            if let Got::Bytes(data) = self.next() {
                return data;
            }
        }
    }

    /// Everything the companion sent up to its answer to an `observe`: a way to
    /// know it has handled all that was sent before.
    pub fn sync(&mut self) -> Vec<Got> {
        self.send(json!({"type": "observe", "id": "sync"}));
        let mut seen = Vec::new();
        loop {
            let got = self.next();
            if matches!(&got, Got::Text(value) if value["type"] == "result" && value["id"] == "sync") {
                return seen;
            }
            seen.push(got);
        }
    }

    /// Take the hello and answer as version 1 of the brain did.
    pub fn hello(&mut self) -> Value {
        let message = self.recv("hello");
        self.send(json!({
            "type": "ready", "session": "s1", "speech": {"stt": true, "tts": true},
            "computer": {"connected": true, "name": message["name"]},
            "model": {"provider": "ollama", "name": "qwen"},
        }));
        message
    }

    /// Take the hello and answer as version 2 does, with this much of a profile.
    pub fn hello_v2(&mut self, wake: bool, listening: Value) -> Value {
        let message = self.recv("hello");
        self.send(json!({
            "type": "ready", "session": "s1", "version": 2, "speech": {"stt": true, "tts": true, "wake": true},
            "computer": {"connected": true, "name": message["name"]},
            "model": {"provider": "ollama", "name": "qwen"}, "settings": {},
            "profile": {"assistant": "Upgrade", "user": "", "persona": "", "voice": "amy", "wake": wake,
                        "greeting": false, "onboarded": true},
            "listening": listening,
        }));
        message
    }

    pub fn close(mut self) {
        let _ = self.socket.close(None);
        let until = Instant::now() + Duration::from_secs(2);
        while Instant::now() < until && self.socket.read().is_ok() {}
    }
}

/// A companion running on its own thread, and the listener it connects to.
pub struct Stage {
    pub listener: TcpListener,
    pub handle: Handle,
    finished: mpsc::Receiver<Companion>,
}

impl Stage {
    pub fn new(parts: &Parts) -> Stage {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        let mut companion = parts.build(&format!("ws://127.0.0.1:{port}/api/v1/live/session"));
        let handle = companion.handle();
        let (done, finished) = mpsc::channel();
        thread::spawn(move || {
            companion.run();
            let _ = done.send(companion);
        });
        Stage { listener, handle, finished }
    }

    pub fn brain(&self) -> Brain {
        Brain::accept(&self.listener)
    }

    /// Stop the companion and hand it back.
    pub fn finish(self) -> Companion {
        self.handle.close();
        self.finished.recv_timeout(Duration::from_secs(10)).expect("the companion stops when closed")
    }
}

/// Run a companion against `brain` until the brain is done.
pub fn play(parts: &Parts, brain: impl FnOnce(&mut Brain, &Handle)) -> Companion {
    let stage = Stage::new(parts);
    let mut connection = stage.brain();
    brain(&mut connection, &stage.handle);
    stage.finish()
}

pub fn wait_until(check: impl Fn() -> bool) -> bool {
    let until = Instant::now() + Duration::from_secs(3);
    while Instant::now() < until {
        if check() {
            return true;
        }
        thread::sleep(Duration::from_millis(5));
    }
    false
}
