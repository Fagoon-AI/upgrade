//! Hands-free listening (protocol version 2), against an in-process WebSocket
//! server playing the brain: the microphone streams when the profile says so,
//! a tap of the talk keys wakes the assistant, holding them stays
//! push-to-talk, and a chime answers "awake".

mod common;

use std::sync::atomic::Ordering;
use std::time::{Duration, Instant};

use serde_json::{json, Value};

use common::{first_chunk, play, second_chunk, wait_until, FakeDisplay, FakeMic, Got, Parts, Stage};
use upgrade_native::audio::{chime, RecordingSpeaker, SpeakerEvent};
use upgrade_native::hotkey::Hotkey;
use upgrade_native::indicator::Phase;

fn off() -> Value {
    json!({"mode": "off", "source": ""})
}

fn listening(mode: &str, source: &str) -> Value {
    json!({"type": "listening", "mode": mode, "source": source})
}

fn voice_parts() -> (FakeMic, RecordingSpeaker, Parts) {
    let (mic, speaker) = (FakeMic::new(), RecordingSpeaker::quiet());
    let parts = Parts { microphone: Some(mic.clone()), speaker: Some(speaker.clone()), ..Parts::default() };
    (mic, speaker, parts)
}

fn kinds(got: &[Got]) -> Vec<&str> {
    got.iter().map(Got::kind).collect()
}

fn chunk(byte: u8) -> Vec<u8> {
    [byte, 0].repeat(1600)
}

#[test]
fn the_microphone_streams_when_the_profile_says_wake() {
    let (mic, _, parts) = voice_parts();
    let mut got = Vec::new();
    play(&parts, |brain, _| {
        brain.hello_v2(true, off());
        got = (0..3).map(|_| brain.next()).collect();
        brain.send(listening("standby", "computer"));
        mic.feed(chunk(9));
        got.push(brain.next());
        assert!(mic.is_recording());
    });
    assert_eq!(
        got,
        vec![
            Got::Text(json!({"type": "listen.start", "rate": 16000})),
            Got::Bytes(first_chunk()),
            Got::Bytes(second_chunk()),
            Got::Bytes(chunk(9)),
        ]
    );
    assert!(!mic.is_recording()); // the connection is over: the microphone is off
}

#[test]
fn no_hands_free_with_an_older_brain_or_when_the_profile_says_no() {
    // Version 1 of the brain: no profile in "ready".
    let (mic, _, parts) = voice_parts();
    play(&parts, |brain, _| {
        brain.hello();
        assert_eq!(brain.sync(), vec![]);
    });
    assert_eq!(mic.starts.load(Ordering::SeqCst), 0);

    // Version 2, but the user turned the wake word off.
    let (mic, _, parts) = voice_parts();
    play(&parts, |brain, _| {
        brain.hello_v2(false, off());
        assert_eq!(brain.sync(), vec![]);
    });
    assert_eq!(mic.starts.load(Ordering::SeqCst), 0);

    // Version 2, wake on, but the brain cannot understand speech.
    let (mic, _, parts) = voice_parts();
    play(&parts, |brain, _| {
        let hello = brain.recv("hello");
        brain.send(json!({
            "type": "ready", "session": "s1", "version": 2, "speech": {"stt": false, "tts": false, "wake": false},
            "computer": {"connected": true, "name": hello["name"]}, "model": {}, "settings": {},
            "profile": {"wake": true}, "listening": off(),
        }));
        assert_eq!(brain.sync(), vec![]);
    });
    assert_eq!(mic.starts.load(Ordering::SeqCst), 0);

    // No microphone at all.
    play(&Parts::default(), |brain, _| {
        brain.hello_v2(true, off());
        assert_eq!(brain.sync(), vec![]);
    });
}

