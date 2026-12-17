"use client";

// The assistant on every page: the orb in the corner (in the tab bar on a
// phone) and the compact panel that opens from it.

import React, { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { Ear, EarOff, Maximize2, Send, Square, Volume2, VolumeX, X } from "lucide-react";
import { ConfirmPrompt, RequestCard } from "@/app/live/components";
import { cn } from "@/lib/utils";
import AssistantCore from "./AssistantCore";
import { useLive } from "./LiveProvider";
import { MOOD_TEXT, listenerText, moodHint } from "./mood";

export const SUGGESTIONS = [
  "What can you do?",
  "Build me a workflow that connects WhatsApp and YouTube",
  "Open Notepad and write a shopping list",
];

/** Five bars that follow the microphone, to show the assistant hears you. */
export function LevelBars({ className }: { className?: string }) {
  const { levels } = useLive();
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const bars = Array.from(ref.current?.children ?? []) as HTMLElement[];
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let raf = 0;
    let smooth = 0;
    const weights = [0.5, 0.8, 1, 0.8, 0.5];
    const tick = (now: number) => {
      const target = Math.min(1, levels().mic * 7);
      smooth += (target - smooth) * (target > smooth ? 0.5 : 0.12);
      bars.forEach((bar, index) => {
        const wobble = still ? 1 : 0.75 + 0.25 * Math.sin(now / 90 + index * 1.7);
        bar.style.transform = `scaleY(${0.18 + 0.82 * smooth * weights[index] * wobble})`;
      });
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [levels]);
  return (
    <div ref={ref} aria-hidden className={cn("flex h-5 items-center gap-[3px]", className)}>
      {[0, 1, 2, 3, 4].map((index) => (
        <span key={index} className="h-full w-[3px] origin-center rounded-full bg-glow" style={{ transform: "scaleY(0.18)" }} />
      ))}
    </div>
  );
}

/**
 * The orb. A press talks: with hands-free on it is the wake word, otherwise
 * it records until you pause. Holding it records for as long as it is held.
 */
export function OrbButton({ size = 64, className }: { size?: number; className?: string }) {
  const { mood, name, state, levels, talk, startTalking, stopTalking, setPanelOpen, panelOpen } = useLive();
  const hold = useRef<{ timer: ReturnType<typeof setTimeout> | null; held: boolean }>({ timer: null, held: false });
  const busy = mood === "thinking" || mood === "acting";
  const offline = mood === "off";
  const handsFree = state.listening.mode !== "off";

  const press = () => {
    if (!panelOpen) setPanelOpen(true);
    if (offline) return;
    talk();
  };

  const label = offline
    ? `${name} is offline`
    : busy
      ? `${name} is working. Press to stop`
      : state.recording
        ? "Listening. Press when you are done"
        : state.speech.stt
          ? `Talk to ${name}`
          : `Open ${name}`;

  return (
    <button
      type="button"
      data-testid="assistant-orb"
      data-mood={mood}
      data-talk-key="true"
      aria-label={label}
      title={`${name} · ${MOOD_TEXT[mood]}`}
      onPointerDown={(event) => {
        if (event.button !== 0 || offline || handsFree || busy || !state.speech.stt) return;
        hold.current.held = false;
        hold.current.timer = setTimeout(() => {
          hold.current.held = true;
          void startTalking();
        }, 350);
      }}
      onPointerUp={() => {
        if (hold.current.timer) clearTimeout(hold.current.timer);
        hold.current.timer = null;
        if (hold.current.held) void stopTalking();
      }}
      onPointerLeave={() => {
        if (hold.current.timer) clearTimeout(hold.current.timer);
        hold.current.timer = null;
        if (hold.current.held) {
          hold.current.held = false;
          void stopTalking();
        }
      }}
      onClick={() => {
        if (hold.current.held) {
          hold.current.held = false; // the hold already sent the request
          return;
        }
        press();
      }}
      onContextMenu={(event) => event.preventDefault()}
      style={{ width: size, height: size }}
      className={cn(
        "group relative shrink-0 touch-none select-none rounded-full outline-none transition-transform duration-200 hover:scale-105 focus-visible:ring-2 focus-visible:ring-glow focus-visible:ring-offset-2 focus-visible:ring-offset-background active:scale-95",
        className,
      )}
    >
      <span
        aria-hidden
        className={cn(
          "absolute -inset-2 rounded-full blur-xl transition-opacity duration-500",
          mood === "waiting" ? "bg-amber-400/30" : mood === "thinking" || mood === "acting" ? "bg-glow-violet/30" : "bg-glow/25",
          offline ? "opacity-0" : mood === "ready" ? "opacity-40" : "opacity-100",
        )}
      />
      <span className="absolute inset-0 overflow-hidden rounded-full bg-[#04060c] ring-1 ring-hairline/20">
        <span className="absolute -inset-[18%]">
          <AssistantCore mood={mood} levels={levels} lens={0} fps={30} />
        </span>
      </span>
      {busy && (
        <span aria-hidden className="absolute inset-0 flex items-center justify-center rounded-full bg-black/45 opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100">
          <Square className="h-4 w-4 fill-white text-white" />
        </span>
      )}
    </button>
  );
}

const iconButton =
  "flex h-8 w-8 items-center justify-center rounded-full text-muted-foreground transition hover:bg-foreground/5 hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40";

/** What was heard, the steps as they run, confirmations, a text box, stop. */
export function AssistantPanel({ className }: { className?: string }) {
  const live = useLive();
  const { state, mood, name, sendText, stop, answer, setSpeak, setHandsFree, setPanelOpen, keepPanel, cancelTalking } = live;
  const [text, setText] = useState("");
  const endRef = useRef<HTMLDivElement>(null);
  const connected = state.connection === "open";
  const busy = connected && state.status !== "idle";
  const computerListening = state.listening.source === "computer" && state.listening.mode !== "off";
  const hint = moodHint(mood, state, name);
  const recent = state.requests.slice(-6);

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: "end" });
  }, [state.requests, state.confirmation, state.recording]);

  const submit = (request = text) => {
    if (sendText(request)) setText("");
  };

  return (
    <section
      role="dialog"
      aria-label={`${name}, your assistant`}
      data-testid="assistant-panel"
      onPointerDown={keepPanel}
      onKeyDown={(event) => {
        keepPanel();
        if (event.key === "Escape") {
          event.stopPropagation();
          setPanelOpen(false);
        }
      }}
      className={cn("glass-solid lum-edge flex flex-col overflow-hidden rounded-2xl", className)}
    >
      <header className="flex items-center gap-2 border-b border-hairline/10 py-2 pl-4 pr-2">
        <span aria-hidden className={cn("mood-dot", `mood-${mood}`)} />
        <div className="min-w-0 flex-1">
          <div className="flex items-baseline gap-2">
            <span className="truncate text-sm font-semibold">{name}</span>
            <span className="font-mono text-[10.5px] uppercase tracking-[0.14em] text-muted-foreground" data-testid="panel-mood">
              {MOOD_TEXT[mood]}
            </span>
          </div>
          {hint && <div className="truncate text-xs text-muted-foreground">{hint}</div>}
        </div>
        {connected && state.speech.stt && state.version >= 2 && (
          <button
            type="button"
            onClick={() => void setHandsFree(!state.handsFree)}
            disabled={computerListening}
            aria-pressed={state.handsFree || computerListening}
            aria-label={computerListening ? listenerText(state) : state.handsFree ? "Turn hands-free off" : "Turn hands-free on"}
            title={computerListening ? listenerText(state) : state.handsFree ? "Hands-free is on" : `Hands-free: say “Hey ${name}”`}
            className={cn(iconButton, (state.handsFree || computerListening) && "text-glow")}
          >
            {state.handsFree || computerListening ? <Ear className="h-4 w-4" /> : <EarOff className="h-4 w-4" />}
          </button>
        )}
        {connected && state.speech.tts && (
          <button
            type="button"
            onClick={() => setSpeak(!state.speak)}
            aria-pressed={!state.speak}
            aria-label={state.speak ? "Mute voice replies" : "Unmute voice replies"}
            title={state.speak ? "Mute voice replies" : "Unmute voice replies"}
            className={iconButton}
          >
            {state.speak ? <Volume2 className="h-4 w-4" /> : <VolumeX className="h-4 w-4" />}
          </button>
        )}
        <Link href="/live" aria-label="Open Live" title="Open Live" onClick={() => setPanelOpen(false)} className={iconButton}>
          <Maximize2 className="h-4 w-4" />
        </Link>
        <button type="button" onClick={() => setPanelOpen(false)} aria-label="Close the assistant" className={iconButton}>
          <X className="h-4 w-4" />
        </button>
      </header>

      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-3 py-3" aria-live="polite">
        {state.connection === "signed-out" && (
          <div className="rounded-xl border border-hairline/10 px-3 py-2 text-sm text-muted-foreground">
            You are signed out. <Link href="/login">Log in</Link> to talk to {name}.
          </div>
        )}
        {state.connection === "closed" && (
          <div className="rounded-xl border border-hairline/10 px-3 py-2 text-sm text-muted-foreground">Lost the connection to Upgrade. Trying again…</div>
        )}
        {connected && recent.length === 0 && !state.recording && (
          <div className="space-y-2 py-1">
            <div className="label-tech px-1">Try</div>
            {SUGGESTIONS.map((suggestion) => (
              <button
                key={suggestion}
                type="button"
                onClick={() => submit(suggestion)}
                className="block w-full rounded-xl border border-hairline/10 px-3 py-2 text-left text-[13px] text-foreground/90 transition hover:border-glow/40 hover:bg-glow/5"
              >
                {suggestion}
              </button>
            ))}
          </div>
        )}
        {recent.map((request, index) => (
          <RequestCard key={request.id} request={request} compact running={busy && !request.done && index === recent.length - 1} />
        ))}
        {(state.recording || (mood === "listening" && state.handsFree)) && (
          <div className="flex items-center justify-end gap-3 pr-1 text-xs text-muted-foreground" data-testid="panel-listening">
            {state.recording ? "Listening… pause when you are done" : "Listening…"}
            <LevelBars />
          </div>
        )}
        {mood === "listening" && !state.recording && !state.handsFree && state.listening.mode === "awake" && (
          <div className="pr-1 text-right text-xs text-muted-foreground">{listenerText(state)}</div>
        )}
        <div ref={endRef} />
      </div>

      <footer className="space-y-2 border-t border-hairline/10 p-3">
        {state.confirmation && (
          <ConfirmPrompt
            confirmation={state.confirmation}
            onAnswer={(ok) => state.confirmation && answer(state.confirmation.id, ok)}
            className="sm:flex-col sm:items-stretch"
          />
        )}
        {state.micError && <div className="px-1 text-xs text-red-500 dark:text-red-400">{state.micError}</div>}
        <div className="flex items-center gap-2 rounded-xl border border-hairline/15 bg-background/60 pl-3 pr-1.5 focus-within:border-glow/50">
          <input
            value={text}
            disabled={!connected}
            onChange={(event) => {
              setText(event.target.value);
              if (state.recording) cancelTalking(); // typing replaces talking
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.nativeEvent.isComposing) {
                event.preventDefault();
                submit();
              }
            }}
            placeholder={connected ? `Tell ${name} what to do…` : "Connecting…"}
            aria-label="Request"
            className="h-10 min-w-0 flex-1 border-0 bg-transparent text-sm text-foreground outline-none ring-0 placeholder:text-muted-foreground focus:outline-none focus:ring-0 focus-visible:outline-none focus-visible:ring-0 focus-visible:ring-offset-0 disabled:cursor-not-allowed disabled:opacity-50"
          />
          {busy ? (
            <button
              type="button"
              onClick={stop}
              aria-label="Stop"
              title="Stop"
              className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-red-500 text-white transition hover:bg-red-400"
            >
              <Square className="h-3.5 w-3.5 fill-current" />
            </button>
          ) : (
            <button
              type="button"
              onClick={() => submit()}
              disabled={!connected || !text.trim()}
              aria-label="Send"
              className="btn-lum flex h-8 w-8 shrink-0 items-center justify-center rounded-lg transition disabled:cursor-not-allowed disabled:opacity-30 disabled:shadow-none"
            >
              <Send className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </footer>
    </section>
  );
}

