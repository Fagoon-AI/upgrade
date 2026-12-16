"use client";

// The Live page's connection to the Live brain (a "viewer" client).
// Protocol: src/services/live/protocol.py in the backend.

import { useCallback, useEffect, useReducer, useRef } from "react";
import { API_BASE_URL } from "@/utils/api/api";
import { MIC_RATE, PcmPlayer, startMic } from "./audio";

export type Connection = "connecting" | "open" | "closed" | "signed-out";
export type LiveStatus = "idle" | "listening" | "thinking" | "acting" | "speaking" | "waiting";
export type StepState = "running" | "done" | "failed" | "denied" | "declined";

export interface LiveModel {
  provider: string;
  name: string;
}

export type LogItem =
  | { kind: "step"; n: number; command: string; state: StepState; detail?: string }
  | { kind: "say"; text: string }
  | { kind: "error"; message: string };

export interface LiveRequest {
  id: number;
  text?: string;
  source?: "voice" | "text";
  items: LogItem[];
  done?: { ok: boolean; summary: string };
}

export interface Confirmation {
  id: string;
  command: string;
  reason: string;
}

export interface LiveState {
  connection: Connection;
  status: LiveStatus;
  speech: { stt: boolean; tts: boolean };
  computer: { connected: boolean; name: string };
  model: LiveModel | null;
  speak: boolean;
  requests: LiveRequest[];
  confirmation: Confirmation | null;
  recording: boolean;
  micError: string | null;
}

/** What the brain sends, as far as this page uses it. */
type ServerMessage =
  | {
      type: "ready";
      speech?: { stt?: boolean; tts?: boolean };
      computer?: { connected?: boolean; name?: string };
      model?: LiveModel;
      settings?: { speak?: boolean };
    }
  | { type: "computer"; connected?: boolean; name?: string }
  | { type: "status"; state: LiveStatus }
  | { type: "transcript"; text: string; source?: "voice" | "text" }
  | { type: "step"; n: number; command: string; state: StepState; detail?: string }
  | { type: "confirm"; id: string; command: string; reason?: string }
  | { type: "say"; text: string; rate?: number; audio?: boolean }
  | { type: "say.end" }
  | { type: "done"; ok: boolean; summary?: string }
  | { type: "error"; message: string };

type Action =
  | { type: "message"; message: ServerMessage }
  | { type: "connection"; connection: Connection }
  | { type: "recording"; recording: boolean; micError?: string | null }
  | { type: "speak"; speak: boolean }
  | { type: "model"; model: LiveModel }
  | { type: "confirmation.close" };

const MAX_REQUESTS = 50;
const SIGNED_OUT_CODES = [1008, 4401, 4403];

const initialState: LiveState = {
  connection: "connecting",
  status: "idle",
  speech: { stt: false, tts: false },
  computer: { connected: false, name: "" },
  model: null,
  speak: true,
  requests: [],
  confirmation: null,
  recording: false,
  micError: null,
};

let nextRequestId = 1;

/** Add `item` to the request that is running, or start one for it. */
function withItem(requests: LiveRequest[], update: (request: LiveRequest) => LiveRequest): LiveRequest[] {
  const last = requests[requests.length - 1];
  if (last && !last.done) return [...requests.slice(0, -1), update(last)];
  return [...requests, update({ id: nextRequestId++, items: [] })].slice(-MAX_REQUESTS);
}

