//! The companion's connection to the Live brain: one WebSocket, kept open.
//!
//! It answers `observe` and `command` with what the Desktop reports, shows
//! confirmations, sends the microphone (hands-free, or while the talk keys are
//! held) and plays the brain's speech. A bad message is logged and skipped; a
//! lost connection is retried.
//!
//! One thread owns the socket. Everything else (the keyboard hook, the
//! microphone, the desktop worker, the confirmation box) reaches it through
//! one queue of events, so what is sent keeps its order (audio.start, the
//! audio, audio.end). A port of `desktop/companion/upgrade_companion/client.py`,
//! plus hands-free listening (protocol version 2).

use std::collections::VecDeque;
use std::io::ErrorKind;
use std::net::{TcpStream, ToSocketAddrs};
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, Sender, TryRecvError};
use std::sync::Arc;
use std::thread;
use std::time::{Duration, Instant};

use serde_json::{json, Map, Value};
use tungstenite::handshake::HandshakeError;
use tungstenite::protocol::WebSocketConfig;
use tungstenite::stream::MaybeTlsStream;
use tungstenite::{Message, WebSocket};

use crate::audio::{self, Microphone, Speaker, MAX_RECORDING_SECONDS};
use crate::commands::{self, py_repr, py_str};
use crate::confirm::Confirm;
use crate::desktop::Desktop;
use crate::hotkey::Hotkey;
use crate::indicator::{Display, Model, View};
use crate::logging as log;
use crate::protocol::{MAX_MESSAGE, SAMPLE_RATE, VERSION};

const LOG: &str = "companion.client";

pub const RETRY_FIRST: Duration = Duration::from_secs(1);
pub const RETRY_MAX: Duration = Duration::from_secs(15);
/// Push-to-talk: a shorter hold is a slip of the fingers, not a request.
/// Hands-free: a shorter hold is a tap, which wakes the assistant.
pub const MIN_TALK: Duration = Duration::from_millis(300);

const OPEN_TIMEOUT: Duration = Duration::from_secs(10);
const PING_EVERY: Duration = Duration::from_secs(20);
/// With a ping every 20 s, this long without a word means the line is dead.
const SILENT_FOR: Duration = Duration::from_secs(45);
/// How often the socket is looked at when nothing else happens.
const POLL: Duration = Duration::from_millis(10);
/// At most this many messages are read before local events get a turn.
const READ_BURST: usize = 64;
/// Unsent data beyond this means the server stopped reading.
const WRITE_LIMIT: usize = 4 * 1024 * 1024;
/// Asking again to listen hands-free after the brain said no: 2 s, 4 s, ... 60 s.
const LISTEN_RETRY_FIRST: Duration = Duration::from_secs(2);
const LISTEN_RETRY_MAX: Duration = Duration::from_secs(60);

type Socket = WebSocket<MaybeTlsStream<TcpStream>>;

/// Where to connect and who we are.
#[derive(Debug, Clone, Default)]
pub struct Options {
    pub server: String,
    /// The desktop app's shared secret (preferred), or
    pub secret: Option<String>,
    /// a login token.
    pub token: Option<String>,
    /// The computer's name as the web app shows it; the host name when not given.
    pub name: Option<String>,
}

/// What reaches the connection's thread from the others.
pub enum Event {
    /// The talk keys or Esc twice, with the moment it happened.
    Hotkey(Hotkey, Instant),
    /// A chunk from the microphone; the number says which recording it is from.
    Mic(u64, Vec<u8>),
    /// The desktop worker finished an `observe` or a `command`.
    Worked { session: u64, id: Value, result: Value },
    /// The confirmation box was answered.
    Answer { id: String, ok: bool },
    /// `Handle::close` was called.
    Close,
}

/// The way in for other threads: the keyboard hook, and whoever wants to stop.
#[derive(Clone)]
pub struct Handle {
    events: Sender<Event>,
    closed: Arc<AtomicBool>,
}

impl Handle {
    /// Called from the keyboard hook's thread.
    pub fn hotkey(&self, hotkey: Hotkey) {
        self.hotkey_at(hotkey, Instant::now());
    }

    pub fn hotkey_at(&self, hotkey: Hotkey, at: Instant) {
        let _ = self.events.send(Event::Hotkey(hotkey, at));
    }

    /// Stop `Companion::run` (it returns shortly after).
    pub fn close(&self) {
        self.closed.store(true, Ordering::SeqCst);
        let _ = self.events.send(Event::Close);
    }

    pub fn is_closed(&self) -> bool {
        self.closed.load(Ordering::SeqCst)
    }
}

struct Job {
    session: u64,
    id: Value,
    command: Option<Map<String, Value>>,
}

