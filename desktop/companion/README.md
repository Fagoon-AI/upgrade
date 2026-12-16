# Upgrade companion

The part of Upgrade's Live agent that runs on the Windows computer it controls.
It connects to the Live brain in the Upgrade backend as the "computer" client
(the protocol is in `src/services/live/protocol.py`) and:

- reads the controls of the active window (UI Automation) and sends them as a list;
- presses controls, types, presses shortcuts, scrolls, and opens apps, files and websites;
- records the microphone while you hold the talk keys, and plays the agent's speech;
- shows a Yes/No box before a risky action (the same question appears in the web app);
- sends "stop" when you press Esc twice.

It has no model and makes no decisions: the brain does that.

## Keys

- Hold **Ctrl+Win**, speak, let go. Change the keys with `--talk-keys f9` or `UPGRADE_TALK_KEYS`.
- Press **Esc twice** quickly to stop what the agent is doing.

## How it starts

The desktop app starts it next to the backend and gives both the same secret:

    set UPGRADE_LIVE_SECRET=<random secret, same value as the backend's LIVE_COMPANION_SECRET>
    python -m upgrade_companion --server ws://127.0.0.1:8000/api/v1/live/session

Without the desktop app, pass a login token instead: `--token <JWT>`.
Other options: `--no-voice` (no microphone, speaker or talk keys), `--log-level DEBUG`,
`--fake` (a pretend computer, for trying the connection on any OS).
It reconnects by itself when the backend restarts.

## Check a computer

    python -m upgrade_companion doctor

prints PASS or FAIL for each thing the companion needs: reading the active
window, sending a key, the list of installed apps, the microphone, the
speaker, the talk keys, and (when credentials are set) the connection to the
backend.

## Requirements

Windows 10 or 11, Python 3.12, and `requirements.txt` (websockets, comtypes, sounddevice).
Windows that run as administrator cannot be read or controlled unless the
companion also runs as administrator.

## Tests

    python -m pytest desktop/companion/tests

The tests run on any OS with a pretend computer. The Windows parts
(`windows.py`, `sendinput.py`'s `Input`, the keyboard hook, the confirmation
box, the sound devices) have not been run on a real Windows machine yet: use
`doctor` there first.

`NOTICE` lists the code adapted from Freefall (MIT).