#[test]
fn a_tap_of_the_talk_keys_wakes_the_assistant() {
    let (mic, speaker, parts) = voice_parts();
    let mut got = Vec::new();
    play(&parts, |brain, keys| {
        brain.hello_v2(true, off());
        brain.send(listening("standby", "computer"));
        brain.sync();
        let now = Instant::now();
        keys.hotkey_at(Hotkey::TalkStart, now);
        mic.feed(chunk(7)); // heard while the keys were down
        keys.hotkey_at(Hotkey::TalkEnd, now + Duration::from_millis(120));
        got = (0..2).map(|_| brain.next()).collect();
        assert_eq!(brain.sync(), vec![]); // and nothing else: no recording was started
        assert!(mic.is_recording()); // still listening
    });
    assert_eq!(got, vec![Got::Bytes(chunk(7)), Got::Text(json!({"type": "wake"}))]);
    assert!(speaker.events().contains(&SpeakerEvent::Stop)); // a tap cuts the assistant's speech off
    assert_eq!(mic.starts.load(Ordering::SeqCst), 1);
}

#[test]
fn holding_the_talk_keys_is_push_to_talk_and_listening_resumes_after() {
    let (mic, _, parts) = voice_parts();
    let mut got = Vec::new();
    play(&parts, |brain, keys| {
        brain.hello_v2(true, off());
        brain.send(listening("standby", "computer"));
        brain.sync();
        let pressed = Instant::now();
        keys.hotkey(Hotkey::TalkStart);
        mic.feed(chunk(5)); // the first word, said as the keys went down
        got.push(brain.next()); // arrives once the keys have been down for 0.3 s
        assert!(pressed.elapsed() >= Duration::from_millis(280), "push-to-talk began after only {:?}", pressed.elapsed());
        got.push(brain.next());
        got.push(brain.next());
        mic.feed(chunk(6));
        got.push(brain.next());
        brain.send(listening("off", "")); // the brain's answer to listen.stop: not a reason to stop recording
        brain.sync();
        keys.hotkey(Hotkey::TalkEnd);
        got.push(brain.next());
        got.push(brain.next());
        brain.send(listening("standby", "computer"));
        mic.feed(chunk(8));
        got.push(brain.next());
    });
    assert_eq!(
        got,
        vec![
            Got::Text(json!({"type": "listen.stop"})),
            Got::Text(json!({"type": "audio.start", "rate": 16000})),
            Got::Bytes(chunk(5)),
            Got::Bytes(chunk(6)),
            Got::Text(json!({"type": "audio.end"})),
            Got::Text(json!({"type": "listen.start", "rate": 16000})),
            Got::Bytes(chunk(8)),
        ]
    );
    assert_eq!(mic.starts.load(Ordering::SeqCst), 1); // the microphone never stopped
}

#[test]
fn esc_twice_while_listening_stops_the_request_and_keeps_listening() {
    let (mic, speaker, parts) = voice_parts();
    play(&parts, |brain, keys| {
        brain.hello_v2(true, off());
        brain.send(listening("standby", "computer"));
        brain.sync();
        keys.hotkey(Hotkey::Stop);
        assert_eq!(brain.next(), Got::Text(json!({"type": "stop"})));
        assert_eq!(brain.sync(), vec![]);
        assert!(mic.is_recording());
    });
    assert!(speaker.events().contains(&SpeakerEvent::Stop));
}

#[test]
fn a_chime_answers_awake_on_this_computer_only() {
    let (_, speaker, parts) = voice_parts();
    play(&parts, |brain, _| {
        brain.hello_v2(true, off());
        brain.send(listening("standby", "computer"));
        brain.send(listening("awake", "computer"));
        brain.send(listening("awake", "computer")); // said again: no second chime
        brain.send(listening("standby", "computer"));
        brain.sync();
    });
    let sound = chime(16000);
    assert_eq!(speaker.events(), vec![SpeakerEvent::Begin(16000), SpeakerEvent::Feed(sound), SpeakerEvent::End, SpeakerEvent::Stop]);

    // Another device is the one that woke: silence here.
    let (_, speaker, parts) = voice_parts();
    play(&parts, |brain, _| {
        brain.hello_v2(true, off());
        brain.send(listening("awake", "viewer"));
        brain.sync();
    });
    assert!(!speaker.events().iter().any(|event| matches!(event, SpeakerEvent::Begin(_))));
}