/// What the microphone is doing.
enum Voice {
    /// Off.
    Idle,
    /// Hands-free: everything it hears goes to the brain.
    Listening,
    /// Hands-free and the talk keys just went down: a tap (wake) or a hold
    /// (push-to-talk)? Until that is known the audio is kept here.
    Pending { since: Instant, held: Vec<Vec<u8>> },
    /// Push-to-talk: the keys are held and a recording is being sent.
    Recording { since: Instant, bytes: usize },
}

pub struct Companion {
    options: Options,
    name: String,
    microphone: Option<Box<dyn Microphone>>,
    speaker: Option<Box<dyn Speaker>>,
    confirm: Option<Box<dyn Confirm>>,
    display: Option<Box<dyn Display>>,
    model: Model,
    shown: View,
    events_in: Sender<Event>,
    events: Receiver<Event>,
    backlog: VecDeque<Event>,
    closed: Arc<AtomicBool>,
    jobs: Sender<Job>,
    session: Arc<AtomicU64>,

    connected: bool,
    outbox: VecDeque<Message>,
    ready: Value,
    state: String,
    voice: Voice,
    mic_stream: u64,
    /// The brain speaks protocol version 2 and can understand speech.
    hands_free: bool,
    /// The user's profile says: listen for the wake word.
    wake: bool,
    /// Another client (the web app, a phone) is the one listening.
    yielded: bool,
    listening_mode: String,
    listening_here: bool,
    listen_retry: Duration,
    listen_retry_at: Option<Instant>,
    speech_cut: bool,
}

fn host_name() -> String {
    #[cfg(windows)]
    let name = crate::win::system::computer_name();
    #[cfg(not(windows))]
    let name = std::fs::read_to_string("/proc/sys/kernel/hostname").ok().or_else(|| std::env::var("HOSTNAME").ok());
    name.map(|n| n.trim().to_string()).filter(|n| !n.is_empty()).unwrap_or_else(|| "This computer".into())
}

fn platform() -> &'static str {
    match std::env::consts::OS {
        "macos" => "darwin",
        other => other,
    }
}

fn panic_text(panic: &(dyn std::any::Any + Send)) -> String {
    panic
        .downcast_ref::<&str>()
        .map(|s| s.to_string())
        .or_else(|| panic.downcast_ref::<String>().cloned())
        .unwrap_or_else(|| "an internal error".into())
}

/// The desktop thread: one `observe` or `command` at a time, in order.
fn work(mut desktop: Box<dyn Desktop>, jobs: Receiver<Job>, current: Arc<AtomicU64>, events: Sender<Event>) {
    for job in jobs {
        if current.load(Ordering::SeqCst) != job.session {
            continue; // asked over a connection that is gone
        }
        let result = catch_unwind(AssertUnwindSafe(|| commands::work(desktop.as_mut(), job.command.as_ref())))
            .unwrap_or_else(|panic| {
                let why = panic_text(panic.as_ref());
                log::error(LOG, &format!("the desktop worker failed: {why}"));
                json!({"ok": false, "error": format!("Something went wrong on the computer: {why}")})
            });
        if events.send(Event::Worked { session: job.session, id: job.id, result }).is_err() {
            break;
        }
    }
}

fn truthy(value: Option<&Value>) -> bool {
    match value {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(Value::Number(n)) => n.as_f64().is_some_and(|f| f != 0.0),
        Some(Value::String(s)) => !s.is_empty(),
        Some(Value::Array(a)) => !a.is_empty(),
        Some(Value::Object(o)) => !o.is_empty(),
    }
}

/// The sample rate a `say` gives, or the usual one when it gives none.
fn speech_rate(value: Option<&Value>) -> Result<u32, String> {
    if !truthy(value) {
        return Ok(SAMPLE_RATE);
    }
    let rate = match value {
        Some(Value::Number(n)) => n.as_f64().map(|f| f.trunc()),
        Some(Value::String(s)) => s.trim().parse::<i64>().ok().map(|n| n as f64),
        _ => None,
    };
    match rate {
        Some(rate) if (1.0..=384_000.0).contains(&rate) => Ok(rate as u32),
        _ => Err(format!("{} is not a sample rate", value.map(py_repr).unwrap_or_default())),
    }
}

