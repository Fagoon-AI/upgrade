"use client";

// First run: meet the assistant. Seven short steps, each one optional, with
// the core beside them reacting as you go. What is chosen is saved as it is
// chosen, so the wake word and the voice already work in the later steps.

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, ArrowRight, Check, Cpu, KeyRound, Loader2, Mic, Monitor, MonitorOff, Play, Square, Wifi, WifiOff } from "lucide-react";
import type { AssistantMood, LiveProfile } from "@/app/live/session";
import { type Voice, getVoices, voiceSample } from "@/components/assistant/api";
import AssistantCore from "@/components/assistant/AssistantCore";
import { LevelBars } from "@/components/assistant/AssistantDock";
import { PROVIDER_NAMES, brainId, useBrains } from "@/components/assistant/brains";
import { useLive } from "@/components/assistant/LiveProvider";
import { MOOD_TEXT } from "@/components/assistant/mood";
import { ModelIdField, ModelTest } from "@/components/manage-models/ModelFields";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { createModel } from "@/lib/api/models";
import { Feature, Provider } from "@/lib/schemas/model";
import { useMe } from "@/lib/store/user";
import { cn } from "@/lib/utils";

const STEPS = ["you", "name", "voice", "brain", "listen", "computer", "try"] as const;
type Step = (typeof STEPS)[number];

const NAMES = ["Nova", "Atlas", "Juno", "Sol", "Vega", "Echo"];

const PERSONAS = [
  { label: "Short and direct", text: "Keep answers short and direct. No small talk." },
  { label: "Warm and friendly", text: "Be warm and friendly, like a helpful colleague." },
  { label: "Calm and formal", text: "Speak calmly and formally, with precise wording." },
  { label: "Playful", text: "Be upbeat and a little playful, but still get things done." },
];

const KEY_PROVIDERS = [
  { id: Provider.ANTHROPIC, name: "Anthropic (Claude)" },
  { id: Provider.OPENAI, name: "OpenAI" },
  { id: Provider.GEMINI, name: "Google Gemini" },
  { id: Provider.GROQ, name: "Groq" },
];

const lumButton =
  "btn-lum inline-flex h-11 items-center justify-center gap-2 rounded-xl px-5 text-sm font-semibold transition disabled:cursor-not-allowed disabled:opacity-40 disabled:shadow-none";
const quietButton =
  "inline-flex h-11 items-center justify-center gap-2 rounded-xl border border-hairline/15 px-4 text-sm font-medium text-foreground transition hover:bg-foreground/5 disabled:cursor-not-allowed disabled:opacity-40";
const choice = "flex w-full items-center gap-3 rounded-xl border px-3.5 py-3 text-left transition";
const choiceIdle = "border-hairline/12 hover:border-glow/40 hover:bg-glow/5";
const choiceOn = "border-glow/60 bg-glow/10 shadow-glow-sm";

function Heading({ kicker, title, children }: { kicker: string; title: string; children?: React.ReactNode }) {
  return (
    <header className="space-y-2">
      <div className="label-tech text-glow">{kicker}</div>
      <h2 className="text-balance font-light leading-tight tracking-tight text-foreground" style={{ fontSize: "clamp(26px, 3.4vw, 38px)" }}>
        {title}
      </h2>
      {children && <div className="max-w-md text-[15px] leading-relaxed text-muted-foreground">{children}</div>}
    </header>
  );
}

