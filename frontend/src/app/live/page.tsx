"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { Monitor, MonitorOff, Square, Volume2, VolumeX } from "lucide-react";
import { FaCircleChevronRight } from "react-icons/fa6";
import ModelSelector from "@/components/chat/modalSelector";
import { getModels } from "@/lib/api/models";
import { ConfirmPrompt, MicButton, RequestCard, StatusPill } from "./components";
import { useLiveSession } from "./useLiveSession";

const PROVIDER_ICONS: Record<string, string> = {
  openai: "/icons/openai.webp",
  gemini: "/icons/gemini-ai.jpg",
  anthropic: "/thirdparty/logos/anthropic.svg",
  deepseek: "/icons/deepseek.png",
  groq: "/icons/llama3.webp",
  hugging_face: "/icons/llama3.webp",
};

const EXAMPLES = [
  "Open Notepad and write a shopping list",
  "Search the web for today's weather",
  "What is the capital of France?",
];

interface ConfiguredModel {
  model_id?: string;
  name: string;
  provider: string;
}

const modelKey = (provider: string, name: string) => `${provider}::${name}`;

export default function LivePage() {
  const { state, sendText, stop, answer, setSpeak, setModel, startTalking, stopTalking } = useLiveSession();
  const [text, setText] = useState("");
  const endRef = useRef<HTMLDivElement>(null);

  const connected = state.connection === "open";
  const busy = connected && state.status !== "idle";

  // The same list as the chat's model picker (Manage Models).
  const { data: allModels } = useQuery({ queryKey: ["models"], queryFn: getModels });
  const models = useMemo(() => {
    const raw: ConfiguredModel[] = Array.isArray(allModels?.data) ? allModels.data : Array.isArray(allModels) ? allModels : [];
    const list = raw
      .filter((model) => model.model_id)
      .map((model) => ({
        id: modelKey(model.provider, model.model_id as string),
        name: model.name,
        icon: PROVIDER_ICONS[model.provider] || "/Icon.svg",
        model: { provider: model.provider, name: model.model_id as string },
      }));
    const current = state.model;
    if (current && !list.some((entry) => entry.id === modelKey(current.provider, current.name))) {
      // The brain's default model is not one of the configured ones: list it too.
      list.unshift({
        id: modelKey(current.provider, current.name),
        name: current.name,
        icon: PROVIDER_ICONS[current.provider] || "/Icon.svg",
        model: current,
      });
    }
    return list;
  }, [allModels, state.model]);
  const selected = state.model ? modelKey(state.model.provider, state.model.name) : "";
  const selectedName = models.find((entry) => entry.id === selected)?.name;

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: "end" });
  }, [state.requests, state.confirmation]);

  const submit = (request = text) => {
    if (sendText(request)) setText("");
  };

  return (
    <div className="flex h-[100dvh] flex-col">
      <div className="flex-1 overflow-y-auto p-4">
        <div className="mx-auto w-full max-w-4xl space-y-4 py-[20px]">
          <header className="space-y-3 pr-12">
            <div>
              <h1 className="text-lg font-semibold text-black dark:text-[#F6F7FB] md:text-4xl">Live</h1>
              <div className="text-sm text-black dark:text-[#F6F7FB] md:text-xl">
                Say or type what you want done on your computer.
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <StatusPill connection={state.connection} status={state.status} />
              {connected && (
                <span
                  data-testid="live-computer"
                  className="inline-flex items-center gap-2 rounded-full bg-white px-3 py-1 text-xs font-medium text-gray-700 dark:bg-[#2e2e2e] dark:text-gray-200"
                >
                  {state.computer.connected ? (
                    <Monitor className="h-3.5 w-3.5 text-emerald-500" />
                  ) : (
                    <MonitorOff className="h-3.5 w-3.5 text-gray-400" />
                  )}
                  {state.computer.connected ? state.computer.name || "Computer connected" : "No computer connected"}
                </span>
              )}
              {connected && (
                <span className="inline-flex items-center rounded-full bg-white px-3 py-1 text-xs font-medium text-gray-700 dark:bg-[#2e2e2e] dark:text-gray-200">
                  {state.speech.stt
                    ? state.speech.tts
                      ? "Offline voice ready"
                      : "Offline listening ready, no voice replies"
                    : "Voice is not installed: type instead"}
                </span>
              )}
            </div>
          </header>

          {state.connection === "signed-out" && (
            <Notice>
              You are signed out.{" "}
              <Link href="/login" className="underline">
                Log in
              </Link>{" "}
              to use Live.
            </Notice>
          )}
          {state.connection === "closed" && <Notice>Lost the connection to Upgrade. Trying again…</Notice>}
          {connected && !state.computer.connected && (
            <Notice>
              No computer is connected. Typed and spoken questions still work here, but opening and controlling apps
              needs the Upgrade desktop app running on Windows.
            </Notice>
          )}

          {state.requests.length === 0 && connected && (
            <div className="flex flex-wrap gap-2 pt-2">
              {EXAMPLES.map((example) => (
                <button
                  key={example}
                  onClick={() => submit(example)}
                  className="rounded-full border border-gray-200 bg-white/60 px-4 py-2 text-sm text-gray-700 transition hover:bg-white dark:border-gray-800 dark:bg-[#2e2e2e]/50 dark:text-gray-200 dark:hover:bg-[#2e2e2e]"
                >
                  {example}
                </button>
              ))}
            </div>
          )}

          <div className="space-y-5" aria-live="polite">
            {state.requests.map((request, index) => (
              <RequestCard
                key={request.id}
                request={request}
                running={busy && !request.done && index === state.requests.length - 1}
              />
            ))}
          </div>
          <div ref={endRef} />
        </div>
      </div>

      <div className="shrink-0">
        <div className="mx-auto flex w-full max-w-4xl flex-col px-4 pb-6 pt-2">
          {state.confirmation && (
            <ConfirmPrompt
              confirmation={state.confirmation}
              onAnswer={(ok) => state.confirmation && answer(state.confirmation.id, ok)}
            />
          )}
          {state.micError && <div className="mb-2 px-2 text-xs text-red-600 dark:text-red-400">{state.micError}</div>}
          <div className="flex items-center gap-2 rounded-3xl bg-white p-3 dark:bg-[#2E2E2E]/90">
            {state.speech.stt && (
              <MicButton recording={state.recording} disabled={!connected} onStart={startTalking} onStop={stopTalking} />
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
              placeholder={
                state.recording ? "Listening… let go when you are done" : connected ? "Tell Upgrade what to do…" : "Connecting…"
              }
              aria-label="Request"
              className="min-w-0 flex-1 border-0 bg-transparent py-2 text-gray-900 placeholder-gray-500 outline-none ring-0 focus:border-0 focus:outline-none focus:ring-0 focus-visible:outline-none focus-visible:ring-0 focus-visible:ring-offset-0 disabled:cursor-not-allowed disabled:opacity-50 dark:text-gray-100 dark:placeholder-gray-400"
            />
            {selectedName && (
              <span className="hidden max-w-[160px] truncate text-xs text-gray-500 dark:text-gray-400 sm:inline" data-testid="live-model">
                {selectedName}
              </span>
            )}
            <ModelSelector
              models={models}
              selectedModel={selected}
              onSelect={(id) => {
                const entry = models.find((model) => model.id === id);
                if (entry) setModel(entry.model);
              }}
            />
            {state.speech.tts && (
              <button
                type="button"
                onClick={() => setSpeak(!state.speak)}
                aria-label={state.speak ? "Mute voice replies" : "Unmute voice replies"}
                aria-pressed={!state.speak}
                title={state.speak ? "Mute voice replies" : "Unmute voice replies"}
                className="shrink-0 rounded-full p-2 text-gray-600 transition hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-zinc-700"
              >
                {state.speak ? <Volume2 className="h-5 w-5" /> : <VolumeX className="h-5 w-5" />}
              </button>
            )}
            {busy ? (
              <button
                type="button"
                onClick={stop}
                aria-label="Stop"
                title="Stop"
                className="shrink-0 rounded-full bg-red-500 p-2 text-white transition hover:bg-red-600"
              >
                <Square className="h-5 w-5" />
              </button>
            ) : (
              <button
                type="button"
                onClick={() => submit()}
                disabled={!connected || !text.trim()}
                aria-label="Send"
                className="shrink-0 rounded-full p-2 transition hover:bg-gray-100 disabled:cursor-not-allowed disabled:opacity-50 dark:hover:bg-zinc-700"
              >
                <FaCircleChevronRight className="h-5 w-5" />
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

function Notice({ children }: { children: React.ReactNode }) {
  return (
    <div className="rounded-2xl border border-gray-200 bg-white/60 px-4 py-3 text-sm text-gray-700 dark:border-gray-800 dark:bg-[#2e2e2e]/50 dark:text-gray-200">
      {children}
    </div>
  );
}
