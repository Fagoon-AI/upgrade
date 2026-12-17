// The state of a Live session as a viewer sees it, and how the brain's
// messages change it. No React here: LiveProvider owns the socket.
// Protocol: src/services/live/protocol.py in the backend (version 2).

import { API_BASE_URL } from "@/utils/api/api";

export type Connection = "off" | "connecting" | "open" | "closed" | "signed-out";
export type LiveStatus = "idle" | "listening" | "thinking" | "acting" | "speaking" | "waiting";
export type StepState = "running" | "done" | "failed" | "denied" | "declined";
export type ListeningMode = "off" | "standby" | "awake";
export type ListeningSource = "computer" | "viewer" | "";

export interface LiveModel {
  provider: string;
  name: string;
}

/** Who the assistant is, per user (GET and PUT /api/v1/live/profile). */
export interface LiveProfile {
  assistant: string;
  user: string;
  persona: string;
  voice: string;
  wake: boolean;
  greeting: boolean;
  onboarded: boolean;
}

export type LogItem =
  | { kind: "step"; n: number; command: string; label?: string; state: StepState; detail?: string }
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
  /** The protocol version the brain speaks: 1 has no hands-free, profile or navigation. */
  version: number;
  status: LiveStatus;
  speech: { stt: boolean; tts: boolean; wake: boolean };
  computer: { connected: boolean; name: string };
  model: LiveModel | null;
  speak: boolean;
  confirmations: boolean;
  /** Where hands-free listening stands, and which client is listening. */
  listening: { mode: ListeningMode; source: ListeningSource };
  /** null until the brain (or the profile endpoint) has answered; stays null on a brain without profiles. */
  profile: LiveProfile | null;
  requests: LiveRequest[];
  confirmation: Confirmation | null;
  /** Push-to-talk: this browser is recording a request. */
  recording: boolean;
  /** Hands-free: this browser is the one streaming its microphone. */
  handsFree: boolean;
  micError: string | null;
}

/** The one word that sums the assistant up, for the core and the status bar. */
export type AssistantMood = "off" | "ready" | "standby" | "listening" | "thinking" | "acting" | "speaking" | "waiting";

export function moodOf(state: LiveState): AssistantMood {
  if (state.connection !== "open") return "off";
  if (state.confirmation || state.status === "waiting") return "waiting";
  // While it works on a request the brain's status says more than "awake" does.
  if (state.status === "thinking" || state.status === "acting" || state.status === "speaking") return state.status;
  if (state.recording || state.status === "listening" || state.listening.mode === "awake") return "listening";
  return state.listening.mode === "standby" ? "standby" : "ready";
}

interface SettingsBody {
  model?: LiveModel;
  speak?: boolean;
  confirmations?: boolean;
}

/** What the brain sends, as far as the web app uses it. */
export type ServerMessage =
  | {
      type: "ready";
      version?: number;
      speech?: { stt?: boolean; tts?: boolean; wake?: boolean };
      computer?: { connected?: boolean; name?: string };
      model?: LiveModel;
      settings?: SettingsBody;
      profile?: Partial<LiveProfile>;
      listening?: { mode?: ListeningMode; source?: ListeningSource };
    }
  | { type: "computer"; connected?: boolean; name?: string }
  | { type: "status"; state: LiveStatus }
  | { type: "listening"; mode?: ListeningMode; source?: ListeningSource; follow_up?: boolean }
  | ({ type: "settings" } & SettingsBody)
  | ({ type: "profile" } & Partial<LiveProfile>)
  | { type: "navigate"; path?: string }
  | { type: "transcript"; text: string; source?: "voice" | "text" }
  | { type: "step"; n: number; command: string; label?: string; state: StepState; detail?: string }
  | { type: "confirm"; id: string; command: string; reason?: string }
  | { type: "say"; text: string; rate?: number; audio?: boolean }
  | { type: "say.end" }
  | { type: "done"; ok: boolean; summary?: string }
  | { type: "error"; message: string };

export type Action =
  | { type: "message"; message: ServerMessage }
  | { type: "connection"; connection: Connection }
  | { type: "recording"; recording: boolean; micError?: string | null }
  | { type: "handsFree"; handsFree: boolean; micError?: string | null }
  | { type: "speak"; speak: boolean }
  | { type: "confirmations"; confirmations: boolean }
  | { type: "model"; model: LiveModel }
  | { type: "profile"; profile: Partial<LiveProfile> | null }
  | { type: "confirmation.close" };

