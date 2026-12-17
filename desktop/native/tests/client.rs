//! The client loop against an in-process WebSocket server playing the brain:
//! the cases of `desktop/companion/tests/test_client.py`, with the same
//! expectations (the protocol version in `hello` is now 2).

mod common;

use std::sync::atomic::Ordering;
use std::time::{Duration, Instant};

use serde_json::{json, Value};

use common::{first_chunk, play, second_chunk, FakeConfirm, FakeMic, Got, Parts, Stage};
use upgrade_native::audio::{RecordingSpeaker, SpeakerEvent};
use upgrade_native::desktop::{Call, FakeDesktop};
use upgrade_native::hotkey::Hotkey;

fn names(value: &Value) -> Vec<&str> {
    value.as_array().unwrap().iter().map(|v| v.as_str().unwrap()).collect()
}

#[test]
fn hello_with_secret_and_capabilities() {
    let mut seen = Value::Null;
    let parts = Parts {
        microphone: Some(FakeMic::new()),
        speaker: Some(RecordingSpeaker::quiet()),
        name: Some("Desk".into()),
        ..Parts::default()
    };
    play(&parts, |brain, _| seen = brain.hello());
    assert_eq!(seen["role"], "computer");
    assert_eq!(seen["secret"], "s3cret");
    assert!(seen.get("token").is_none());
    assert_eq!(seen["name"], "Desk");
    assert_eq!(seen["version"], 2);
    assert_eq!(names(&seen["capabilities"]), ["screen", "input", "mic", "speaker"]);
    assert_eq!(seen["platform"], std::env::consts::OS);
}

#[test]
fn hello_with_token_and_no_voice() {
    let mut seen = Value::Null;
    let parts = Parts { secret: None, token: Some("jwt".into()), ..Parts::default() };
    play(&parts, |brain, _| seen = brain.hello());
    assert_eq!(seen["token"], "jwt");
    assert!(seen.get("secret").is_none());
    assert_eq!(names(&seen["capabilities"]), ["screen", "input"]);
    assert!(!seen["name"].as_str().unwrap().is_empty()); // the computer's own name
}

#[test]
fn observe_returns_the_screen_without_password_values() {
    let mut out = Value::Null;
    let companion = play(&Parts::default(), |brain, _| {
        brain.hello();
        brain.send(json!({"type": "observe", "id": "r1"}));
        out = brain.recv("result");
    });
    assert_eq!((&out["id"], &out["ok"], &out["error"]), (&json!("r1"), &json!(true), &json!("")));
    let screen = &out["screen"];
    assert_eq!((&screen["window"], &screen["app"]), (&json!("Untitled - Notepad"), &json!("notepad.exe")));
    let elements = screen["elements"].as_array().unwrap();
    assert!(elements.contains(&json!({
        "id": 1, "role": "menu item", "name": "File", "value": "", "enabled": true, "focused": false, "password": false
    })));
    let secret = elements.iter().find(|e| e["name"] == "Secret").unwrap();
    assert_eq!((&secret["password"], &secret["value"]), (&json!(true), &json!("")));
    // What the brain said about itself was kept.
    assert_eq!(companion.ready()["model"]["name"], "qwen");
}

#[test]
fn commands_run_in_order_and_each_result_has_the_new_screen() {
    let desktop = FakeDesktop::new();
    let mut results = Vec::new();
    play(&Parts { desktop: desktop.clone(), ..Parts::default() }, |brain, _| {
        brain.hello();
        let commands = [
            json!({"kind": "type", "element": 2, "name": "Text editor", "text": "hello"}),
            json!({"kind": "type", "element": null, "text": " world"}),
            json!({"kind": "press", "element": 1, "name": "File"}),
            json!({"kind": "key", "keys": "ctrl+s"}),
            json!({"kind": "scroll", "direction": "down", "amount": 3}),
            json!({"kind": "open", "target": "Calculator"}),
        ];
        for (n, command) in commands.iter().enumerate() {
            let mut message = command.clone();
            message["type"] = json!("command");
            message["id"] = json!(format!("r{n}"));
            brain.send(message);
        }
        for _ in &commands {
            results.push(brain.recv("result"));
        }
    });
    let ids: Vec<&str> = results.iter().map(|r| r["id"].as_str().unwrap()).collect();
    assert_eq!(ids, ["r0", "r1", "r2", "r3", "r4", "r5"]);
    assert!(results.iter().all(|r| r["ok"] == true));
    assert_eq!(
        desktop.calls(),
        vec![
            Call::Type(Some(2), "hello".into()),
            Call::Type(None, " world".into()),
            Call::Press(1),
            Call::Key("ctrl+s".into()),
            Call::Scroll("down".into(), 3),
            Call::Open("Calculator".into()),
        ]
    );
    let editor = results[1]["screen"]["elements"].as_array().unwrap().iter().find(|e| e["id"] == 2).unwrap();
    assert_eq!(editor["value"], "hello world");
    assert_eq!(results[5]["screen"]["window"], "Calculator");
}