function onMessage(state: LiveState, message: ServerMessage): LiveState {
  switch (message.type) {
    case "ready":
      return {
        ...state,
        connection: "open",
        speech: { stt: !!message.speech?.stt, tts: !!message.speech?.tts },
        computer: { connected: !!message.computer?.connected, name: message.computer?.name || "" },
        model: message.model?.name ? message.model : state.model,
        speak: message.settings?.speak ?? state.speak,
      };
    case "computer":
      return { ...state, computer: { connected: !!message.connected, name: message.name || "" } };
    case "status":
      return {
        ...state,
        status: message.state,
        // Somebody answered the question elsewhere, or it timed out.
        confirmation: message.state === "waiting" ? state.confirmation : null,
      };
    case "transcript": {
      const last = state.requests[state.requests.length - 1];
      const request = { text: message.text, source: message.source };
      const requests =
        last && !last.done && !last.text && !last.items.length
          ? [...state.requests.slice(0, -1), { ...last, ...request }]
          : [...state.requests, { id: nextRequestId++, items: [], ...request }].slice(-MAX_REQUESTS);
      return { ...state, requests };
    }
    case "step": {
      const step: LogItem = {
        kind: "step",
        n: message.n,
        command: message.command,
        state: message.state,
        detail: message.detail,
      };
      const requests = withItem(state.requests, (request) => {
        const known = request.items.some((item) => item.kind === "step" && item.n === step.n);
        const items = known
          ? request.items.map((item) => (item.kind === "step" && item.n === step.n ? step : item))
          : [...request.items, step];
        return { ...request, items };
      });
      const answered =
        state.confirmation && message.state !== "running" && message.command === state.confirmation.command;
      return { ...state, requests, confirmation: answered ? null : state.confirmation };
    }
    case "say":
      return {
        ...state,
        requests: withItem(state.requests, (r) => ({ ...r, items: [...r.items, { kind: "say", text: message.text }] })),
      };
    case "error":
      return {
        ...state,
        requests: withItem(state.requests, (r) => ({
          ...r,
          items: [...r.items, { kind: "error", message: message.message }],
        })),
      };
    case "confirm":
      return {
        ...state,
        confirmation: { id: message.id, command: message.command, reason: message.reason || "" },
      };
    case "done": {
      const done = { ok: !!message.ok, summary: message.summary || "" };
      return { ...state, confirmation: null, requests: withItem(state.requests, (r) => ({ ...r, done })) };
    }
    default:
      return state;
  }
}

function reducer(state: LiveState, action: Action): LiveState {
  switch (action.type) {
    case "message":
      return onMessage(state, action.message);
    case "connection":
      return action.connection === "open"
        ? { ...state, connection: "open" }
        : { ...state, connection: action.connection, status: "idle", confirmation: null };
    case "recording":
      return { ...state, recording: action.recording, micError: action.micError ?? null };
    case "speak":
      return { ...state, speak: action.speak };
    case "model":
      return { ...state, model: action.model };
    case "confirmation.close":
      return { ...state, confirmation: null };
  }
}

/** The Live endpoint, reached the same way as the rest of the API (through the web app's own address unless a base URL is configured). */
export function liveSocketUrl(): string {
  const base = API_BASE_URL.startsWith("http") ? API_BASE_URL : window.location.origin;
  const url = new URL("/api/v1/live/session", base);
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  return url.toString();
}

interface Recording {
  stop: (() => Promise<void>) | null; // null while the microphone is still opening
  released: boolean;
  streaming: boolean;
  startedAt: number;
}