impl Companion {
    pub fn new(options: Options, desktop: Box<dyn Desktop>) -> Self {
        let (events_in, events) = mpsc::channel();
        let (jobs, queue) = mpsc::channel();
        let session = Arc::new(AtomicU64::new(0));
        let (current, results) = (session.clone(), events_in.clone());
        thread::Builder::new()
            .name("desktop".into())
            .spawn(move || work(desktop, queue, current, results))
            .expect("start the desktop thread");
        let name = options.name.clone().filter(|n| !n.trim().is_empty()).unwrap_or_else(host_name);
        Companion {
            options,
            name,
            microphone: None,
            speaker: None,
            confirm: None,
            display: None,
            model: Model::new(),
            shown: View::hidden(),
            events_in,
            events,
            backlog: VecDeque::new(),
            closed: Arc::new(AtomicBool::new(false)),
            jobs,
            session,
            connected: false,
            outbox: VecDeque::new(),
            ready: Value::Null,
            state: "idle".into(),
            voice: Voice::Idle,
            mic_stream: 0,
            hands_free: false,
            wake: false,
            yielded: false,
            listening_mode: "off".into(),
            listening_here: false,
            listen_retry: LISTEN_RETRY_FIRST,
            listen_retry_at: None,
            speech_cut: false,
        }
    }

    pub fn microphone(mut self, microphone: Box<dyn Microphone>) -> Self {
        self.microphone = Some(microphone);
        self
    }

    pub fn speaker(mut self, speaker: Box<dyn Speaker>) -> Self {
        self.speaker = Some(speaker);
        self
    }

    pub fn confirm(mut self, confirm: Box<dyn Confirm>) -> Self {
        self.confirm = Some(confirm);
        self
    }

    pub fn display(mut self, display: Box<dyn Display>) -> Self {
        self.display = Some(display);
        self
    }

    pub fn handle(&self) -> Handle {
        Handle { events: self.events_in.clone(), closed: self.closed.clone() }
    }

    /// The brain's last `ready` (null before the first).
    pub fn ready(&self) -> &Value {
        &self.ready
    }

    /// The brain's last `status`.
    pub fn state(&self) -> &str {
        &self.state
    }

    pub fn is_connected(&self) -> bool {
        self.connected
    }

    fn is_closed(&self) -> bool {
        self.closed.load(Ordering::SeqCst)
    }

    // -- connection ---------------------------------------------------------

    pub fn hello(&self) -> Value {
        let mut capabilities = vec!["screen", "input"];
        if self.microphone.is_some() {
            capabilities.push("mic");
        }
        if self.speaker.is_some() {
            capabilities.push("speaker");
        }
        let mut message = json!({
            "type": "hello", "role": "computer", "version": VERSION, "name": self.name,
            "platform": platform(), "capabilities": capabilities,
        });
        if let Some(secret) = self.options.secret.as_deref().filter(|s| !s.is_empty()) {
            message["secret"] = json!(secret);
        } else if let Some(token) = self.options.token.as_deref().filter(|t| !t.is_empty()) {
            message["token"] = json!(token);
        }
        message
    }

    /// Stay connected until the handle's `close()`. Reconnects with a growing pause.
    pub fn run(&mut self) {
        let mut delay = RETRY_FIRST;
        while !self.is_closed() {
            let ended = match connect(&self.options.server) {
                Ok(socket) => {
                    log::info(LOG, &format!("connected to {}", self.options.server));
                    delay = RETRY_FIRST;
                    self.session(socket)
                }
                Err(why) => why,
            };
            if self.is_closed() {
                break;
            }
            log::info(LOG, &format!("not connected ({ended}); trying again in {:.0} s", delay.as_secs_f64()));
            self.pause(delay);
            delay = (delay * 2).min(RETRY_MAX);
        }
    }

    /// Wait between attempts; what happens meanwhile has nowhere to go.
    fn pause(&mut self, delay: Duration) {
        let until = Instant::now() + delay;
        self.backlog.clear();
        while !self.is_closed() {
            let left = until.saturating_duration_since(Instant::now());
            if left.is_zero() {
                break;
            }
            match self.events.recv_timeout(left) {
                Ok(_) => {}
                Err(RecvTimeoutError::Timeout) | Err(RecvTimeoutError::Disconnected) => break,
            }
        }
    }

