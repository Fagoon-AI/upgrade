"use client";

// One Live session for the whole web app. The provider owns the WebSocket to
// the Live brain (as a "viewer"), the microphone and the speaker, and keeps
// them across page changes; the orb, the Live page, the status bar, the
// command palette and onboarding all read from it.
// Protocol: src/services/live/protocol.py in the backend (version 2).

import React, { createContext, useCallback, useContext, useEffect, useMemo, useReducer, useRef, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import { MIC_RATE, PcmPlayer, frameLevel, startMic } from "@/app/live/audio";
import {
  type AssistantMood,
  type LiveModel,
  type LiveProfile,
  type LiveState,
  type ServerMessage,
  SIGNED_OUT_CODES,
  apiOrigin,
  initialState,
  liveSocketUrl,
  moodOf,
  reducer,
  safePath,
} from "@/app/live/session";
import { getProfile, putProfile } from "./api";
import { playCue, setSoundsMuted } from "./sounds";

const HANDS_FREE_KEY = "upgrade.live.handsFree";
const SOUNDS_KEY = "upgrade.live.sounds";

/** Loudness of the microphone and of the speech being played, 0 to 1. */
export interface Levels {
  mic: number;
  out: number;
}

interface TalkOptions {
  /** End the recording by itself when the speaker pauses (a tap); false: until stopTalking (a hold). */
  auto?: boolean;
}

export interface LiveContextValue {
  state: LiveState;
  mood: AssistantMood;
  /** The assistant's name: the wake word is "Hey <name>". */
  name: string;
  /** Read every animation frame by the core; not React state. */
  levels: () => Levels;
  sendText: (text: string) => boolean;
  /** Send a typed request and show the assistant's panel. */
  ask: (text: string) => boolean;
  stop: () => void;
  answer: (id: string, ok: boolean) => void;
  setSpeak: (speak: boolean) => void;
  setConfirmations: (confirmations: boolean) => void;
  setModel: (model: LiveModel) => void;
  startTalking: (options?: TalkOptions) => Promise<void>;
  stopTalking: () => Promise<void>;
  cancelTalking: () => void;
  /** Hands-free: stream this browser's microphone and wait for the wake word. */
  setHandsFree: (on: boolean) => Promise<void>;
  /** As if the wake word had been said (needs hands-free listening somewhere). */
  wake: () => void;
  /** What the orb does when pressed: wake, start a request, finish it, or interrupt. */
  talk: () => void;
  /** Save part of the profile. Resolves false when it could not be saved. */
  saveProfile: (patch: Partial<LiveProfile>) => Promise<boolean>;
  panelOpen: boolean;
  /** The panel opened by itself (something happened) rather than by the user. */
  panelAuto: boolean;
  setPanelOpen: (open: boolean) => void;
  /** The user touched the panel: it stays until they close it. */
  keepPanel: () => void;
  sounds: boolean;
  setSounds: (on: boolean) => void;
}

const LiveContext = createContext<LiveContextValue | null>(null);

export function useLive(): LiveContextValue {
  const value = useContext(LiveContext);
  if (!value) throw new Error("useLive needs a LiveProvider above it");
  return value;
}

/** The same, for places that also render without the provider (auth pages). */
export function useLiveOptional(): LiveContextValue | null {
  return useContext(LiveContext);
}

interface Recording {
  stop: (() => Promise<void>) | null; // null while the microphone is still opening
  released: boolean;
  streaming: boolean;
  startedAt: number;
}

interface Listening {
  stop: (() => Promise<void>) | null;
  cancelled: boolean;
  streaming: boolean;
}

function micErrorText(error: unknown): string {
  const denied = error instanceof DOMException && error.name === "NotAllowedError";
  if (denied) return "Microphone access was blocked. Allow it for this site to talk.";
  return error instanceof Error ? error.message : "The microphone could not be opened.";
}

/** Space is the talk key only when it would otherwise do nothing. */
function spaceIsFree(pathname: string): boolean {
  if (pathname.startsWith("/workflow") || pathname.startsWith("/coder")) return false; // Space pans or types there
  const active = document.activeElement as HTMLElement | null;
  if (!active || active === document.body || active === document.documentElement) return true;
  if (active.dataset?.talkKey === "true") return true; // the orb itself
  if (["INPUT", "TEXTAREA", "SELECT", "BUTTON", "A", "SUMMARY", "VIDEO", "AUDIO", "IFRAME"].includes(active.tagName)) return false;
  if (active.isContentEditable) return false;
  return !active.closest('[role="dialog"],[role="menu"],[role="listbox"],[role="textbox"],[contenteditable="true"],[tabindex]:not([tabindex="-1"])');
}

export function LiveProvider({ enabled, children }: { enabled: boolean; children: React.ReactNode }) {
  const [state, dispatch] = useReducer(reducer, initialState);
  const [panel, setPanel] = useState({ open: false, auto: false });
  const [sounds, setSoundsState] = useState(true);
  const router = useRouter();
  const pathname = usePathname() || "/";

  const socketRef = useRef<WebSocket | null>(null);
  const playerRef = useRef<PcmPlayer | null>(null);
  const speechRef = useRef({ rate: MIC_RATE, audio: false, heard: false }); // the "say" whose audio is arriving
  const recordingRef = useRef<Recording | null>(null);
  const listeningRef = useRef<Listening | null>(null);
  const micRef = useRef({ level: 0, at: 0 });
  const stateRef = useRef(state);
  const routerRef = useRef(router);
  const pathnameRef = useRef(pathname);
  stateRef.current = state;
  routerRef.current = router;
  pathnameRef.current = pathname;

  const send = useCallback((type: string, body: Record<string, unknown> = {}): boolean => {
    const socket = socketRef.current;
    if (socket?.readyState !== WebSocket.OPEN) return false;
    socket.send(JSON.stringify({ type, ...body }));
    return true;
  }, []);

  const levels = useCallback((): Levels => {
    const mic = micRef.current;
    // No frame for a while: the microphone is closed.
    const fresh = performance.now() - mic.at < 400;
    return { mic: fresh ? mic.level : 0, out: playerRef.current?.level() ?? 0 };
  }, []);

  const onFrameLevel = useCallback((pcm: ArrayBuffer): number => {
    const level = frameLevel(pcm);
    micRef.current = { level, at: performance.now() };
    return level;
  }, []);

  /** The assistant has something to show: open its panel, to close again by itself. */
  const showPanel = useCallback(() => {
    setPanel((current) => (current.open ? current : { open: true, auto: true }));
  }, []);

  // ---- hands-free -------------------------------------------------------

  const stopListening = useCallback(
    async (remember: boolean) => {
      const listening = listeningRef.current;
      listeningRef.current = null;
      if (remember) {
        try {
          localStorage.removeItem(HANDS_FREE_KEY);
        } catch {
          // private mode: nothing to forget
        }
      }
      if (!listening) return;
      listening.cancelled = true;
      if (listening.streaming) send("listen.stop");
      listening.streaming = false;
      dispatch({ type: "handsFree", handsFree: false });
      await listening.stop?.();
    },
    [send],
  );

  const startListening = useCallback(async () => {
    if (listeningRef.current || socketRef.current?.readyState !== WebSocket.OPEN) return;
    const listening: Listening = { stop: null, cancelled: false, streaming: false };
    listeningRef.current = listening;
    try {
      const stopMic = await startMic((pcm) => {
        onFrameLevel(pcm);
        const socket = socketRef.current;
        if (listening.streaming && socket?.readyState === WebSocket.OPEN) socket.send(pcm);
      });
      if (listening.cancelled) {
        await stopMic();
        return;
      }
      listening.stop = stopMic;
      listening.streaming = send("listen.start", { rate: MIC_RATE });
      dispatch({ type: "handsFree", handsFree: true });
      try {
        localStorage.setItem(HANDS_FREE_KEY, "1");
      } catch {
        // private mode: the choice lasts until the page is closed
      }
    } catch (error) {
      if (listeningRef.current === listening) listeningRef.current = null;
      dispatch({ type: "handsFree", handsFree: false, micError: micErrorText(error) });
    }
  }, [onFrameLevel, send]);

  // ---- push to talk -----------------------------------------------------

  const stopTalking = useCallback(async () => {
    const recording = recordingRef.current;
    if (!recording || recording.released) return;
    recording.released = true;
    recordingRef.current = null;
    dispatch({ type: "recording", recording: false });
    if (!recording.stop) return; // startTalking closes the microphone when it opens
    await recording.stop(); // the last frames go out before audio.end
    if (!recording.streaming) return;
    recording.streaming = false;
    // A tap is not a request.
    const sent = Date.now() - recording.startedAt >= 300;
    send(sent ? "audio.end" : "audio.cancel");
    if (sent) playCue("sent");
  }, [send]);

  const cancelTalking = useCallback(() => {
    const recording = recordingRef.current;
    if (!recording || recording.released) return;
    recording.released = true;
    recordingRef.current = null;
    dispatch({ type: "recording", recording: false });
    if (recording.streaming) send("audio.cancel");
    recording.streaming = false;
    void recording.stop?.();
  }, [send]);

  const startTalking = useCallback(
    async ({ auto = false }: TalkOptions = {}) => {
      if (listeningRef.current) {
        // The microphone is already streaming hands-free: ask the brain to take a request now.
        playerRef.current?.stop();
        send("wake");
        return;
      }
      if (recordingRef.current || socketRef.current?.readyState !== WebSocket.OPEN) return;
      const recording: Recording = { stop: null, released: false, streaming: false, startedAt: 0 };
      recordingRef.current = recording;
      playerRef.current?.stop(); // don't record the brain's own voice
      dispatch({ type: "recording", recording: true });
      showPanel();
      // A tap ends by itself: after something was said, a pause finishes the request.
      const pause = { floor: 0.01, spoke: false, quietSince: 0 };
      try {
        const stopMic = await startMic((pcm) => {
          const level = onFrameLevel(pcm);
          const socket = socketRef.current;
          if (!recording.streaming || socket?.readyState !== WebSocket.OPEN) return;
          socket.send(pcm);
          if (!auto || recording.released) return;
          const now = Date.now();
          const age = now - recording.startedAt;
          if (age < 400) pause.floor = Math.max(pause.floor, Math.min(0.05, level * 1.5));
          if (level > Math.max(0.02, pause.floor * 2)) {
            pause.spoke = true;
            pause.quietSince = 0;
          } else if (!pause.quietSince) {
            pause.quietSince = now;
          }
          if (pause.spoke && pause.quietSince && now - pause.quietSince > 1300) void stopTalking();
          else if (!pause.spoke && age > 8000) cancelTalking();
          else if (age > 60000) void stopTalking();
        });
        if (recording.released) {
          // Let go before the microphone was open: nothing was said.
          await stopMic();
          return;
        }
        recording.stop = stopMic;
        recording.startedAt = Date.now();
        recording.streaming = send("audio.start", { rate: MIC_RATE });
        playCue("listen");
      } catch (error) {
        if (recordingRef.current === recording) recordingRef.current = null;
        dispatch({ type: "recording", recording: false, micError: micErrorText(error) });
      }
    },
    [cancelTalking, onFrameLevel, send, showPanel, stopTalking],
  );

  const setHandsFree = useCallback(
    async (on: boolean) => {
      if (!on) return stopListening(true);
      // The computer's own microphone is already listening: this browser stays out of it.
      if (stateRef.current.listening.source === "computer" && stateRef.current.listening.mode !== "off") return;
      cancelTalking();
      await startListening();
    },
    [cancelTalking, startListening, stopListening],
  );

  // ---- the connection ---------------------------------------------------

  useEffect(() => {
    if (!enabled) {
      dispatch({ type: "connection", connection: "off" });
      return;
    }
    const player = new PcmPlayer();
    playerRef.current = player;
    let unmounted = false;
    let attempts = 0;
    let renewed = false; // tried renewing the login since the last successful sign-in
    let timer: ReturnType<typeof setTimeout> | undefined;

    /** After a reload: listen again if the user had hands-free on and the microphone is already allowed. */
    const resumeHandsFree = async (message: Extract<ServerMessage, { type: "ready" }>) => {
      if (!message.speech?.stt || message.listening?.source === "computer") return;
      try {
        if (localStorage.getItem(HANDS_FREE_KEY) !== "1") return;
        const permission = await navigator.permissions.query({ name: "microphone" as PermissionName });
        if (permission.state === "granted" && !unmounted) await startListening();
      } catch {
        // This browser cannot say whether the microphone is allowed: wait for a click.
      }
    };

    const onMessage = (message: ServerMessage) => {
      switch (message.type) {
        case "ready": {
          attempts = 0;
          renewed = false;
          const listening = listeningRef.current;
          if (listening?.stop) listening.streaming = send("listen.start", { rate: MIC_RATE }); // reconnected mid-listen
          else void resumeHandsFree(message);
          if (!message.profile) {
            // An older brain does not send the profile: ask for it once.
            void getProfile().then((profile) => !unmounted && profile && dispatch({ type: "profile", profile }));
          }
          break;
        }
        case "say":
          speechRef.current = { rate: message.rate || MIC_RATE, audio: !!message.audio, heard: speechRef.current.heard || !!message.audio };
          break;
        case "say.end":
          speechRef.current.audio = false;
          break;
        case "listening": {
          const mine = listeningRef.current;
          if (message.mode === "awake") showPanel();
          // After an answer it keeps listening for a moment; that is not a new wake.
          if (mine && message.mode === "awake" && message.source !== "computer" && !message.follow_up) playCue("wake");
          // The computer took over, or listening was stopped elsewhere: close this microphone.
          if (mine?.streaming && (message.mode === "off" || message.source === "computer")) {
            mine.streaming = false; // the brain already knows
            void stopListening(false);
          }
          break;
        }
        case "confirm":
          playCue("confirm");
          showPanel();
          break;
        case "transcript":
          speechRef.current.heard = false;
          showPanel();
          break;
        case "done":
          // A spoken answer is its own "finished" sound.
          if (!message.ok) playCue("error");
          else if (!speechRef.current.heard) playCue("done");
          speechRef.current.heard = false;
          break;
        case "navigate": {
          const path = safePath(message.path);
          if (path) routerRef.current.push(path);
          break;
        }
      }
    };

    const connect = () => {
      dispatch({ type: "connection", connection: "connecting" });
      const socket = new WebSocket(liveSocketUrl());
      socket.binaryType = "arraybuffer";
      socketRef.current = socket;
      socket.onopen = () => socket.send(JSON.stringify({ type: "hello", role: "viewer" }));
      socket.onmessage = (event: MessageEvent<string | ArrayBuffer>) => {
        if (typeof event.data !== "string") {
          if (speechRef.current.audio && stateRef.current.speak) player.play(event.data, speechRef.current.rate);
          return;
        }
        let message: ServerMessage;
        try {
          message = JSON.parse(event.data);
        } catch {
          return;
        }
        if (!message || typeof message !== "object") return;
        onMessage(message);
        dispatch({ type: "message", message });
      };
      socket.onclose = (event) => {
        if (socketRef.current === socket) socketRef.current = null;
        if (unmounted) return;
        speechRef.current.audio = false;
        const listening = listeningRef.current;
        if (listening) listening.streaming = false; // "ready" starts it again
        if (SIGNED_OUT_CODES.includes(event.code)) {
          // The login token lasts half an hour. An ordinary API call renews it
          // from the refresh token; then the socket can sign in again.
          if (event.code === 4401 && !renewed) {
            renewed = true;
            fetch(new URL("/api/v1/live/status", apiOrigin()).toString(), { credentials: "include" })
              .then((response) => {
                if (unmounted) return;
                if (response.ok) connect();
                else dispatch({ type: "connection", connection: "signed-out" });
              })
              .catch(() => !unmounted && dispatch({ type: "connection", connection: "signed-out" }));
            return;
          }
          dispatch({ type: "connection", connection: "signed-out" });
          return;
        }
        dispatch({ type: "connection", connection: "closed" });
        timer = setTimeout(connect, Math.min(15000, 1000 * 2 ** attempts++));
      };
    };
    connect();

    return () => {
      unmounted = true;
      clearTimeout(timer);
      socketRef.current?.close();
      socketRef.current = null;
      const recording = recordingRef.current;
      recordingRef.current = null;
      if (recording) {
        recording.released = true;
        void recording.stop?.();
      }
      const listening = listeningRef.current;
      listeningRef.current = null;
      if (listening) {
        listening.cancelled = true;
        void listening.stop?.();
      }
      player.close();
      playerRef.current = null;
    };
  }, [enabled, send, showPanel, startListening, stopListening]);

  // A question nobody answers counts as "no" after a minute: stop showing it.
  useEffect(() => {
    if (!state.confirmation) return;
    const timer = setTimeout(() => dispatch({ type: "confirmation.close" }), 60000);
    return () => clearTimeout(timer);
  }, [state.confirmation]);

  // ---- sounds -----------------------------------------------------------

  useEffect(() => {
    try {
      setSoundsState(localStorage.getItem(SOUNDS_KEY) !== "0");
    } catch {
      // private mode: sounds stay on
    }
  }, []);

  useEffect(() => {
    setSoundsMuted(!sounds || !state.speak);
  }, [sounds, state.speak]);

  const setSounds = useCallback((on: boolean) => {
    setSoundsState(on);
    try {
      localStorage.setItem(SOUNDS_KEY, on ? "1" : "0");
    } catch {
      // private mode
    }
  }, []);

  const setPanelOpen = useCallback((open: boolean) => {
    setPanel((current) => {
      if (current.open !== open) playCue(open ? "open" : "close");
      return { open, auto: false };
    });
  }, []);

  // ---- requests and settings ---------------------------------------------

  const sendText = useCallback(
    (text: string): boolean => {
      const request = text.trim();
      if (!request) return false;
      cancelTalking(); // typing replaces a recording that was under way
      return send("text", { text: request });
    },
    [cancelTalking, send],
  );

  const ask = useCallback(
    (text: string): boolean => {
      const sent = sendText(text);
      if (sent) showPanel();
      return sent;
    },
    [sendText, showPanel],
  );

  const stop = useCallback(() => {
    playerRef.current?.stop();
    cancelTalking();
    send("stop");
  }, [cancelTalking, send]);

  const answer = useCallback(
    (id: string, ok: boolean) => {
      send("confirm.reply", { id, ok });
      dispatch({ type: "confirmation.close" });
    },
    [send],
  );

  const setSpeak = useCallback(
    (speak: boolean) => {
      if (!speak) playerRef.current?.stop();
      dispatch({ type: "speak", speak });
      send("settings", { speak });
    },
    [send],
  );

  const setConfirmations = useCallback(
    (confirmations: boolean) => {
      if (send("settings", { confirmations })) dispatch({ type: "confirmations", confirmations });
    },
    [send],
  );

  const setModel = useCallback(
    (model: LiveModel) => {
      if (send("settings", { model })) dispatch({ type: "model", model });
    },
    [send],
  );

  const wake = useCallback(() => {
    playerRef.current?.stop();
    send("wake");
  }, [send]);

  const talk = useCallback(() => {
    const current = stateRef.current;
    if (current.connection !== "open" || current.confirmation) return;
    if (current.status === "thinking" || current.status === "acting") {
      stop();
    } else if (current.listening.mode !== "off") {
      // Hands-free, here or on the computer: one press is the wake word (and cuts speech short).
      wake();
    } else if (recordingRef.current) {
      void stopTalking();
    } else if (current.status === "speaking") {
      stop();
    } else if (current.speech.stt) {
      void startTalking({ auto: true });
    }
  }, [startTalking, stop, stopTalking, wake]);

  const saveProfile = useCallback(async (patch: Partial<LiveProfile>): Promise<boolean> => {
    const saved = await putProfile(patch);
    if (!saved) return false;
    dispatch({ type: "profile", profile: { ...patch, ...saved } });
    return true;
  }, []);

  // ---- the talk key -------------------------------------------------------

  useEffect(() => {
    if (!enabled) return;
    let held = false;
    const down = (event: KeyboardEvent) => {
      if (event.code !== "Space" || event.repeat || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
      const current = stateRef.current;
      if (current.connection !== "open" || !current.speech.stt || current.confirmation) return;
      if (!spaceIsFree(pathnameRef.current)) return;
      event.preventDefault();
      if (current.listening.mode !== "off") {
        wake();
        return;
      }
      held = true;
      void startTalking();
    };
    const up = (event: KeyboardEvent) => {
      if (event.code !== "Space" || !held) return;
      held = false;
      void stopTalking();
    };
    const blur = () => {
      if (!held) return;
      held = false;
      void stopTalking();
    };
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);
    window.addEventListener("blur", blur);
    return () => {
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up);
      window.removeEventListener("blur", blur);
    };
  }, [enabled, startTalking, stopTalking, wake]);

  const keepPanel = useCallback(() => {
    setPanel((current) => (current.auto ? { ...current, auto: false } : current));
  }, []);

  const mood = moodOf(state);
  const name = state.profile?.assistant?.trim() || "Upgrade";

  const value = useMemo<LiveContextValue>(
    () => ({
      state,
      mood,
      name,
      levels,
      sendText,
      ask,
      stop,
      answer,
      setSpeak,
      setConfirmations,
      setModel,
      startTalking,
      stopTalking,
      cancelTalking,
      setHandsFree,
      wake,
      talk,
      saveProfile,
      panelOpen: panel.open,
      panelAuto: panel.auto,
      setPanelOpen,
      keepPanel,
      sounds,
      setSounds,
    }),
    [
      state,
      mood,
      name,
      levels,
      sendText,
      ask,
      stop,
      answer,
      setSpeak,
      setConfirmations,
      setModel,
      startTalking,
      stopTalking,
      cancelTalking,
      setHandsFree,
      wake,
      talk,
      saveProfile,
      panel,
      setPanelOpen,
      keepPanel,
      sounds,
      setSounds,
    ],
  );

  return <LiveContext.Provider value={value}>{children}</LiveContext.Provider>;
}
