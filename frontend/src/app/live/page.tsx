"use client";

// Live: the assistant's home. The core in the middle, the conversation on
// one side, the computer, the brain and the switches on the other.

import React, { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { Cpu, Monitor, MonitorOff, Send, SlidersHorizontal, Smartphone, Square } from "lucide-react";
import AssistantCore from "@/components/assistant/AssistantCore";
import { LevelBars, SUGGESTIONS } from "@/components/assistant/AssistantDock";
import { PROVIDER_NAMES, brainId, useBrains } from "@/components/assistant/brains";
import { useLive } from "@/components/assistant/LiveProvider";
import { MOOD_TEXT, listenerText, moodHint } from "@/components/assistant/mood";
import PairPhoneDialog, { DeviceList, useDevices } from "@/components/assistant/PairPhone";
import { useShell } from "@/components/shell/ShellContext";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Select, SelectContent, SelectItem, SelectTrigger } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { cn } from "@/lib/utils";
import { ConfirmPrompt, MicButton, RequestCard, StatusPill } from "./components";
import { latestRequest } from "./session";

function Notice({ children }: { children: React.ReactNode }) {
  return <div className="rounded-xl border border-hairline/10 bg-foreground/[0.03] px-3 py-2 text-[13px] leading-relaxed text-muted-foreground">{children}</div>;
}

function Row({
  id,
  title,
  note,
  checked,
  disabled,
  onChange,
}: {
  id: string;
  title: string;
  note?: string;
  checked: boolean;
  disabled?: boolean;
  onChange: (value: boolean) => void;
}) {
  return (
    <div className="flex items-center gap-3 py-2">
      <label htmlFor={id} className={cn("min-w-0 flex-1 cursor-pointer", disabled && "cursor-not-allowed opacity-60")}>
        <div className="text-sm text-foreground">{title}</div>
        {note && <div className="text-xs leading-snug text-muted-foreground">{note}</div>}
      </label>
      <Switch id={id} data-testid={`live-switch-${id}`} checked={checked} disabled={disabled} onCheckedChange={onChange} />
    </div>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="border-b border-hairline/10 px-4 py-3 last:border-b-0">
      <h2 className="label-tech mb-1.5" style={{ fontSize: "10.5px" }}>
        {title}
      </h2>
      {children}
    </section>
  );
}