    /// Serve one open connection until it closes; says why it ended.
    fn session(&mut self, mut socket: Socket) -> String {
        self.session.fetch_add(1, Ordering::SeqCst);
        self.connected = true;
        self.outbox.clear();
        self.backlog.clear();
        while self.events.try_recv().is_ok() {} // nothing from before this connection
        self.send(self.hello());
        let mut heard = Instant::now();
        let mut pinged = Instant::now();
        let ended = 'serving: loop {
            if self.is_closed() {
                break "closed".to_string();
            }
            let mut busy = false;
            // What the other threads have for us.
            loop {
                let event = match self.backlog.pop_front() {
                    Some(event) => event,
                    None => match self.events.try_recv() {
                        Ok(event) => event,
                        Err(TryRecvError::Empty) | Err(TryRecvError::Disconnected) => break,
                    },
                };
                busy = true;
                self.on_event(event, Instant::now());
            }
            let now = Instant::now();
            self.tick(now);
            if now.duration_since(pinged) >= PING_EVERY {
                pinged = now;
                self.outbox.push_back(Message::Ping(Vec::new().into()));
            }
            if now.duration_since(heard) >= SILENT_FOR {
                break "the server stopped answering".to_string();
            }
            // Send.
            while let Some(message) = self.outbox.pop_front() {
                busy = true;
                match socket.write(message) {
                    Ok(()) => {}
                    Err(tungstenite::Error::Io(e)) if e.kind() == ErrorKind::WouldBlock => {}
                    Err(tungstenite::Error::WriteBufferFull(_)) => break 'serving "the server stopped reading".to_string(),
                    Err(e) => break 'serving closed_reason(e),
                }
            }
            match socket.flush() {
                Ok(()) => {}
                Err(tungstenite::Error::Io(e)) if e.kind() == ErrorKind::WouldBlock => {}
                Err(e) => break 'serving closed_reason(e),
            }
            // Receive.
            for _ in 0..READ_BURST {
                match socket.read() {
                    Ok(message) => {
                        busy = true;
                        heard = Instant::now();
                        match message {
                            Message::Text(text) => self.on_text(text.as_str(), heard),
                            Message::Binary(data) => self.on_binary(&data),
                            _ => {} // pings are answered by the socket; a close ends the next read
                        }
                    }
                    Err(tungstenite::Error::Io(e)) if e.kind() == ErrorKind::WouldBlock => break,
                    Err(e) => break 'serving closed_reason(e),
                }
            }
            if !busy {
                match self.events.recv_timeout(POLL) {
                    Ok(event) => self.backlog.push_back(event),
                    Err(RecvTimeoutError::Timeout) => {}
                    Err(RecvTimeoutError::Disconnected) => thread::sleep(POLL),
                }
            }
        };
        self.connected = false;
        self.session.fetch_add(1, Ordering::SeqCst);
        self.hush();
        if let Some(confirm) = &mut self.confirm {
            confirm.dismiss(None);
        }
        self.outbox.clear();
        self.voice = Voice::Idle;
        self.hands_free = false;
        self.yielded = false;
        self.listening_here = false;
        self.listening_mode = "off".into();
        self.listen_retry = LISTEN_RETRY_FIRST;
        self.listen_retry_at = None;
        self.speech_cut = false;
        self.state = "idle".into();
        self.model.reset();
        self.refresh(Instant::now());
        // A goodbye, if the line still takes one.
        if socket.can_write() {
            let _ = socket.close(None);
            let until = Instant::now() + Duration::from_millis(200);
            while Instant::now() < until {
                match socket.flush() {
                    Err(tungstenite::Error::Io(e)) if e.kind() == ErrorKind::WouldBlock => thread::sleep(POLL),
                    _ => break,
                }
            }
        }
        ended
    }

    fn send(&mut self, message: Value) {
        if self.connected {
            self.outbox.push_back(Message::Text(message.to_string().into()));
        }
    }

    fn send_audio(&mut self, chunk: Vec<u8>) {
        if self.connected {
            self.outbox.push_back(Message::Binary(chunk.into()));
        }
    }

    /// Tell the indicator, when what it should show has changed.
    fn refresh(&mut self, now: Instant) {
        let view = self.model.view(now);
        if view != self.shown {
            if let Some(display) = &mut self.display {
                display.show(&view);
            }
            self.shown = view;
        }
    }

    fn hush(&mut self) {
        if let Some(microphone) = &mut self.microphone {
            microphone.stop();
        }
        if let Some(speaker) = &mut self.speaker {
            speaker.stop();
        }
    }

    // -- messages from the brain --------------------------------------------

    fn on_binary(&mut self, data: &[u8]) {
        if self.speech_cut {
            return; // the rest of speech the user cut off
        }
        if let Some(speaker) = &mut self.speaker {
            speaker.feed(data);
        }
    }

    fn on_text(&mut self, text: &str, now: Instant) {
        let data = match serde_json::from_str::<Value>(text) {
            Ok(data) if data.get("type").is_some_and(Value::is_string) => data,
            Ok(_) => {
                log::warn(LOG, "skipping a message that is not valid: not a message object");
                return;
            }
            Err(e) => {
                log::warn(LOG, &format!("skipping a message that is not valid: {e}"));
                return;
            }
        };
        if let Err(why) = self.dispatch(&data, now) {
            log::error(LOG, &format!("could not handle {}: {why}", py_repr(&data["type"])));
        }
        self.model.on_message(&data, now);
        self.refresh(now);
    }

    fn dispatch(&mut self, data: &Value, now: Instant) -> Result<(), String> {
        let kind = data["type"].as_str().unwrap_or("");
        match kind {
            "observe" => self.reply(data, false),
            "command" => self.reply(data, true),
            "confirm" => {
                let id = data.get("id").filter(|id| !id.is_null());
                if let (Some(confirm), Some(id)) = (&mut self.confirm, id) {
                    let text = |key: &str| data.get(key).map(py_str).unwrap_or_default();
                    let answers = self.events_in.clone();
                    confirm.ask(
                        &py_str(id),
                        &text("command"),
                        &text("reason"),
                        Box::new(move |id, ok| {
                            let _ = answers.send(Event::Answer { id, ok });
                        }),
                    );
                }
            }
            "say" => {
                if self.speaker.is_some() && truthy(data.get("audio")) {
                    let rate = speech_rate(data.get("rate"))?;
                    self.speech_cut = false;
                    if let Some(speaker) = &mut self.speaker {
                        speaker.begin(rate);
                    }
                }
            }
            "say.end" => {
                self.speech_cut = false;
                if let Some(speaker) = &mut self.speaker {
                    speaker.end();
                }
            }
            "ready" => {
                self.ready = data.clone();
                log::info(LOG, &format!("ready: speech {}, model {}", data["speech"], data["model"]));
                // Version 1 of the brain sends no profile and knows no hands-free listening.
                let profile = data.get("profile").and_then(Value::as_object);
                self.hands_free = profile.is_some() && data["speech"]["stt"] == json!(true);
                self.wake = profile.and_then(|p| p.get("wake")).and_then(Value::as_bool).unwrap_or(false);
                self.on_listening(&data["listening"], now);
            }
            "profile" => {
                // The fields, or the same under "profile".
                let profile = data.get("profile").filter(|p| p.is_object()).unwrap_or(data);
                if let Some(wake) = profile.get("wake").and_then(Value::as_bool) {
                    if wake != self.wake {
                        log::info(LOG, if wake { "hands-free listening was turned on" } else { "hands-free listening was turned off" });
                    }
                    self.wake = wake;
                    self.arrange_listening(now);
                }
            }
            "listening" => self.on_listening(data, now),
            "status" => self.state = data.get("state").map(py_str).unwrap_or_default(),
            "step" | "done" => {
                if let Some(confirm) = &mut self.confirm {
                    confirm.dismiss(None); // the question was answered (here or in the web app)
                }
                if kind == "step" {
                    let text = |key: &str| data.get(key).map(py_str).unwrap_or_else(|| "None".into());
                    log::info(LOG, &format!("step {}: {} ({})", text("n"), text("command"), text("state")));
                }
            }
            "error" => {
                let message = data.get("message").map(py_str).unwrap_or_else(|| "None".into());
                log::warn(LOG, &format!("the brain reports: {message}"));
            }
            _ => {}
        }
        Ok(())
    }

    fn reply(&mut self, request: &Value, is_command: bool) {
        let Some(id) = request.get("id").filter(|id| !id.is_null()) else {
            log::warn(LOG, &format!("ignoring {} without an id", py_str(&request["type"])));
            return;
        };
        let job = Job {
            session: self.session.load(Ordering::SeqCst),
            id: id.clone(),
            command: if is_command { request.as_object().cloned() } else { None },
        };
        if self.jobs.send(job).is_err() {
            log::error(LOG, "the desktop thread is gone");
            self.send(json!({"type": "result", "id": id, "ok": false, "error": "Something went wrong on the computer: it stopped answering."}));
        }
    }

    // -- from the other threads ---------------------------------------------

    fn on_event(&mut self, event: Event, now: Instant) {
        match event {
            Event::Hotkey(hotkey, at) => self.on_hotkey(hotkey, at, now),
            Event::Mic(stream, chunk) => self.on_microphone(stream, chunk),
            Event::Worked { session, id, result } => {
                if session == self.session.load(Ordering::SeqCst) {
                    let mut message = result;
                    message["type"] = json!("result");
                    message["id"] = id;
                    self.send(message);
                }
            }
            Event::Answer { id, ok } => self.send(json!({"type": "confirm.reply", "id": id, "ok": ok})),
            Event::Close => {}
        }
    }

    fn on_microphone(&mut self, stream: u64, chunk: Vec<u8>) {
        if stream != self.mic_stream || !self.connected {
            return;
        }
        match &mut self.voice {
            Voice::Idle => {}
            Voice::Listening => self.send_audio(chunk),
            Voice::Pending { held, .. } => held.push(chunk),
            Voice::Recording { bytes, .. } => {
                // A key that got stuck does not record for ever.
                let limit = (MAX_RECORDING_SECONDS * SAMPLE_RATE * 2) as usize;
                if *bytes < limit {
                    *bytes += chunk.len();
                    self.send_audio(chunk);
                }
            }
        }
    }

    /// Start the microphone; its chunks arrive as events.
    fn start_microphone(&mut self) -> Result<(), String> {
        let Some(microphone) = &mut self.microphone else {
            return Err("there is no microphone".into());
        };
        if microphone.recording() {
            return Ok(());
        }
        self.mic_stream += 1;
        let (stream, events) = (self.mic_stream, self.events_in.clone());
        microphone.start(Box::new(move |chunk| {
            let _ = events.send(Event::Mic(stream, chunk));
        }))
    }

    /// Stop the microphone and send on what it had already recorded.
    fn stop_microphone(&mut self) {
        if let Some(microphone) = &mut self.microphone {
            microphone.stop();
        }
        // The last chunks are already in the queue: take them now, keep the rest for later.
        let mut later = Vec::new();
        while let Ok(event) = self.events.try_recv() {
            match event {
                Event::Mic(stream, chunk) => self.on_microphone(stream, chunk),
                other => later.push(other),
            }
        }
        self.backlog.extend(later);
        self.mic_stream += 1; // anything still to come is from a recording that is over
    }

    fn microphone_rate(&self) -> u32 {
        self.microphone.as_ref().map(|m| m.rate()).unwrap_or(SAMPLE_RATE)
    }

    fn cut_speech(&mut self) {
        if let Some(speaker) = &mut self.speaker {
            speaker.stop();
        }
        self.speech_cut = true;
    }

    fn on_hotkey(&mut self, hotkey: Hotkey, at: Instant, now: Instant) {
        if !self.connected || self.microphone.is_none() && hotkey != Hotkey::Stop {
            return;
        }
        match hotkey {
            Hotkey::TalkStart => match self.voice {
                Voice::Idle => {
                    // Push-to-talk. Talking over the agent cuts it off.
                    self.cut_speech();
                    self.send(json!({"type": "audio.start", "rate": self.microphone_rate()}));
                    match self.start_microphone() {
                        Ok(()) => {
                            self.voice = Voice::Recording { since: at, bytes: 0 };
                            self.model.set_recording(true);
                        }
                        Err(e) => {
                            // No microphone, or it is in use.
                            log::warn(LOG, &format!("could not record: {e}"));
                            self.send(json!({"type": "audio.cancel"}));
                        }
                    }
                }
                Voice::Listening => {
                    self.cut_speech();
                    self.voice = Voice::Pending { since: at, held: Vec::new() };
                }
                Voice::Pending { .. } | Voice::Recording { .. } => {}
            },
            Hotkey::TalkEnd => match std::mem::replace(&mut self.voice, Voice::Idle) {
                Voice::Pending { held, .. } => {
                    // A tap: "I want to say something".
                    self.voice = Voice::Listening;
                    for chunk in held {
                        self.send_audio(chunk);
                    }
                    self.send(json!({"type": "wake"}));
                }
                Voice::Recording { since, bytes } => {
                    let long_enough = at.saturating_duration_since(since) >= MIN_TALK;
                    self.voice = Voice::Recording { since, bytes };
                    self.end_recording(long_enough, now);
                }
                other => self.voice = other,
            },
            Hotkey::Stop => {
                self.send(json!({"type": "stop"}));
                match std::mem::replace(&mut self.voice, Voice::Idle) {
                    Voice::Recording { since, bytes } => {
                        self.voice = Voice::Recording { since, bytes };
                        self.end_recording(false, now);
                    }
                    Voice::Pending { held, .. } => {
                        self.voice = Voice::Listening;
                        for chunk in held {
                            self.send_audio(chunk);
                        }
                    }
                    other => self.voice = other,
                }
                self.cut_speech();
            }
        }
        self.refresh(now);
    }

    /// The talk keys came up (or Esc twice): send the recording off, or drop it.
    fn end_recording(&mut self, keep: bool, now: Instant) {
        let resume = self.wants_listening();
        if !resume {
            self.stop_microphone();
        }
        self.send(json!({"type": if keep { "audio.end" } else { "audio.cancel" }}));
        self.model.set_recording(false);
        if resume {
            // Back to hands-free; the microphone never stopped.
            self.send(json!({"type": "listen.start", "rate": self.microphone_rate()}));
            self.voice = Voice::Listening;
        } else {
            self.voice = Voice::Idle;
            self.arrange_listening(now);
        }
    }

    // -- hands-free listening -----------------------------------------------

    /// Whether this computer should be listening hands-free right now.
    fn wants_listening(&self) -> bool {
        self.connected && self.microphone.is_some() && self.hands_free && self.wake && !self.yielded
    }

    /// Bring the microphone in line with what is wanted.
    fn arrange_listening(&mut self, now: Instant) {
        let wanted = self.wants_listening();
        match self.voice {
            Voice::Idle if wanted => {
                if self.listen_retry_at.is_some_and(|at| now < at) {
                    return;
                }
                self.listen_retry_at = None;
                match self.start_microphone() {
                    Ok(()) => {
                        self.send(json!({"type": "listen.start", "rate": self.microphone_rate()}));
                        self.voice = Voice::Listening;
                        log::info(LOG, "listening hands-free");
                    }
                    Err(e) => {
                        log::warn(LOG, &format!("could not record: {e}"));
                        self.retry_listening_later(now);
                    }
                }
            }
            Voice::Listening | Voice::Pending { .. } if !wanted => {
                self.stop_microphone();
                self.voice = Voice::Idle;
                if self.yielded {
                    log::info(LOG, "another device is listening; this computer's microphone is off");
                } else {
                    self.send(json!({"type": "listen.stop"}));
                    log::info(LOG, "no longer listening hands-free");
                }
            }
            _ => {}
        }
    }

    fn retry_listening_later(&mut self, now: Instant) {
        self.listen_retry_at = Some(now + self.listen_retry);
        self.listen_retry = (self.listen_retry * 2).min(LISTEN_RETRY_MAX);
    }

    /// The brain says where hands-free listening stands.
    fn on_listening(&mut self, data: &Value, now: Instant) {
        let text = |key: &str| data.get(key).and_then(Value::as_str).unwrap_or("");
        let mode = if text("mode").is_empty() { "off" } else { text("mode") };
        let source = text("source");
        let was_awake = self.listening_here && self.listening_mode == "awake";
        self.listening_mode = mode.to_string();
        self.listening_here = mode != "off" && source == "computer";
        if mode != "off" && source == "viewer" {
            self.yielded = true;
        } else if self.listening_here {
            self.yielded = false;
            self.listen_retry = LISTEN_RETRY_FIRST;
            self.listen_retry_at = None;
        } else {
            self.yielded = false;
            if matches!(self.voice, Voice::Listening | Voice::Pending { .. }) {
                // The brain is not listening to this computer (any more): ask again, but not at once.
                self.stop_microphone();
                self.voice = Voice::Idle;
                self.retry_listening_later(now);
                log::info(LOG, "the brain stopped listening to this computer");
            }
        }
        if self.listening_here && mode == "awake" && !was_awake && matches!(self.voice, Voice::Listening) {
            self.chime();
        }
        self.arrange_listening(now);
    }

    /// "Go ahead": a short sound, unless the assistant is talking.
    fn chime(&mut self) {
        if let Some(speaker) = &mut self.speaker {
            if speaker.active() {
                return;
            }
            self.speech_cut = true; // nothing that is still on its way belongs to this sound
            speaker.begin(SAMPLE_RATE);
            speaker.feed(&audio::chime(SAMPLE_RATE));
            speaker.end();
        }
    }

    /// What depends on the clock.
    fn tick(&mut self, now: Instant) {
        if let Voice::Pending { since, .. } = self.voice {
            if now.saturating_duration_since(since) >= MIN_TALK {
                // Held, not tapped: this is push-to-talk, from the moment the keys went down.
                let Voice::Pending { held, .. } = std::mem::replace(&mut self.voice, Voice::Idle) else { unreachable!() };
                self.send(json!({"type": "listen.stop"}));
                self.send(json!({"type": "audio.start", "rate": self.microphone_rate()}));
                let mut bytes = 0;
                for chunk in held {
                    bytes += chunk.len();
                    self.send_audio(chunk);
                }
                self.voice = Voice::Recording { since, bytes };
                self.model.set_recording(true);
            }
        }
        if matches!(self.voice, Voice::Idle) && self.listen_retry_at.is_some_and(|at| now >= at) {
            self.arrange_listening(now);
        }
        self.refresh(now);
    }
}

