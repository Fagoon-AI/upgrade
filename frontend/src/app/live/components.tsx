"use client";

import { AlertTriangle, Check, Loader2, Mic, ShieldAlert, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { Confirmation, Connection, LiveRequest, LiveStatus, LogItem, StepState } from "./useLiveSession";

const STATUS_LABEL: Record<LiveStatus, string> = {
  idle: "Ready",
  listening: "Listening",
  thinking: "Thinking",
  acting: "Working",
  speaking: "Speaking",
  waiting: "Waiting for you",
};

/** One line: is the page connected, and what is the brain doing. */
export function StatusPill({ connection, status }: { connection: Connection; status: LiveStatus }) {
  const label =
    connection === "open"
      ? STATUS_LABEL[status]
      : connection === "connecting"
        ? "Connecting"
        : connection === "signed-out"
          ? "Signed out"
          : "Reconnecting";
  const busy = connection === "open" && status !== "idle";
  return (
    <span
      data-testid="live-status"
      className="inline-flex items-center gap-2 rounded-full bg-white dark:bg-[#2e2e2e] px-3 py-1 text-xs font-medium text-gray-700 dark:text-gray-200"
    >
      <span
        className={cn(
          "h-2 w-2 rounded-full",
          connection !== "open" ? "bg-gray-400" : busy ? "bg-[#F57646] animate-pulse" : "bg-emerald-500",
        )}
      />
      {label}
    </span>
  );
}

const STEP_NOTE: Partial<Record<StepState, string>> = {
  failed: "Failed",
  denied: "Blocked",
  declined: "Not allowed",
};

function StepIcon({ state }: { state: StepState }) {
  if (state === "running") return <Loader2 className="h-4 w-4 animate-spin text-[#F57646]" />;
  if (state === "done") return <Check className="h-4 w-4 text-emerald-500" />;
  if (state === "denied") return <ShieldAlert className="h-4 w-4 text-red-500" />;
  return <X className={cn("h-4 w-4", state === "failed" ? "text-red-500" : "text-gray-400")} />;
}

function Item({ item }: { item: LogItem }) {
  if (item.kind === "say") {
    return <div className="text-sm leading-relaxed text-gray-900 dark:text-gray-100">{item.text}</div>;
  }
  if (item.kind === "error") {
    return (
      <div className="flex items-start gap-2 text-sm text-red-600 dark:text-red-400">
        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
        {item.message}
      </div>
    );
  }
  const note = [STEP_NOTE[item.state], item.detail].filter(Boolean).join(": ");
  return (
    <div className="flex items-start gap-2 text-sm" data-step={item.n} data-state={item.state}>
      <span className="mt-0.5 shrink-0">
        <StepIcon state={item.state} />
      </span>
      <div className="min-w-0">
        <code className="break-words font-mono text-[13px] text-gray-800 dark:text-gray-200">{item.command}</code>
        {note && <div className="text-xs text-gray-500 dark:text-gray-400">{note}</div>}
      </div>
    </div>
  );
}

/** A request and everything that happened for it. */
export function RequestCard({ request, running }: { request: LiveRequest; running: boolean }) {
  return (
    <article className="space-y-2" data-testid="live-request">
      {request.text && (
        <div className="flex justify-end">
          <div className="flex max-w-[80%] items-start gap-2 rounded-3xl bg-white dark:bg-[#2e2e2e] px-4 py-2 text-sm text-gray-900 dark:text-gray-100">
            {request.source === "voice" && <Mic className="mt-0.5 h-4 w-4 shrink-0 text-gray-400" aria-label="Spoken" />}
            <span>{request.text}</span>
          </div>
        </div>
      )}
      {(request.items.length > 0 || request.done || running) && (
        <div className="space-y-2 rounded-2xl border border-gray-200 dark:border-gray-800 bg-white/60 dark:bg-[#2e2e2e]/50 px-4 py-3">
          {request.items.map((item, index) => (
            <Item key={item.kind === "step" ? `step-${item.n}` : index} item={item} />
          ))}
          {running && !request.items.some((item) => item.kind === "step" && item.state === "running") && (
            <div className="flex items-center gap-2 text-sm text-gray-500 dark:text-gray-400">
              <Loader2 className="h-4 w-4 animate-spin" />
              Working…
            </div>
          )}
          {request.done && (
            <div
              data-testid="live-done"
              // The summary of an answered question is the answer itself: don't print it twice.
              hidden={request.items.some((item) => item.kind === "say" && item.text === request.done?.summary)}
              className={cn(
                "text-xs",
                request.items.length > 0 && "border-t border-gray-200 dark:border-gray-800 pt-2",
                request.done.ok ? "text-gray-500 dark:text-gray-400" : "text-red-600 dark:text-red-400",
              )}
            >
              {request.done.summary || (request.done.ok ? "Done." : "Not finished.")}
            </div>
          )}
        </div>
      )}
    </article>
  );
}

/** The brain asks before a risky action. Any of the user's clients may answer. */
export function ConfirmPrompt({ confirmation, onAnswer }: { confirmation: Confirmation; onAnswer: (ok: boolean) => void }) {
  return (
    <div
      role="alertdialog"
      aria-label="Allow this action?"
      data-testid="live-confirm"
      className="mb-3 flex flex-col gap-3 rounded-2xl border border-[#F57646]/60 bg-white dark:bg-[#2e2e2e] p-4 sm:flex-row sm:items-center sm:justify-between"
    >
      <div className="min-w-0">
        <div className="text-sm font-semibold text-gray-900 dark:text-gray-100">Allow this action?</div>
        <code className="break-words font-mono text-[13px] text-gray-800 dark:text-gray-200">{confirmation.command}</code>
        {confirmation.reason && (
          <div className="text-xs text-gray-500 dark:text-gray-400">Asking because it {confirmation.reason}.</div>
        )}
      </div>
      <div className="flex shrink-0 gap-2">
        <Button variant="outline" onClick={() => onAnswer(false)}>
          Don&apos;t allow
        </Button>
        <Button className="bg-[#F57646] text-white hover:bg-[#e0663a]" onClick={() => onAnswer(true)}>
          Allow
        </Button>
      </div>
    </div>
  );
}

/** Hold to talk, with the pointer or with Space/Enter when focused. */
export function MicButton({
  recording,
  disabled,
  onStart,
  onStop,
}: {
  recording: boolean;
  disabled: boolean;
  onStart: () => void;
  onStop: () => void;
}) {
  const isTalkKey = (key: string) => key === " " || key === "Enter";
  return (
    <button
      type="button"
      disabled={disabled}
      aria-label="Hold to talk"
      aria-pressed={recording}
      title="Hold to talk"
      onPointerDown={(event) => {
        event.currentTarget.setPointerCapture(event.pointerId);
        onStart();
      }}
      onPointerUp={onStop}
      onPointerCancel={onStop}
      onKeyDown={(event) => {
        if (isTalkKey(event.key) && !event.repeat) onStart();
      }}
      onKeyUp={(event) => {
        if (isTalkKey(event.key)) onStop();
      }}
      onBlur={onStop}
      onContextMenu={(event) => event.preventDefault()}
      className={cn(
        "shrink-0 touch-none select-none rounded-full p-2 transition disabled:cursor-not-allowed disabled:opacity-50",
        recording
          ? "bg-red-500 text-white ring-4 ring-red-500/30"
          : "text-gray-600 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-zinc-700",
      )}
    >
      <Mic className="h-5 w-5" />
    </button>
  );
}