#[test]
fn failed_and_malformed_commands_report_an_error_and_keep_going() {
    let desktop = FakeDesktop::new();
    let mut results = Vec::new();
    play(&Parts { desktop: desktop.clone(), ..Parts::default() }, |brain, _| {
        brain.hello();
        let bad = [
            json!({"kind": "press", "element": 99}), // no such control
            json!({"kind": "press"}),                // nothing named
            json!({"kind": "type", "element": 2}),   // no text
            json!({"kind": "key", "keys": "ctrl+banana"}), // unknown key
            json!({"kind": "scroll", "direction": "sideways"}),
            json!({"kind": "open", "target": "  "}),
            json!({"kind": "format-disk"}),            // unknown command
            json!({"kind": "press", "element": true}), // not a number
        ];
        for (n, command) in bad.iter().enumerate() {
            let mut message = command.clone();
            message["type"] = json!("command");
            message["id"] = json!(format!("b{n}"));
            brain.send(message);
            results.push(brain.recv("result"));
        }
        brain.send(json!({"type": "command", "id": "ok", "kind": "press", "element": 3}));
        results.push(brain.recv("result"));
    });
    let (last, failed) = results.split_last().unwrap();
    for result in failed {
        assert!(result["ok"] == false && !result["error"].as_str().unwrap().is_empty(), "{result}");
        assert!(result["screen"]["elements"].is_array(), "{result}"); // a failure still shows the screen
    }
    let errors: Vec<&str> = failed.iter().map(|r| r["error"].as_str().unwrap()).collect();
    // The same words the Python companion uses.
    assert_eq!(
        errors,
        [
            "That control is no longer on the screen.",
            "No control was named.",
            "No text was given to type.",
            "Something went wrong on the computer: unknown key 'banana' in 'ctrl+banana'",
            "Scroll up or down?",
            "Nothing to open.",
            "This computer does not know the command 'format-disk'.",
            "No control was named.",
        ]
    );
    assert_eq!(last["ok"], true);
    assert_eq!(desktop.calls(), vec![Call::Press(99), Call::Press(3)]); // nothing else reached the computer
}

#[test]
fn a_stale_element_is_found_again_by_name() {
    let desktop = FakeDesktop::new();
    let mut results = Vec::new();
    play(&Parts { desktop: desktop.clone(), ..Parts::default() }, |brain, _| {
        brain.hello();
        brain.send(json!({"type": "command", "id": "a", "kind": "press", "element": 42, "name": "close"}));
        results.push(brain.recv("result"));
        brain.send(json!({"type": "command", "id": "b", "kind": "type", "name": "Text editor", "text": "x"}));
        results.push(brain.recv("result"));
    });
    assert!(results.iter().all(|r| r["ok"] == true), "{results:?}");
    assert_eq!(desktop.calls(), vec![Call::Press(42), Call::Press(3), Call::Type(Some(2), "x".into())]);
}

#[test]
fn desktop_errors_are_reported_not_raised() {
    let desktop = FakeDesktop::new();
    desktop.fail_next("The window belongs to an administrator program.");
    let mut result = Value::Null;
    play(&Parts { desktop: desktop.clone(), ..Parts::default() }, |brain, _| {
        brain.hello();
        brain.send(json!({"type": "command", "id": "a", "kind": "key", "keys": "enter"}));
        result = brain.recv("result");
    });
    assert_eq!(result["ok"], false);
    assert!(result["error"].as_str().unwrap().contains("administrator"));
}