/// Connect once, say hello and report what the server answered. This is the
/// self-test's connection check: nothing is kept open afterwards.
pub fn check(options: &Options) -> Result<String, String> {
    let mut socket = connect(&options.server)?;
    if let Some(line) = tcp(socket.get_ref()) {
        line.set_nonblocking(false).map_err(|e| e.to_string())?;
        line.set_read_timeout(Some(OPEN_TIMEOUT)).map_err(|e| e.to_string())?;
    }
    let name = options.name.clone().filter(|n| !n.trim().is_empty()).unwrap_or_else(host_name);
    let mut hello = json!({
        "type": "hello", "role": "computer", "version": VERSION, "name": name,
        "platform": platform(), "capabilities": ["screen", "input"],
    });
    if let Some(secret) = options.secret.as_deref().filter(|s| !s.is_empty()) {
        hello["secret"] = json!(secret);
    } else if let Some(token) = options.token.as_deref().filter(|t| !t.is_empty()) {
        hello["token"] = json!(token);
    }
    socket.send(Message::Text(hello.to_string().into())).map_err(closed_reason)?;
    loop {
        match socket.read().map_err(closed_reason)? {
            Message::Text(text) => {
                let reply: Value = serde_json::from_str(text.as_str()).map_err(|e| e.to_string())?;
                let _ = socket.close(None);
                return if reply["type"] == "ready" {
                    Ok(format!("speech {}, model {}", reply["speech"], reply["model"]))
                } else {
                    Err(format!("the server answered {reply}"))
                };
            }
            Message::Close(_) => return Err("the server closed the connection (a wrong secret or token?)".into()),
            _ => {}
        }
    }
}