#[test]
fn the_chime_does_not_talk_over_the_assistant_and_cut_speech_stays_cut() {
    let (_, speaker, parts) = voice_parts();
    play(&parts, |brain, keys| {
        brain.hello_v2(true, off());
        brain.send(listening("standby", "computer"));
        // The assistant speaks for a second...
        brain.send(json!({"type": "say", "text": "Here is a long answer.", "rate": 16000, "audio": true}));
        brain.send_bytes(&vec![3u8; 32000]);
        // ...and a follow-up window opens while it still plays: no chime over it.
        brain.send(listening("awake", "computer"));
        brain.send(listening("standby", "computer"));
        brain.sync();
        assert_eq!(speaker.events().iter().filter(|e| matches!(e, SpeakerEvent::Begin(_))).count(), 1);
        // The user taps: the speech stops here, what is still on its way is dropped, and the chime plays.
        let now = Instant::now();
        keys.hotkey_at(Hotkey::TalkStart, now);
        keys.hotkey_at(Hotkey::TalkEnd, now + Duration::from_millis(100));
        assert_eq!(brain.next(), Got::Text(json!({"type": "wake"})));
        brain.send_bytes(&vec![4u8; 3200]); // the rest of the old speech
        brain.send(listening("awake", "computer"));
        brain.send_bytes(&vec![4u8; 3200]);
        brain.send(json!({"type": "say.end"}));
        brain.sync();
    });
    let events = speaker.events();
    let after_tap: Vec<&SpeakerEvent> = events.iter().skip_while(|e| **e != SpeakerEvent::Stop).collect();
    assert_eq!(
        after_tap[..5],
        [
            &SpeakerEvent::Stop,
            &SpeakerEvent::Begin(16000),
            &SpeakerEvent::Feed(chime(16000)),
            &SpeakerEvent::End,
            &SpeakerEvent::End, // the old speech's say.end: harmless
        ]
    );
    assert!(!events.contains(&SpeakerEvent::Feed(vec![4u8; 3200])), "speech the user cut off was played");
}

#[test]
fn another_device_that_listens_takes_the_microphone_and_gives_it_back() {
    let (mic, _, parts) = voice_parts();
    play(&parts, |brain, _| {
        brain.hello_v2(true, off());
        assert_eq!(brain.recv("listen.start")["rate"], 16000);
        brain.send(listening("standby", "computer"));
        brain.sync();
        // The phone starts listening: this computer goes quiet, without a listen.stop (which would stop the phone).
        brain.send(listening("standby", "viewer"));
        let seen = brain.sync();
        assert!(!kinds(&seen).contains(&"listen.stop"), "{seen:?}");
        assert!(!mic.is_recording());
        // The phone stops: this computer listens again.
        brain.send(listening("off", ""));
        assert_eq!(brain.recv("listen.start")["rate"], 16000);
        assert!(wait_until(|| mic.is_recording()));
    });
    assert_eq!(mic.starts.load(Ordering::SeqCst), 2);
}

#[test]
fn a_computer_that_connects_while_another_device_listens_waits_its_turn() {
    let (mic, _, parts) = voice_parts();
    play(&parts, |brain, _| {
        brain.hello_v2(true, json!({"mode": "standby", "source": "viewer"}));
        assert_eq!(brain.sync(), vec![]);
        assert!(!mic.is_recording());
        brain.send(listening("off", ""));
        assert_eq!(brain.recv("listen.start")["rate"], 16000);
    });
}

#[test]
fn a_brain_that_says_no_is_asked_again_later_not_at_once() {
    let (mic, _, parts) = voice_parts();
    play(&parts, |brain, _| {
        brain.hello_v2(true, off());
        brain.recv("listen.start");
        let refused = Instant::now();
        brain.send(listening("off", "")); // "I am not listening to you"
        brain.sync();
        assert!(!mic.is_recording());
        assert_eq!(brain.next_within(Duration::from_millis(1200)), None, "asked again at once");
        assert_eq!(brain.recv("listen.start")["rate"], 16000);
        let waited = refused.elapsed();
        assert!((Duration::from_millis(1800)..Duration::from_millis(4000)).contains(&waited), "asked again after {waited:?}");
    });
}