/** The orb and its panel, fixed to the corner on wide screens. On a phone the orb lives in the tab bar. */
export default function AssistantDock({ hidden = false }: { hidden?: boolean }) {
  const { panelOpen, panelAuto, mood, setPanelOpen } = useLive();
  const hovering = useRef(false);

  // A panel that opened by itself leaves again once things are quiet.
  useEffect(() => {
    if (!panelOpen || !panelAuto || (mood !== "ready" && mood !== "standby" && mood !== "off")) return;
    const timer = setTimeout(() => {
      if (!hovering.current) setPanelOpen(false);
    }, 9000);
    return () => clearTimeout(timer);
  }, [panelOpen, panelAuto, mood, setPanelOpen]);

  if (hidden) return null;
  return (
    <div
      className="pointer-events-none fixed inset-x-0 bottom-0 z-40 flex flex-col items-end gap-3 p-3 pb-[calc(var(--tab-h)+12px)] md:inset-x-auto md:right-5 md:bottom-5 md:p-0"
      onPointerEnter={() => (hovering.current = true)}
      onPointerLeave={() => (hovering.current = false)}
    >
      {panelOpen && (
        <AssistantPanel className="pointer-events-auto max-h-[min(560px,calc(100dvh-var(--bar-h)-var(--tab-h)-110px))] w-full animate-rise-in md:w-[390px]" />
      )}
      <div className="pointer-events-auto hidden md:block">
        <OrbButton />
      </div>
    </div>
  );
}