fn closed_reason(error: tungstenite::Error) -> String {
    match error {
        tungstenite::Error::ConnectionClosed | tungstenite::Error::AlreadyClosed => "the connection closed".into(),
        other => other.to_string(),
    }
}

fn tcp(stream: &MaybeTlsStream<TcpStream>) -> Option<&TcpStream> {
    match stream {
        MaybeTlsStream::Plain(stream) => Some(stream),
        #[cfg(windows)]
        MaybeTlsStream::NativeTls(stream) => Some(stream.get_ref()),
        _ => None,
    }
}

/// Open the WebSocket (10 seconds at most), then switch the line to non-blocking.
fn connect(server: &str) -> Result<Socket, String> {
    use tungstenite::client::IntoClientRequest;

    let request = server.into_client_request().map_err(|e| e.to_string())?;
    let secure = match request.uri().scheme_str() {
        Some("ws") => false,
        Some("wss") => true,
        _ => return Err(format!("{server} is not a ws:// or wss:// address")),
    };
    let host = request.uri().host().unwrap_or("").trim_start_matches('[').trim_end_matches(']').to_string();
    if host.is_empty() {
        return Err(format!("{server} names no host"));
    }
    let port = request.uri().port_u16().unwrap_or(if secure { 443 } else { 80 });
    let addresses = (host.as_str(), port).to_socket_addrs().map_err(|e| format!("could not look up {host}: {e}"))?;
    let mut stream = Err(format!("{host} has no address"));
    for address in addresses {
        match TcpStream::connect_timeout(&address, OPEN_TIMEOUT) {
            Ok(open) => {
                stream = Ok(open);
                break;
            }
            Err(e) => stream = Err(e.to_string()),
        }
    }
    let stream = stream?;
    let _ = stream.set_nodelay(true);
    stream.set_read_timeout(Some(OPEN_TIMEOUT)).map_err(|e| e.to_string())?;
    stream.set_write_timeout(Some(OPEN_TIMEOUT)).map_err(|e| e.to_string())?;
    let config = WebSocketConfig::default()
        .max_message_size(Some(MAX_MESSAGE))
        .max_frame_size(Some(MAX_MESSAGE))
        .max_write_buffer_size(WRITE_LIMIT);
    let socket = handshake(request, stream, secure, config)?;
    let line = tcp(socket.get_ref()).ok_or("the connection is of an unknown kind")?;
    line.set_read_timeout(None).map_err(|e| e.to_string())?;
    line.set_write_timeout(None).map_err(|e| e.to_string())?;
    line.set_nonblocking(true).map_err(|e| e.to_string())?;
    Ok(socket)
}