#[test]
fn bad_messages_are_skipped() {
    let mut out = Value::Null;
    play(&Parts::default(), |brain, _| {
        brain.hello();
        brain.send_text("this is not json");
        brain.send(json!(["a", "list"]));
        brain.send(json!({"no": "type"}));
        brain.send(json!({"type": 7}));
        brain.send(json!({"type": "something.new", "x": 1}));
        brain.send(json!({"type": "command", "kind": "press", "element": 1})); // no id: cannot be answered
        brain.send(json!({"type": "confirm"})); // no id
        brain.send(json!({"type": "say", "audio": true, "rate": "fast"})); // bad rate
        brain.send_bytes(&[0, 1]); // audio with no speaker
        brain.send(json!({"type": "observe", "id": "still-alive"}));
        out = brain.recv("result");
    });
    assert_eq!((&out["id"], &out["ok"]), (&json!("still-alive"), &json!(true)));
}

#[test]
fn confirm_is_asked_and_answered() {
    let confirm = FakeConfirm::new(Some(true));
    let mut replies = Vec::new();
    play(&Parts { confirm: Some(confirm.clone()), ..Parts::default() }, |brain, _| {
        brain.hello();
        brain.send(json!({"type": "confirm", "id": "c1", "command": "press \"Send\"", "reason": "sends a message"}));
        replies.push(brain.recv("confirm.reply"));
        brain.send(json!({"type": "step", "n": 1, "command": "press \"Send\"", "state": "running"}));
        brain.sync();
    });
    assert_eq!(*confirm.asked.lock().unwrap(), vec![("c1".to_string(), "press \"Send\"".to_string(), "sends a message".to_string())]);
    assert_eq!(replies, vec![json!({"type": "confirm.reply", "id": "c1", "ok": true})]);
    assert!(confirm.dismissed.load(Ordering::SeqCst) >= 1); // the box is closed once the step moves on
}

#[test]
fn confirm_declined() {
    let mut reply = Value::Null;
    play(&Parts { confirm: Some(FakeConfirm::new(Some(false))), ..Parts::default() }, |brain, _| {
        brain.hello();
        brain.send(json!({"type": "confirm", "id": "c2", "command": "key alt+f4", "reason": "closes"}));
        reply = brain.recv("confirm.reply");
    });
    assert_eq!(reply["ok"], false);
}

#[test]
fn speech_is_played_at_the_given_rate() {
    let speaker = RecordingSpeaker::quiet();
    play(&Parts { speaker: Some(speaker.clone()), ..Parts::default() }, |brain, _| {
        brain.hello();
        brain.send(json!({"type": "say", "text": "Done.", "rate": 22050, "audio": true}));
        brain.send_bytes(&[1, 0, 2, 0]);
        brain.send_bytes(&[3, 0]);
        brain.send(json!({"type": "say.end"}));
        brain.send(json!({"type": "say", "text": "Text only.", "audio": false}));
        brain.sync();
    });
    let events = speaker.events();
    assert_eq!(
        events[..4],
        [SpeakerEvent::Begin(22050), SpeakerEvent::Feed(vec![1, 0, 2, 0]), SpeakerEvent::Feed(vec![3, 0]), SpeakerEvent::End]
    );
    assert!(!events.contains(&SpeakerEvent::Begin(16000))); // no audio follows a text-only say
}

#[test]
fn talk_keys_stream_the_microphone_between_start_and_end() {
    let (mic, speaker) = (FakeMic::new(), RecordingSpeaker::quiet());
    let mut got = Vec::new();
    let parts = Parts { microphone: Some(mic.clone()), speaker: Some(speaker.clone()), ..Parts::default() };
    play(&parts, |brain, keys| {
        brain.hello();
        brain.sync();
        let now = Instant::now();
        keys.hotkey_at(Hotkey::TalkStart, now - Duration::from_secs(1)); // held for a second
        keys.hotkey_at(Hotkey::TalkEnd, now);
        for _ in 0..4 {
            got.push(brain.next());
        }
    });
    assert_eq!(
        got,
        vec![
            Got::Text(json!({"type": "audio.start", "rate": 16000})),
            Got::Bytes(first_chunk()),
            Got::Bytes(second_chunk()),
            Got::Text(json!({"type": "audio.end"})),
        ]
    );
    assert!(speaker.events().contains(&SpeakerEvent::Stop)); // talking cuts the agent's speech off
    assert!(!mic.is_recording());
}