/** The computer, the brain and the switches. */
function SystemPanel({ onPair, devicesKnown }: { onPair: () => void; devicesKnown: boolean }) {
  const live = useLive();
  const { state, name } = live;
  const { replaySetup } = useShell();
  const brains = useBrains(state.model);
  const connected = state.connection === "open";
  const selected = state.model ? brainId(state.model) : "";
  const computerListening = state.listening.source === "computer" && state.listening.mode !== "off";
  const v2 = state.version >= 2;

  return (
    <div className="flex h-full flex-col overflow-y-auto" data-testid="live-system">
      <Section title="Computer">
        <div className="flex items-start gap-3 py-1" data-testid="live-computer">
          <span
            className={cn(
              "flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border",
              state.computer.connected ? "border-emerald-400/40 bg-emerald-400/10 text-emerald-400" : "border-hairline/15 text-muted-foreground",
            )}
          >
            {state.computer.connected ? <Monitor className="h-4 w-4" /> : <MonitorOff className="h-4 w-4" />}
          </span>
          <div className="min-w-0">
            <div className="truncate text-sm text-foreground">
              {state.computer.connected ? state.computer.name || "Computer connected" : "No computer connected"}
            </div>
            <div className="text-xs leading-snug text-muted-foreground">
              {state.computer.connected
                ? `${name} can open and control apps on it.`
                : "Questions still work. Opening and controlling apps needs the Upgrade desktop app running on Windows."}
            </div>
          </div>
        </div>
      </Section>

      <Section title="Brain">
        {brains.length > 0 ? (
          <Select
            value={selected}
            disabled={!connected}
            onValueChange={(id) => {
              const brain = brains.find((entry) => entry.id === id);
              if (brain) live.setModel(brain.model);
            }}
          >
            <SelectTrigger aria-label="Brain" className="h-10 [&>span]:!flex" data-testid="live-model-picker">
              <span className="flex min-w-0 items-center gap-2">
                <Cpu className="h-4 w-4 shrink-0 text-glow" />
                <span className="truncate" data-testid="live-model">
                  {brains.find((brain) => brain.id === selected)?.name ?? "Choose a model"}
                </span>
              </span>
            </SelectTrigger>
            <SelectContent>
              {brains.map((brain) => (
                <SelectItem key={brain.id} value={brain.id}>
                  {brain.name}
                  <span className="ml-2 text-xs text-muted-foreground">{brain.local ? "on this computer" : PROVIDER_NAMES[brain.model.provider] || brain.model.provider}</span>
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        ) : (
          <div className="text-xs text-muted-foreground">No model yet.</div>
        )}
        <div className="mt-1.5 text-xs text-muted-foreground">
          Bigger models handle longer tasks. <Link href="/manage-models">Add a model</Link>
        </div>
      </Section>

      <Section title="Voice">
        <div className="pb-1 text-xs text-muted-foreground">
          {state.speech.stt
            ? state.speech.tts
              ? "Offline voice ready"
              : "Offline listening ready, no voice replies"
            : "Voice is not installed: type instead"}
        </div>
        {state.speech.stt && v2 && (
          <Row
            id="hands-free"
            title="Hands-free"
            note={
              computerListening
                ? listenerText(state)
                : state.speech.wake
                  ? `Say “Hey ${name}” any time`
                  : "Keeps the microphone open; press the orb to talk"
            }
            checked={state.handsFree || computerListening}
            disabled={!connected || computerListening}
            onChange={(on) => void live.setHandsFree(on)}
          />
        )}
        {state.speech.stt && v2 && state.speech.wake && state.profile && (
          <Row
            id="wake"
            title="Wake word"
            note={`Listen for “Hey ${name}”`}
            checked={state.profile.wake}
            disabled={!connected}
            onChange={(wake) => void live.saveProfile({ wake })}
          />
        )}
        {state.speech.tts && (
          <Row id="speak" title="Voice replies" note="Answers are spoken as well as shown" checked={state.speak} disabled={!connected} onChange={live.setSpeak} />
        )}
        <Row id="sounds" title="Interface sounds" note="Soft chimes when it wakes and finishes" checked={live.sounds} onChange={live.setSounds} />
      </Section>

      <Section title="Safety">
        <Row
          id="confirmations"
          title="Ask before risky actions"
          note="Sending, deleting, paying and passwords need your yes"
          checked={state.confirmations}
          disabled={!connected}
          onChange={live.setConfirmations}
        />
      </Section>

      {devicesKnown && (
        <Section title="Phone">
          <button
            type="button"
            onClick={onPair}
            data-testid="live-pair"
            className="flex w-full items-center gap-3 rounded-xl border border-hairline/15 px-3 py-2.5 text-left text-sm text-foreground transition hover:border-glow/50 hover:bg-glow/5"
          >
            <Smartphone className="h-4 w-4 shrink-0 text-glow" />
            <span className="min-w-0 flex-1">
              Pair a phone
              <span className="block text-xs text-muted-foreground">Talk to {name} from your pocket</span>
            </span>
          </button>
        </Section>
      )}

      {state.profile && (
        <Section title="Assistant">
          <div className="flex items-center justify-between gap-3 py-1 text-sm">
            <span className="min-w-0 truncate text-foreground">{name}</span>
            <button type="button" onClick={replaySetup} className="shrink-0 text-xs text-glow hover:underline">
              Change name, voice…
            </button>
          </div>
        </Section>
      )}
    </div>
  );
}

export default function LivePage() {
  const live = useLive();
  const { state, mood, name, levels, sendText, stop, answer, startTalking, stopTalking, talk } = live;
  const { intent, setIntent } = useShell();
  const [text, setText] = useState("");
  const [settings, setSettings] = useState(false);
  const [pair, setPair] = useState(false);
  const { devices, refresh } = useDevices();
  const endRef = useRef<HTMLDivElement>(null);

  const connected = state.connection === "open";
  const busy = connected && state.status !== "idle";
  // While it only listens there is nothing to stop, and typing must stay possible.
  const stoppable = busy && state.status !== "listening";
  // On a phone the core steps back once there is a conversation to read.
  const small = state.requests.length > 0 || state.confirmation !== null;
  const latest = latestRequest(state);
  const said = latest ? [...latest.items].reverse().find((item) => item.kind === "say") : undefined;
  const hint = moodHint(mood, state, name);

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: "end" });
  }, [state.requests, state.confirmation]);

  useEffect(() => {
    if (intent !== "pair") return;
    setIntent(null);
    setPair(true);
  }, [intent, setIntent]);

  const submit = (request = text) => {
    if (sendText(request)) setText("");
  };

  return (
    <div className="relative flex h-screen flex-col overflow-hidden" data-testid="live-page">
      <div className="grid min-h-0 flex-1 grid-cols-1 grid-rows-[auto_minmax(0,1fr)] gap-3 p-3 lg:grid-cols-[minmax(0,340px)_minmax(0,1fr)_minmax(0,320px)] lg:grid-rows-1 lg:gap-4 lg:p-4">
        {/* The stage */}
        <section aria-label="Assistant" className="relative flex min-h-0 flex-col items-center justify-center lg:order-2">
          <div className="absolute left-0 top-0 flex w-full items-center justify-between">
            <StatusPill mood={mood} />
            <button
              type="button"
              onClick={() => setSettings(true)}
              aria-label="Computer, brain and voice settings"
              className="flex h-8 w-8 items-center justify-center rounded-full border border-hairline/15 text-muted-foreground transition hover:text-foreground lg:hidden"
            >
              <SlidersHorizontal className="h-4 w-4" />
            </button>
          </div>

          <button
            type="button"
            onClick={talk}
            disabled={!connected}
            data-testid="live-core"
            data-mood={mood}
            data-talk-key="true"
            aria-label={state.recording ? "Listening. Press when you are done" : busy ? `${name} is working. Press to stop` : `Talk to ${name}`}
            className={cn(
              "relative mt-8 aspect-square shrink-0 rounded-full outline-none transition-[height,transform] duration-300 focus-visible:ring-2 focus-visible:ring-glow/70 enabled:hover:scale-[1.02] enabled:active:scale-[0.98] lg:mt-0 lg:h-[min(46dvh,440px)]",
              small ? "h-[clamp(104px,15dvh,140px)]" : "h-[clamp(150px,26dvh,220px)]",
            )}
          >
            <AssistantCore mood={mood} levels={levels} lens={0.5} />
          </button>

          <div className="mt-2 flex max-w-xl flex-col items-center px-2 text-center lg:mt-4">
            <div className={cn("font-light tracking-[0.18em] text-foreground lg:text-3xl", small ? "text-lg" : "text-2xl")} data-testid="live-name">
              {name.toUpperCase()}
            </div>
            <div className="mt-1 flex items-center gap-2 font-mono text-[11px] uppercase tracking-[0.2em] text-glow">
              {MOOD_TEXT[mood]}
              {(state.recording || (mood === "listening" && state.handsFree)) && <LevelBars className="h-3.5" />}
            </div>
            {hint && <div className={cn("mt-1 text-sm text-muted-foreground", small && "hidden lg:block")}>{hint}</div>}
            {/* What was last heard and said, as subtitles under the core */}
            <div className="mt-3 hidden min-h-[3.5rem] space-y-1 lg:block" aria-hidden>
              {latest?.text && <div className="line-clamp-1 text-sm text-muted-foreground">“{latest.text}”</div>}
              {said && said.kind === "say" && <div className="line-clamp-2 text-lg leading-snug text-foreground">{said.text}</div>}
            </div>
          </div>
        </section>

        {/* The conversation */}
        <section aria-label="Conversation" className="glass flex min-h-0 flex-col overflow-hidden rounded-2xl lg:order-1">
          <h2 className="label-tech border-b border-hairline/10 px-4 py-2.5" style={{ fontSize: "10.5px" }}>
            Session
          </h2>
          <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-3 py-3" aria-live="polite">
            {state.connection === "signed-out" && (
              <Notice>
                You are signed out. <Link href="/login">Log in</Link> to use Live.
              </Notice>
            )}
            {state.connection === "closed" && <Notice>Lost the connection to Upgrade. Trying again…</Notice>}
            {connected && !state.computer.connected && state.requests.length === 0 && (
              <Notice>
                No computer is connected. Typed and spoken questions still work here, but opening and controlling apps needs the
                Upgrade desktop app running on Windows.
              </Notice>
            )}
            {state.requests.length === 0 && connected && (
              <div className="space-y-2">
                <div className="label-tech px-1">Try saying</div>
                {SUGGESTIONS.map((example) => (
                  <button
                    key={example}
                    type="button"
                    onClick={() => submit(example)}
                    className="block w-full rounded-xl border border-hairline/10 px-3 py-2 text-left text-[13px] text-foreground/90 transition hover:border-glow/40 hover:bg-glow/5"
                  >
                    {example}
                  </button>
                ))}
              </div>
            )}
            {state.requests.map((request, index) => (
              <RequestCard key={request.id} request={request} compact running={busy && !request.done && index === state.requests.length - 1} />
            ))}
            <div ref={endRef} />
          </div>
        </section>

        {/* The system */}
        <aside aria-label="Computer, brain and voice" className="glass hidden min-h-0 overflow-hidden rounded-2xl lg:order-3 lg:block">
          <SystemPanel onPair={() => setPair(true)} devicesKnown={Array.isArray(devices)} />
        </aside>
      </div>

      {/* The request bar */}
      <div className="shrink-0 px-3 pb-3 lg:px-4 lg:pb-5">
        <div className="mx-auto w-full max-w-3xl">
          {state.confirmation && (
            <ConfirmPrompt
              confirmation={state.confirmation}
              onAnswer={(ok) => state.confirmation && answer(state.confirmation.id, ok)}
              className="mb-2"
            />
          )}
          {state.micError && <div className="mb-2 px-2 text-xs text-red-500 dark:text-red-400">{state.micError}</div>}
          <div className="glass lum-edge flex items-center gap-2 rounded-2xl p-2 focus-within:border-glow/40">
            {state.speech.stt && (
              <MicButton recording={state.recording} disabled={!connected} onStart={() => void startTalking()} onStop={() => void stopTalking()} />
            )}
            <input
              value={text}
              disabled={!connected}
              onChange={(event) => setText(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && !event.nativeEvent.isComposing) {
                  event.preventDefault();
                  submit();
                }
              }}
              placeholder={state.recording ? "Listening… let go when you are done" : connected ? `Tell ${name} what to do…` : "Connecting…"}
              aria-label="Request"
              className="h-10 min-w-0 flex-1 border-0 bg-transparent px-2 text-[15px] text-foreground outline-none ring-0 placeholder:text-muted-foreground focus:border-0 focus:outline-none focus:ring-0 focus-visible:outline-none focus-visible:ring-0 focus-visible:ring-offset-0 disabled:cursor-not-allowed disabled:opacity-50"
            />
            {stoppable ? (
              <button
                type="button"
                onClick={stop}
                aria-label="Stop"
                title="Stop"
                className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-red-500 text-white transition hover:bg-red-400"
              >
                <Square className="h-4 w-4 fill-current" />
              </button>
            ) : (
              <button
                type="button"
                onClick={() => submit()}
                disabled={!connected || !text.trim()}
                aria-label="Send"
                className="btn-lum flex h-10 w-10 shrink-0 items-center justify-center rounded-xl transition disabled:cursor-not-allowed disabled:opacity-30 disabled:shadow-none"
              >
                <Send className="h-4 w-4" />
              </button>
            )}
          </div>
        </div>
      </div>

      {/* On narrow screens the system panel opens over the page */}
      <Dialog open={settings} onOpenChange={setSettings}>
        <DialogContent className="max-h-[85dvh] max-w-md overflow-hidden p-0 lg:hidden">
          <DialogHeader className="px-4 pt-4">
            <DialogTitle>Live settings</DialogTitle>
          </DialogHeader>
          <div className="max-h-[70dvh] overflow-y-auto">
            <SystemPanel
              onPair={() => {
                setSettings(false);
                setPair(true);
              }}
              devicesKnown={Array.isArray(devices)}
            />
          </div>
        </DialogContent>
      </Dialog>

      {Array.isArray(devices) && (
        <PairPhoneDialog open={pair} onOpenChange={setPair} devices={devices} onDevicesChange={() => void refresh()} />
      )}
      {/* the list is also reachable without the dialog for screen readers */}
      {Array.isArray(devices) && devices.length > 0 && (
        <div className="sr-only">
          <DeviceList devices={devices} onChange={() => void refresh()} />
        </div>
      )}
    </div>
  );
}