type Request = tungstenite::handshake::client::Request;

fn handshake_result<S>(
    result: Result<(Socket, tungstenite::handshake::client::Response), HandshakeError<S>>,
) -> Result<Socket, String>
where
    S: tungstenite::handshake::HandshakeRole,
{
    match result {
        Ok((socket, _)) => Ok(socket),
        Err(HandshakeError::Interrupted(_)) => Err("the server did not answer in time".into()),
        Err(HandshakeError::Failure(e)) => Err(e.to_string()),
    }
}

/// Windows: TLS (wss://) comes from the system.
#[cfg(windows)]
fn handshake(request: Request, stream: TcpStream, _secure: bool, config: WebSocketConfig) -> Result<Socket, String> {
    handshake_result(tungstenite::client_tls_with_config(request, stream, Some(config), None))
}

/// Elsewhere (tests, trying things out): plain ws:// only, so nothing but Rust is needed to build.
#[cfg(not(windows))]
fn handshake(request: Request, stream: TcpStream, secure: bool, config: WebSocketConfig) -> Result<Socket, String> {
    if secure {
        return Err("this build cannot open wss:// addresses; use ws://".into());
    }
    handshake_result(tungstenite::client::client_with_config(request, MaybeTlsStream::Plain(stream), Some(config)))
}