#[test]
fn a_slip_of_the_fingers_is_cancelled_and_stop_is_sent() {
    let mic = FakeMic::new();
    let mut got = Vec::new();
    let parts = Parts { microphone: Some(mic.clone()), speaker: Some(RecordingSpeaker::quiet()), ..Parts::default() };
    play(&parts, |brain, keys| {
        brain.hello();
        brain.sync();
        let now = Instant::now();
        keys.hotkey_at(Hotkey::TalkStart, now);
        keys.hotkey_at(Hotkey::TalkEnd, now + Duration::from_millis(50)); // released at once
        got.push(brain.recv("audio.cancel"));
        keys.hotkey(Hotkey::Stop);
        got.push(brain.recv("stop"));
    });
    assert_eq!(got, vec![json!({"type": "audio.cancel"}), json!({"type": "stop"})]);
    assert!(!mic.is_recording());
}

#[test]
fn esc_twice_while_talking_drops_the_recording() {
    let mic = FakeMic::new();
    let mut got = Vec::new();
    play(&Parts { microphone: Some(mic.clone()), ..Parts::default() }, |brain, keys| {
        brain.hello();
        brain.sync();
        keys.hotkey_at(Hotkey::TalkStart, Instant::now() - Duration::from_secs(1));
        keys.hotkey(Hotkey::Stop);
        got = (0..5).map(|_| brain.next()).collect();
    });
    let kinds: Vec<&str> = got.iter().map(Got::kind).collect();
    assert_eq!(kinds, ["audio.start", "stop", "bytes", "bytes", "audio.cancel"]);
    assert!(!mic.is_recording());
}

#[test]
fn talk_keys_without_a_working_microphone_cancel_at_once() {
    let mic = FakeMic::new();
    mic.fail.store(true, Ordering::SeqCst);
    let mut got = Vec::new();
    play(&Parts { microphone: Some(mic.clone()), ..Parts::default() }, |brain, keys| {
        brain.hello();
        brain.sync();
        keys.hotkey(Hotkey::TalkStart);
        got.push(brain.next());
        got.push(brain.next());
        keys.hotkey(Hotkey::TalkEnd); // nothing is being recorded: nothing more is sent
        assert_eq!(brain.sync(), vec![]);
    });
    assert_eq!(got, vec![Got::Text(json!({"type": "audio.start", "rate": 16000})), Got::Text(json!({"type": "audio.cancel"}))]);
}

#[test]
fn the_talk_keys_do_nothing_without_a_microphone_but_esc_twice_still_stops() {
    play(&Parts::default(), |brain, keys| {
        brain.hello();
        brain.sync();
        keys.hotkey(Hotkey::TalkStart);
        keys.hotkey(Hotkey::TalkEnd);
        keys.hotkey(Hotkey::Stop);
        assert_eq!(brain.next(), Got::Text(json!({"type": "stop"})));
        assert_eq!(brain.sync(), vec![]);
    });
}

#[test]
fn reconnects_after_the_connection_drops() {
    let stage = Stage::new(&Parts::default());
    let mut first = stage.brain();
    let hello = first.recv("hello");
    first.close(); // the backend restarts
    let mut second = stage.brain();
    let again = second.recv("hello");
    second.send(json!({"type": "observe", "id": "again"}));
    let result = second.recv("result");
    stage.finish();
    assert_eq!(hello["type"], "hello");
    assert_eq!(again["type"], "hello");
    assert_eq!(result["id"], "again");
}

#[test]
fn work_asked_over_a_lost_connection_is_not_answered_on_the_next() {
    let desktop = FakeDesktop::new();
    let stage = Stage::new(&Parts { desktop: desktop.clone(), ..Parts::default() });
    let mut first = stage.brain();
    first.hello();
    first.sync();
    first.send(json!({"type": "command", "id": "lost", "kind": "press", "element": 1}));
    drop(first); // gone without a goodbye
    let mut second = stage.brain();
    second.hello();
    let seen = second.sync();
    stage.finish();
    assert!(seen.iter().all(|got| !matches!(got, Got::Text(v) if v["id"] == "lost")), "{seen:?}");
}

#[test]
fn closing_stops_it_even_when_nothing_answers() {
    // Nothing listens on this port: the companion keeps trying until it is closed.
    let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    drop(listener);
    let mut companion = Parts::default().build(&format!("ws://127.0.0.1:{port}/api/v1/live/session"));
    let handle = companion.handle();
    let runner = std::thread::spawn(move || companion.run());
    std::thread::sleep(Duration::from_millis(300));
    let asked = Instant::now();
    handle.close();
    runner.join().unwrap();
    assert!(asked.elapsed() < Duration::from_secs(2), "closing took {:?}", asked.elapsed());
}