/** Add a provider key without leaving the setup. */
function KeyForm({ onSaved }: { onSaved: (provider: string, modelId: string) => void }) {
  const queryClient = useQueryClient();
  const [provider, setProvider] = useState<string>(Provider.ANTHROPIC);
  const [modelId, setModelId] = useState("");
  const [label, setLabel] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [error, setError] = useState("");
  const save = useMutation({
    mutationFn: () =>
      createModel({
        name: label || modelId,
        provider: provider as Provider,
        model_id: modelId.trim(),
        api_key: apiKey,
        features: [Feature.CHAT],
        agent_ids: [],
        workflow_ids: [],
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["models"] });
      onSaved(provider, modelId.trim());
    },
    onError: () => setError("That could not be saved. Check the key and try again."),
  });

  return (
    <div className="space-y-3 rounded-xl border border-hairline/12 bg-foreground/[0.02] p-3.5" data-testid="onboarding-key-form">
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1.5">
          <label htmlFor="ob-provider" className="label-tech">
            Provider
          </label>
          <Select
            value={provider}
            onValueChange={(value) => {
              setProvider(value);
              setModelId("");
              setLabel("");
            }}
          >
            <SelectTrigger id="ob-provider" className="h-10">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {KEY_PROVIDERS.map((entry) => (
                <SelectItem key={entry.id} value={entry.id}>
                  {entry.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="space-y-1.5">
          <label htmlFor="ob-model" className="label-tech">
            Model
          </label>
          <ModelIdField
            id="ob-model"
            provider={provider}
            value={modelId}
            onChange={(value, name) => {
              setModelId(value);
              setLabel(name ?? "");
            }}
            placeholder="Model ID"
            className="h-10"
          />
        </div>
      </div>
      <div className="space-y-1.5">
        <label htmlFor="ob-key" className="label-tech">
          API key
        </label>
        <Input id="ob-key" type="password" autoComplete="off" value={apiKey} onChange={(event) => setApiKey(event.target.value)} placeholder="Paste your key" className="h-10" />
        <p className="m-0 text-xs text-muted-foreground" style={{ fontSize: 12 }}>
          Stored on your Upgrade and sent only to this provider.
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <ModelTest provider={provider} modelId={modelId} apiKey={apiKey} className="min-w-0 flex-1" />
        <button type="button" disabled={!modelId.trim() || !apiKey || save.isPending} onClick={() => save.mutate()} className={cn(quietButton, "h-9")}>
          {save.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Check className="h-4 w-4 text-glow" />}
          Save and use
        </button>
      </div>
      {error && <div className="text-sm text-red-500 dark:text-red-400">{error}</div>}
    </div>
  );
}

export default function Onboarding({
  replay,
  onDone,
}: {
  /** Opened again from the menu: the profile is already there. */
  replay: boolean;
  onDone: (patch: Partial<LiveProfile>) => void | Promise<void>;
}) {
  const live = useLive();
  const { state, saveProfile, levels } = live;
  const router = useRouter();
  const { data: me } = useMe();
  const profile = state.profile;

  const [index, setIndex] = useState(0);
  const step: Step = STEPS[index];
  const [user, setUser] = useState(profile?.user ?? "");
  const [assistant, setAssistant] = useState(profile?.assistant || "Upgrade");
  const [voice, setVoice] = useState(profile?.voice ?? "");
  const [persona, setPersona] = useState(profile?.persona ?? "");
  const [playing, setPlaying] = useState<string | null>(null);
  const [loadingVoice, setLoadingVoice] = useState<string | null>(null);
  const [addKey, setAddKey] = useState(false);
  const [heard, setHeard] = useState(false);
  const [keepListening, setKeepListening] = useState(true);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const touchedUser = useRef(false);

  // The name on the account is a fair first guess for what to call the user.
  useEffect(() => {
    if (touchedUser.current || user) return;
    const guess = String(me?.name || me?.nickname || "").trim().split(/\s+/)[0];
    if (guess) setUser(guess);
  }, [me, user]);

  const { data: voices = [] } = useQuery<Voice[]>({ queryKey: ["live-voices"], queryFn: getVoices, staleTime: 5 * 60 * 1000 });
  const brains = useBrains(state.model);
  const selectedBrain = state.model ? brainId(state.model) : "";
  const name = assistant.trim() || "Upgrade";
  const computerListening = state.listening.source === "computer" && state.listening.mode !== "off";

  useEffect(() => {
    if (!voice && voices.length) setVoice(voices[0].id);
  }, [voice, voices]);

  const stopSample = useCallback(() => {
    audioRef.current?.pause();
    audioRef.current = null;
    setPlaying(null);
  }, []);
  useEffect(() => stopSample, [stopSample]);

  const playSample = async (id: string) => {
    stopSample();
    setLoadingVoice(id);
    const blob = await voiceSample(id, `Hi${user.trim() ? ` ${user.trim()}` : ""}, I'm ${name}. Ready when you are.`);
    setLoadingVoice(null);
    if (!blob) return;
    const url = URL.createObjectURL(blob);
    const audio = new Audio(url);
    audioRef.current = audio;
    setPlaying(id);
    const finish = () => {
      URL.revokeObjectURL(url);
      if (audioRef.current === audio) {
        audioRef.current = null;
        setPlaying(null);
      }
    };
    audio.onended = finish;
    audio.onerror = finish;
    void audio.play().catch(finish);
  };

  // The live test: once the brain reports "awake", the wake word (or the orb) worked.
  useEffect(() => {
    if (step === "listen" && state.listening.mode === "awake") setHeard(true);
  }, [step, state.listening.mode]);

  /** Save what this step chose, then move on. */
  const commit = async (current: Step) => {
    if (current === "you") await saveProfile({ user: user.trim() });
    else if (current === "name") await saveProfile({ assistant: name });
    else if (current === "voice") {
      stopSample();
      await saveProfile({ ...(voice ? { voice } : {}), persona: persona.trim() });
    } else if (current === "listen" && !keepListening && state.handsFree) await live.setHandsFree(false);
  };

  const next = async () => {
    await commit(step);
    setIndex((value) => Math.min(STEPS.length - 1, value + 1));
  };
  const back = () => {
    stopSample();
    setIndex((value) => Math.max(0, value - 1));
  };

  const finish = async (request?: string) => {
    stopSample();
    await onDone({ user: user.trim(), assistant: name, persona: persona.trim(), ...(voice ? { voice } : {}) });
    if (request) {
      router.push("/live");
      live.sendText(request);
    }
  };

  // The core acts out each step.
  const mood: AssistantMood = useMemo(() => {
    if (playing) return "speaking";
    if (step === "you") return "ready";
    if (step === "name") return "standby";
    if (step === "brain") return "thinking";
    if (step === "listen") return heard && state.listening.mode !== "awake" ? "ready" : live.mood === "off" ? "ready" : live.mood;
    if (step === "computer") return state.computer.connected ? "acting" : "ready";
    return "ready";
  }, [heard, live.mood, playing, state.computer.connected, state.listening.mode, step]);

  // A sample plays through an <audio> element: give the core something to move to.
  const sampleLevels = useCallback(() => {
    if (!audioRef.current) return levels();
    const t = performance.now() / 1000;
    return { mic: 0, out: 0.1 + 0.08 * Math.abs(Math.sin(t * 7.3) * Math.sin(t * 2.1)) };
  }, [levels]);

  const tries = [
    "Build me a workflow that connects WhatsApp and YouTube",
    state.computer.connected ? "Open Notepad and write a shopping list" : "Create an agent that answers customer questions",
    "What can you do?",
  ];

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Set up your assistant"
      data-testid="onboarding"
      data-step={step}
      className="fixed inset-0 z-50 flex flex-col overflow-y-auto bg-background"
    >
      <div aria-hidden className="deep-field" />
      <div className="relative z-10 flex items-center justify-between px-5 py-4 md:px-8">
        <div className="flex items-center gap-3">
          <span className="label-tech">Setup</span>
          <ol className="m-0 flex list-none items-center gap-1.5 p-0" aria-label={`Step ${index + 1} of ${STEPS.length}`}>
            {STEPS.map((entry, position) => (
              <li
                key={entry}
                aria-hidden
                className={cn("h-1 rounded-full p-0 transition-all duration-300", position === index ? "w-6 bg-glow" : position < index ? "w-3 bg-glow/50" : "w-3 bg-hairline/20")}
              />
            ))}
          </ol>
        </div>
        <button type="button" onClick={() => void finish()} className="text-sm text-muted-foreground transition hover:text-foreground" data-testid="onboarding-skip">
          {replay ? "Close" : "Skip setup"}
        </button>
      </div>

      <div className="relative z-10 mx-auto grid w-full max-w-6xl flex-1 grid-cols-1 items-center gap-4 px-5 pb-6 md:grid-cols-[minmax(0,1fr)_minmax(0,1.05fr)] md:gap-10 md:px-8">
        {/* The assistant itself */}
        <div className="flex flex-col items-center">
          <div className="h-[clamp(150px,24dvh,200px)] w-[clamp(150px,24dvh,200px)] md:h-[min(50dvh,440px)] md:w-[min(50dvh,440px)]">
            <AssistantCore mood={mood} levels={sampleLevels} lens={0.5} />
          </div>
          <div className="mt-1 text-center md:mt-3">
            <div className="text-xl font-light tracking-[0.2em] text-foreground md:text-2xl" data-testid="onboarding-name">
              {name.toUpperCase()}
            </div>
            <div className="mt-1 font-mono text-[11px] uppercase tracking-[0.2em] text-glow">{MOOD_TEXT[mood]}</div>
          </div>
        </div>

        {/* The step */}
        <div key={step} className="mx-auto w-full max-w-xl animate-fade-up space-y-6">
          {step === "you" && (
            <>
              <Heading kicker="Hello" title="I'm your assistant. What should I call you?">
                I run on your Upgrade. I can answer, build agents and workflows for you, and work your computer by voice.
              </Heading>
              <Input
                autoFocus
                value={user}
                onChange={(event) => {
                  touchedUser.current = true;
                  setUser(event.target.value);
                }}
                onKeyDown={(event) => event.key === "Enter" && void next()}
                placeholder="Your name"
                aria-label="What should I call you?"
                maxLength={40}
                className="h-12 text-base"
                data-testid="onboarding-user"
              />
            </>
          )}

          {step === "name" && (
            <>
              <Heading kicker="Your assistant" title={user.trim() ? `Good to meet you, ${user.trim()}. What will you call me?` : "What will you call me?"}>
                My name is also how you wake me.
              </Heading>
              <Input
                autoFocus
                value={assistant}
                onChange={(event) => setAssistant(event.target.value)}
                onKeyDown={(event) => event.key === "Enter" && void next()}
                placeholder="Upgrade"
                aria-label="The assistant's name"
                maxLength={24}
                className="h-12 text-base"
                data-testid="onboarding-assistant"
              />
              <div className="flex flex-wrap gap-2">
                {NAMES.map((entry) => (
                  <button
                    key={entry}
                    type="button"
                    onClick={() => setAssistant(entry)}
                    className={cn("rounded-full border px-3 py-1.5 text-sm transition", assistant === entry ? choiceOn : choiceIdle)}
                  >
                    {entry}
                  </button>
                ))}
              </div>
              <div className="flex items-center gap-3 rounded-xl border border-hairline/12 bg-foreground/[0.02] px-4 py-3">
                <Mic className="h-4 w-4 shrink-0 text-glow" />
                <div className="text-sm text-muted-foreground">
                  Wake phrase
                  <div className="font-mono text-lg text-foreground" data-testid="onboarding-wake">
                    “Hey {name}”
                  </div>
                </div>
              </div>
            </>
          )}

          {step === "voice" && (
            <>
              <Heading kicker="Voice and manner" title="How should I sound?" />
              {voices.length > 0 ? (
                <div className="space-y-2" role="radiogroup" aria-label="Voice">
                  {voices.map((entry) => (
                    <div key={entry.id} className={cn(choice, "py-2", voice === entry.id ? choiceOn : choiceIdle)}>
                      <button type="button" role="radio" aria-checked={voice === entry.id} onClick={() => setVoice(entry.id)} className="min-w-0 flex-1 text-left">
                        <div className="text-sm font-medium text-foreground">{entry.name}</div>
                        <div className="text-xs capitalize text-muted-foreground">{[entry.accent, entry.gender].filter(Boolean).join(" · ") || "Voice"}</div>
                      </button>
                      <button
                        type="button"
                        onClick={() => (playing === entry.id ? stopSample() : void playSample(entry.id))}
                        aria-label={playing === entry.id ? `Stop ${entry.name}` : `Hear ${entry.name}`}
                        className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-hairline/15 text-foreground transition hover:border-glow/50"
                      >
                        {loadingVoice === entry.id ? (
                          <Loader2 className="h-4 w-4 animate-spin" />
                        ) : playing === entry.id ? (
                          <Square className="h-3.5 w-3.5 fill-current" />
                        ) : (
                          <Play className="h-4 w-4" />
                        )}
                      </button>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="rounded-xl border border-hairline/12 px-4 py-3 text-sm text-muted-foreground">
                  {state.speech.tts ? "This Upgrade has one voice." : "Voice replies are not installed on this Upgrade, so I will answer in text."}
                </div>
              )}
              <div className="space-y-2">
                <div className="label-tech">Manner</div>
                <div className="flex flex-wrap gap-2">
                  {PERSONAS.map((entry) => (
                    <button
                      key={entry.label}
                      type="button"
                      onClick={() => setPersona(persona === entry.text ? "" : entry.text)}
                      aria-pressed={persona === entry.text}
                      className={cn("rounded-full border px-3 py-1.5 text-sm transition", persona === entry.text ? choiceOn : choiceIdle)}
                    >
                      {entry.label}
                    </button>
                  ))}
                </div>
                <textarea
                  value={persona}
                  onChange={(event) => setPersona(event.target.value)}
                  rows={2}
                  maxLength={300}
                  placeholder="Or in your own words: how should I talk to you?"
                  aria-label="How the assistant should talk"
                  className="w-full resize-none rounded-xl border border-input bg-transparent px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground focus-visible:ring-1 focus-visible:ring-ring focus-visible:ring-offset-0"
                />
              </div>
            </>
          )}

          {step === "brain" && (
            <>
              <Heading kicker="Brain" title="What should I think with?">
                The built-in model works with no key and no internet. A larger model handles longer tasks; you can switch any time.
              </Heading>
              <div className="max-h-[38dvh] space-y-2 overflow-y-auto pr-1" role="radiogroup" aria-label="Brain">
                {brains.map((brain) => (
                  <button
                    key={brain.id}
                    type="button"
                    role="radio"
                    aria-checked={selectedBrain === brain.id}
                    onClick={() => live.setModel(brain.model)}
                    className={cn(choice, selectedBrain === brain.id ? choiceOn : choiceIdle)}
                    data-testid="onboarding-brain"
                  >
                    {brain.local ? <WifiOff className="h-4 w-4 shrink-0 text-glow" /> : <Wifi className="h-4 w-4 shrink-0 text-glow-violet" />}
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-sm font-medium text-foreground">{brain.name}</span>
                      <span className="block truncate text-xs text-muted-foreground">
                        {brain.local ? "Built in · ready, no key, works offline" : `${PROVIDER_NAMES[brain.model.provider] || brain.model.provider} · uses your key`}
                      </span>
                    </span>
                    {selectedBrain === brain.id && <Check className="h-4 w-4 shrink-0 text-glow" />}
                  </button>
                ))}
                {brains.length === 0 && (
                  <div className="rounded-xl border border-hairline/12 px-4 py-3 text-sm text-muted-foreground">
                    <Cpu className="mr-2 inline h-4 w-4 text-glow" />
                    No model is set up yet. Add a provider key below.
                  </div>
                )}
              </div>
              {addKey ? (
                <KeyForm
                  onSaved={(provider, modelId) => {
                    live.setModel({ provider, name: modelId });
                    setAddKey(false);
                  }}
                />
              ) : (
                <button type="button" onClick={() => setAddKey(true)} className={cn(choice, choiceIdle, "border-dashed")} data-testid="onboarding-add-key">
                  <KeyRound className="h-4 w-4 shrink-0 text-glow" />
                  <span className="text-sm text-foreground">Add a provider key (Claude, OpenAI, Gemini…)</span>
                </button>
              )}
            </>
          )}

          {step === "listen" && (
            <>
              <Heading kicker="Listening" title={heard ? "I can hear you." : "Let's check that I can hear you."}>
                {!state.speech.stt
                  ? "Listening is not installed on this Upgrade. You can type to me everywhere; voice can be added later."
                  : computerListening
                    ? "Your computer's microphone is already listening for me."
                    : state.handsFree
                      ? state.speech.wake
                        ? `Say “Hey ${name}” now.`
                        : "Press the button below and say hello."
                      : "Your browser will ask for the microphone. Audio is processed on your Upgrade, not sent to a cloud service."}
              </Heading>
              {state.speech.stt && (
                <div className="space-y-3">
                  {!state.handsFree && !computerListening && !heard && (
                    <button type="button" onClick={() => void live.setHandsFree(true)} className={lumButton} data-testid="onboarding-mic">
                      <Mic className="h-4 w-4" /> Turn on the microphone
                    </button>
                  )}
                  {(state.handsFree || computerListening) && (
                    <div
                      className={cn(
                        "flex items-center gap-4 rounded-xl border px-4 py-3 transition",
                        heard ? "border-emerald-400/50 bg-emerald-400/10" : "border-hairline/12 bg-foreground/[0.02]",
                      )}
                      data-testid="onboarding-listen"
                      data-heard={heard}
                    >
                      {heard ? <Check className="h-5 w-5 shrink-0 text-emerald-400" /> : <LevelBars />}
                      <div className="min-w-0 flex-1 text-sm text-foreground">
                        {heard ? "That worked. I woke up." : state.speech.wake ? `Waiting for “Hey ${name}”…` : "Waiting for you…"}
                      </div>
                      {!heard && (
                        <button type="button" onClick={live.wake} className="shrink-0 text-xs text-glow hover:underline">
                          Wake me with a click instead
                        </button>
                      )}
                    </div>
                  )}
                  {state.micError && <div className="text-sm text-red-500 dark:text-red-400">{state.micError}</div>}
                  {state.handsFree && (
                    <label className="flex cursor-pointer items-center gap-3 text-sm text-foreground">
                      <Switch checked={keepListening} onCheckedChange={setKeepListening} aria-label="Stay in standby" />
                      <span>
                        Stay in standby
                        <span className="block text-xs text-muted-foreground">Keep listening for “Hey {name}” while Upgrade is open</span>
                      </span>
                    </label>
                  )}
                </div>
              )}
            </>
          )}

          {step === "computer" && (
            <>
              <Heading kicker="Your computer" title={state.computer.connected ? "I'm connected to your computer." : "I'm not connected to a computer yet."} />
              <div className={cn(choice, "cursor-default items-start", state.computer.connected ? "border-emerald-400/50 bg-emerald-400/10" : "border-hairline/12")} data-testid="onboarding-computer">
                {state.computer.connected ? <Monitor className="mt-0.5 h-5 w-5 shrink-0 text-emerald-400" /> : <MonitorOff className="mt-0.5 h-5 w-5 shrink-0 text-muted-foreground" />}
                <div className="min-w-0 text-sm leading-relaxed text-muted-foreground">
                  {state.computer.connected ? (
                    <>
                      <span className="font-medium text-foreground">{state.computer.name || "This computer"}</span> is ready. I can open apps, press buttons and type for you, and I
                      ask before anything risky: sending, deleting, paying, passwords. Press Esc twice to stop me.
                    </>
                  ) : (
                    <>
                      In the Upgrade desktop app for Windows this happens by itself. From here I can still answer questions, build agents and workflows, and take you around Upgrade.
                    </>
                  )}
                </div>
              </div>
            </>
          )}

          {step === "try" && (
            <>
              <Heading kicker="Ready" title={user.trim() ? `That's everything, ${user.trim()}. Try me.` : "That's everything. Try me."}>
                Say it, or pick one to start.
              </Heading>
              <div className="space-y-2">
                {tries.map((entry) => (
                  <button key={entry} type="button" onClick={() => void finish(entry)} className={cn(choice, choiceIdle)} data-testid="onboarding-try">
                    <span className="min-w-0 flex-1 text-sm text-foreground">“{entry}”</span>
                    <ArrowRight className="h-4 w-4 shrink-0 text-glow" />
                  </button>
                ))}
              </div>
            </>
          )}

          <div className="flex items-center gap-3 pt-2">
            {index > 0 && (
              <button type="button" onClick={back} className={quietButton} aria-label="Back">
                <ArrowLeft className="h-4 w-4" />
              </button>
            )}
            {step === "try" ? (
              <button type="button" onClick={() => void finish()} className={lumButton} data-testid="onboarding-finish">
                Open Live <ArrowRight className="h-4 w-4" />
              </button>
            ) : (
              <button type="button" onClick={() => void next()} className={lumButton} data-testid="onboarding-next">
                Continue <ArrowRight className="h-4 w-4" />
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
