// Words for what the assistant is doing, shared by the status bar, the orb
// and the Live page.

import type { AssistantMood, LiveState } from "@/app/live/session";

export const MOOD_TEXT: Record<AssistantMood, string> = {
  off: "Offline",
  ready: "Ready",
  standby: "Standby",
  listening: "Listening",
  thinking: "Thinking",
  acting: "Working",
  speaking: "Speaking",
  waiting: "Needs you",
};

/** Who is listening hands-free, in words. */
export function listenerText(state: LiveState): string {
  if (state.listening.mode === "off") return "";
  if (state.listening.source === "computer") return state.computer.name ? `${state.computer.name} is listening` : "Your computer is listening";
  if (state.handsFree) return "This browser is listening";
  return "Another device is listening";
}

/** A phone or tablet has no Space key to hold. */
const touchOnly = () => typeof window !== "undefined" && !!window.matchMedia && window.matchMedia("(hover: none) and (pointer: coarse)").matches;

/** One short line under the state: what to do next, or what is going on. */
export function moodHint(mood: AssistantMood, state: LiveState, name: string): string {
  switch (mood) {
    case "off":
      return state.connection === "signed-out" ? "Signed out" : state.connection === "connecting" ? "Connecting…" : "Reconnecting…";
    case "ready":
      return !state.speech.stt ? "Type what you want done" : touchOnly() ? "Press the orb to talk" : "Press the orb or hold Space to talk";
    case "standby":
      return state.speech.wake && state.profile?.wake !== false ? `Say “Hey ${name}”` : "Press the orb to talk";
    case "listening":
      return state.recording ? "Go ahead, I'm listening" : listenerText(state) || "Go ahead";
    case "thinking":
      return "Working out what to do";
    case "acting":
      return state.computer.connected ? "Working on your computer" : "Working on it";
    case "speaking":
      return "";
    case "waiting":
      return "Allow this action?";
  }
}