#[test]
fn turning_the_wake_word_off_and_on_in_the_profile_is_followed() {
    let (mic, _, parts) = voice_parts();
    play(&parts, |brain, _| {
        brain.hello_v2(true, off());
        brain.recv("listen.start");
        brain.send(listening("standby", "computer"));
        brain.send(json!({"type": "profile", "assistant": "Nova", "wake": false}));
        assert_eq!(brain.recv("listen.stop"), json!({"type": "listen.stop"}));
        brain.send(listening("off", ""));
        assert_eq!(brain.sync(), vec![]);
        assert!(!mic.is_recording());
        brain.send(json!({"type": "profile", "assistant": "Nova"})); // a change that says nothing about wake
        assert_eq!(brain.sync(), vec![]);
        brain.send(json!({"type": "profile", "profile": {"wake": true}})); // the fields may also come nested
        assert_eq!(brain.recv("listen.start")["rate"], 16000);
        assert!(wait_until(|| mic.is_recording()));
    });
}

#[test]
fn push_to_talk_still_works_when_hands_free_is_off() {
    let (mic, _, parts) = voice_parts();
    let mut got = Vec::new();
    play(&parts, |brain, keys| {
        brain.hello_v2(false, off());
        brain.sync();
        let now = Instant::now();
        keys.hotkey_at(Hotkey::TalkStart, now - Duration::from_secs(1));
        keys.hotkey_at(Hotkey::TalkEnd, now);
        got = (0..4).map(|_| brain.next()).collect();
        assert_eq!(brain.sync(), vec![]);
    });
    assert_eq!(kinds(&got), ["audio.start", "bytes", "bytes", "audio.end"]);
    assert!(!mic.is_recording());
}

#[test]
fn a_microphone_that_will_not_open_is_tried_again_later() {
    let (mic, _, parts) = voice_parts();
    mic.fail.store(true, Ordering::SeqCst);
    play(&parts, |brain, _| {
        brain.hello_v2(true, off());
        assert_eq!(brain.sync(), vec![]); // nothing was promised to the brain
        mic.fail.store(false, Ordering::SeqCst); // the other program let go of it
        assert_eq!(brain.recv("listen.start")["rate"], 16000); // within the retry (2 s)
    });
}

#[test]
fn hands_free_starts_again_after_a_reconnect() {
    let (mic, _, parts) = voice_parts();
    let stage = Stage::new(&parts);
    let mut first = stage.brain();
    first.hello_v2(true, off());
    first.recv("listen.start");
    first.close();
    assert!(wait_until(|| !mic.is_recording())); // nothing to listen for without the brain
    let mut second = stage.brain();
    second.hello_v2(true, off());
    assert_eq!(second.recv("listen.start")["rate"], 16000);
    assert_eq!(second.recv_bytes(), first_chunk());
    stage.finish();
    assert_eq!(mic.starts.load(Ordering::SeqCst), 2);
}

#[test]
fn the_indicator_follows_the_request() {
    let display = FakeDisplay::default();
    let (_, _, mut parts) = voice_parts();
    parts.display = Some(display.clone());
    play(&parts, |brain, _| {
        brain.hello_v2(true, off());
        brain.send(listening("standby", "computer"));
        brain.send(listening("awake", "computer"));
        brain.send(json!({"type": "transcript", "text": "open notepad", "source": "voice"}));
        brain.send(listening("standby", "computer"));
        brain.send(json!({"type": "status", "state": "thinking"}));
        brain.send(json!({"type": "status", "state": "acting"}));
        brain.send(json!({"type": "step", "n": 1, "command": "open \"notepad\"", "state": "running"}));
        brain.send(json!({"type": "step", "n": 1, "command": "open \"notepad\"", "state": "done"}));
        brain.send(json!({"type": "done", "ok": true, "summary": "Opened Notepad."}));
        brain.send(json!({"type": "status", "state": "idle"}));
        brain.sync();
    });
    let shown: Vec<(Phase, String)> = display.0.lock().unwrap().iter().map(|v| (v.phase, v.caption.clone())).collect();
    let expected = [
        (Phase::Listening, "Listening…"),
        (Phase::Listening, "“open notepad”"),
        (Phase::Hidden, ""),
        (Phase::Thinking, "“open notepad”"),
        (Phase::Acting, "“open notepad”"),
        (Phase::Acting, "open \"notepad\""),
        (Phase::Acting, "Opened Notepad."),
        (Phase::Done, "Opened Notepad."),
        (Phase::Hidden, ""), // the connection closed
    ];
    assert_eq!(shown, expected.map(|(phase, caption)| (phase, caption.to_string())));
}