export function useLiveSession() {
  const [state, dispatch] = useReducer(reducer, initialState);
  const socketRef = useRef<WebSocket | null>(null);
  const playerRef = useRef<PcmPlayer | null>(null);
  const speechRef = useRef({ rate: MIC_RATE, audio: false }); // the "say" whose audio is arriving
  const speakRef = useRef(state.speak);
  const recordingRef = useRef<Recording | null>(null);

  useEffect(() => {
    speakRef.current = state.speak;
  }, [state.speak]);

  const send = useCallback((type: string, body: Record<string, unknown> = {}): boolean => {
    const socket = socketRef.current;
    if (socket?.readyState !== WebSocket.OPEN) return false;
    socket.send(JSON.stringify({ type, ...body }));
    return true;
  }, []);

  useEffect(() => {
    const player = new PcmPlayer();
    playerRef.current = player;
    let unmounted = false;
    let attempts = 0;
    let renewed = false; // tried renewing the login since the last successful sign-in
    let timer: ReturnType<typeof setTimeout> | undefined;

    const connect = () => {
      dispatch({ type: "connection", connection: "connecting" });
      const socket = new WebSocket(liveSocketUrl());
      socket.binaryType = "arraybuffer";
      socketRef.current = socket;
      socket.onopen = () => socket.send(JSON.stringify({ type: "hello", role: "viewer" }));
      socket.onmessage = (event: MessageEvent<string | ArrayBuffer>) => {
        if (typeof event.data !== "string") {
          if (speechRef.current.audio && speakRef.current) player.play(event.data, speechRef.current.rate);
          return;
        }
        let message: ServerMessage;
        try {
          message = JSON.parse(event.data);
        } catch {
          return;
        }
        if (message.type === "ready") {
          attempts = 0;
          renewed = false;
        }
        else if (message.type === "say") speechRef.current = { rate: message.rate || MIC_RATE, audio: !!message.audio };
        else if (message.type === "say.end") speechRef.current.audio = false;
        dispatch({ type: "message", message });
      };
      socket.onclose = (event) => {
        if (socketRef.current === socket) socketRef.current = null;
        if (unmounted) return;
        speechRef.current.audio = false;
        if (SIGNED_OUT_CODES.includes(event.code)) {
          // The login token lasts half an hour. An ordinary API call renews it
          // from the refresh token; then the socket can sign in again.
          if (event.code === 4401 && !renewed) {
            renewed = true;
            const base = API_BASE_URL.startsWith("http") ? API_BASE_URL : window.location.origin;
            fetch(new URL("/api/v1/live/status", base).toString(), { credentials: "include" })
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
      player.close();
    };
  }, []);

  // A question nobody answers counts as "no" after a minute: stop showing it.
  useEffect(() => {
    if (!state.confirmation) return;
    const timer = setTimeout(() => dispatch({ type: "confirmation.close" }), 60000);
    return () => clearTimeout(timer);
  }, [state.confirmation]);

  const sendText = useCallback(
    (text: string): boolean => {
      const request = text.trim();
      return !!request && send("text", { text: request });
    },
    [send],
  );

  const stop = useCallback(() => {
    playerRef.current?.stop();
    send("stop");
  }, [send]);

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

  const setModel = useCallback(
    (model: LiveModel) => {
      if (send("settings", { model })) dispatch({ type: "model", model });
    },
    [send],
  );

  /** Hold to talk: call on press. */
  const startTalking = useCallback(async () => {
    if (recordingRef.current || socketRef.current?.readyState !== WebSocket.OPEN) return;
    const recording: Recording = { stop: null, released: false, streaming: false, startedAt: 0 };
    recordingRef.current = recording;
    playerRef.current?.stop(); // don't record the brain's own voice
    dispatch({ type: "recording", recording: true });
    try {
      const stopMic = await startMic((pcm) => {
        const socket = socketRef.current;
        if (recording.streaming && socket?.readyState === WebSocket.OPEN) socket.send(pcm);
      });
      if (recording.released) {
        // Let go before the microphone was open: nothing was said.
        await stopMic();
        return;
      }
      recording.stop = stopMic;
      recording.startedAt = Date.now();
      recording.streaming = send("audio.start", { rate: MIC_RATE });
    } catch (error) {
      if (recordingRef.current === recording) recordingRef.current = null;
      const denied = error instanceof DOMException && error.name === "NotAllowedError";
      dispatch({
        type: "recording",
        recording: false,
        micError: denied
          ? "Microphone access was blocked. Allow it for this site to talk."
          : error instanceof Error
            ? error.message
            : "The microphone could not be opened.",
      });
    }
  }, [send]);

  /** Hold to talk: call on release. */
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
    send(Date.now() - recording.startedAt < 300 ? "audio.cancel" : "audio.end");
  }, [send]);

  return { state, sendText, stop, answer, setSpeak, setModel, startTalking, stopTalking };
}