const MAX_REQUESTS = 50;
export const SIGNED_OUT_CODES = [1008, 4401, 4403];
const MODES: ListeningMode[] = ["off", "standby", "awake"];

export const DEFAULT_PROFILE: LiveProfile = {
  assistant: "Upgrade",
  user: "",
  persona: "",
  voice: "",
  wake: true,
  greeting: true,
  onboarded: false,
};

export const initialState: LiveState = {
  connection: "off",
  version: 1,
  status: "idle",
  speech: { stt: false, tts: false, wake: false },
  computer: { connected: false, name: "" },
  model: null,
  speak: true,
  confirmations: true,
  listening: { mode: "off", source: "" },
  profile: null,
  requests: [],
  confirmation: null,
  recording: false,
  handsFree: false,
  micError: null,
};

let nextRequestId = 1;

/** Only fields of the right type are taken: the rest of the profile stays as it was. */
export function mergeProfile(current: LiveProfile | null, patch: Partial<LiveProfile> | null | undefined): LiveProfile | null {
  if (!patch || typeof patch !== "object") return current;
  const next: LiveProfile = { ...(current ?? DEFAULT_PROFILE) };
  for (const key of ["assistant", "user", "persona", "voice"] as const) {
    if (typeof patch[key] === "string") next[key] = patch[key] as string;
  }
  for (const key of ["wake", "greeting", "onboarded"] as const) {
    if (typeof patch[key] === "boolean") next[key] = patch[key] as boolean;
  }
  return next;
}

function listeningOf(value: { mode?: ListeningMode; source?: ListeningSource } | undefined): LiveState["listening"] {
  const mode = value?.mode && MODES.includes(value.mode) ? value.mode : "off";
  const source = value?.source === "computer" || value?.source === "viewer" ? value.source : "";
  return { mode, source: mode === "off" ? "" : source };
}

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
        version: typeof message.version === "number" ? message.version : 1,
        speech: { stt: !!message.speech?.stt, tts: !!message.speech?.tts, wake: !!message.speech?.wake },
        computer: { connected: !!message.computer?.connected, name: message.computer?.name || "" },
        model: message.model?.name ? message.model : state.model,
        speak: message.settings?.speak ?? state.speak,
        confirmations: message.settings?.confirmations ?? state.confirmations,
        listening: listeningOf(message.listening),
        profile: message.profile ? mergeProfile(state.profile, message.profile) : state.profile,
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
    case "listening":
      return { ...state, listening: listeningOf(message) };
    case "settings":
      return {
        ...state,
        model: message.model?.name ? message.model : state.model,
        speak: typeof message.speak === "boolean" ? message.speak : state.speak,
        confirmations: typeof message.confirmations === "boolean" ? message.confirmations : state.confirmations,
      };
    case "profile":
      return { ...state, profile: mergeProfile(state.profile, message) };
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
        label: message.label || undefined,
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

export function reducer(state: LiveState, action: Action): LiveState {
  switch (action.type) {
    case "message":
      return onMessage(state, action.message);
    case "connection":
      return action.connection === "open"
        ? { ...state, connection: "open" }
        : {
            ...state,
            connection: action.connection,
            status: "idle",
            confirmation: null,
            listening: { mode: "off", source: "" },
          };
    case "recording":
      return { ...state, recording: action.recording, micError: action.micError ?? null };
    case "handsFree":
      return { ...state, handsFree: action.handsFree, micError: action.micError ?? null };
    case "speak":
      return { ...state, speak: action.speak };
    case "confirmations":
      return { ...state, confirmations: action.confirmations };
    case "model":
      return { ...state, model: action.model };
    case "profile":
      return { ...state, profile: action.profile ? mergeProfile(state.profile, action.profile) : null };
    case "confirmation.close":
      return { ...state, confirmation: null };
  }
}

/** The web app's own address, unless a base URL for the API is configured. */
export function apiOrigin(): string {
  return API_BASE_URL.startsWith("http") ? API_BASE_URL : window.location.origin;
}

/** The Live endpoint, reached the same way as the rest of the API. */
export function liveSocketUrl(): string {
  const url = new URL("/api/v1/live/session", apiOrigin());
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  return url.toString();
}

/** What the brain may send in "navigate": a path inside the web app, nothing else. */
export function safePath(path: unknown): string | null {
  if (typeof path !== "string" || !path.startsWith("/") || path.startsWith("//") || path.includes("\\")) return null;
  return path;
}

/** The request the assistant is on, or the last one it finished. */
export function latestRequest(state: LiveState): LiveRequest | null {
  return state.requests[state.requests.length - 1] ?? null;
}
