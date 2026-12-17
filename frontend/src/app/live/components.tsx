"use client";

// The pieces a Live conversation is shown with, on the Live page and in the
// assistant's panel on every other page.

import { AlertTriangle, Check, Loader2, Mic, ShieldAlert, ShieldQuestion, X } from "lucide-react";
import { MOOD_TEXT } from "@/components/assistant/mood";
import { cn } from "@/lib/utils";
import type { AssistantMood, Confirmation, LiveRequest, LogItem, StepState } from "./session";

/** One line: is the page connected, and what is the brain doing. */
export function StatusPill({ mood, className }: { mood: AssistantMood; className?: string }) {
  return (
    <span
      data-testid="live-status"
      data-mood={mood}
      className={cn(
        "inline-flex items-center gap-2 rounded-full border border-hairline/10 bg-foreground/[0.03] px-3 py-1 font-mono text-[11px] uppercase tracking-[0.14em] text-foreground",
        className,
      )}
    >
      <span aria-hidden className={cn("mood-dot", `mood-${mood}`)} />
      {MOOD_TEXT[mood]}
    </span>
  );
}

const STEP_NOTE: Partial<Record<StepState, string>> = {
  failed: "Failed",
  denied: "Blocked",
  declined: "Not allowed",
};

function StepIcon({ state }: { state: StepState }) {
  if (state === "running") return <Loader2 className="h-3.5 w-3.5 animate-spin text-glow" />;
  if (state === "done") return <Check className="h-3.5 w-3.5 text-emerald-400" />;
  if (state === "denied") return <ShieldAlert className="h-3.5 w-3.5 text-red-400" />;
  return <X className={cn("h-3.5 w-3.5", state === "failed" ? "text-red-400" : "text-muted-foreground")} />;
}

function Item({ item, last, answered = false }: { item: LogItem; last: boolean; answered?: boolean }) {
  if (item.kind === "say") {
    return <div className="py-1 text-[15px] leading-relaxed text-foreground">{item.text}</div>;
  }
  if (item.kind === "error") {
    return (
      <div className="flex items-start gap-2 py-1 text-sm text-red-500 dark:text-red-400">
        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
        {item.message}
      </div>
    );
  }
  // A step whose result is read out as the answer does not print it a second time.
  const note = [STEP_NOTE[item.state], answered ? "" : item.detail].filter(Boolean).join(": ");
  return (
    <div className="relative flex items-start gap-3 py-1" data-step={item.n} data-state={item.state}>
      {/* the rail that joins one step to the next */}
      {!last && <span aria-hidden className="absolute left-[9px] top-6 h-[calc(100%-12px)] w-px bg-hairline/15" />}
      <span
        className={cn(
          "relative mt-0.5 flex h-[19px] w-[19px] shrink-0 items-center justify-center rounded-full border bg-background",
          item.state === "running" ? "border-glow/60 shadow-glow-sm" : "border-hairline/20",
        )}
      >
        <StepIcon state={item.state} />
      </span>
      <div className="min-w-0">
        {item.label ? (
          <div className="text-sm leading-snug text-foreground/90" title={item.command}>
            {item.label}
          </div>
        ) : (
          <code className="break-words font-mono text-[12.5px] leading-snug text-foreground/90">{item.command}</code>
        )}
        {note && <div className="text-xs text-muted-foreground">{note}</div>}
      </div>
    </div>
  );
}

/** A request and everything that happened for it. */
export function RequestCard({ request, running, compact = false }: { request: LiveRequest; running: boolean; compact?: boolean }) {
  const steps = request.items.filter((item) => item.kind === "step");
  const lastStep = steps[steps.length - 1];
  const said = request.items.flatMap((item) => (item.kind === "say" ? [item.text] : []));
  const answered = (item: LogItem) => item.kind === "step" && !!item.detail && said.some((text) => text.startsWith(item.detail as string));
  return (
    <article className="space-y-2" data-testid="live-request">
      {request.text && (
        <div className="flex justify-end">
          <div
            className={cn(
              "flex max-w-[85%] items-start gap-2 rounded-2xl rounded-br-md border border-hairline/10 bg-foreground/[0.05] px-3.5 py-2 text-foreground",
              compact ? "text-[13px]" : "text-sm",
            )}
          >
            {request.source === "voice" && <Mic className="mt-0.5 h-3.5 w-3.5 shrink-0 text-glow" aria-label="Spoken" />}
            <span>{request.text}</span>
          </div>
        </div>
      )}
      {(request.items.length > 0 || request.done || running) && (
        <div className={cn("rounded-2xl rounded-tl-md border border-hairline/10 bg-surface/60", compact ? "px-3 py-2" : "px-4 py-3")}>
          {request.items.map((item, index) => (
            <Item key={item.kind === "step" ? `step-${item.n}` : index} item={item} last={item === lastStep} answered={answered(item)} />
          ))}
          {running && !request.items.some((item) => item.kind === "step" && item.state === "running") && (
            <div className="flex items-center gap-2 py-1 text-sm text-muted-foreground">
              <Loader2 className="h-3.5 w-3.5 animate-spin text-glow" />
              Working…
            </div>
          )}
          {/* The summary of an answered question is the answer itself: it is not printed twice. */}
          {request.done && !request.items.some((item) => item.kind === "say" && item.text === request.done?.summary) && (
            <div
              data-testid="live-done"
              className={cn(
                "flex items-start gap-2 text-xs leading-relaxed",
                request.items.length > 0 && "mt-2 border-t border-hairline/10 pt-2",
                request.done.ok ? "text-muted-foreground" : "text-red-500 dark:text-red-400",
              )}
            >
              {request.done.ok ? (
                <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-500 dark:text-emerald-400" />
              ) : (
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              )}
              <span>{request.done.summary || (request.done.ok ? "Done." : "Not finished.")}</span>
            </div>
          )}
        </div>
      )}
    </article>
  );
}

/** The brain asks before a risky action. Any of the user's clients may answer. */
export function ConfirmPrompt({
  confirmation,
  onAnswer,
  className,
}: {
  confirmation: Confirmation;
  onAnswer: (ok: boolean) => void;
  className?: string;
}) {
  return (
    <div
      role="alertdialog"
      aria-label="Allow this action?"
      data-testid="live-confirm"
      className={cn(
        "flex flex-col gap-3 rounded-2xl border border-amber-400/50 bg-amber-400/[0.07] p-4 shadow-[0_0_30px_-12px_hsl(var(--warning)/0.7)] sm:flex-row sm:items-center sm:justify-between",
        className,
      )}
    >
      <div className="flex min-w-0 items-start gap-3">
        <ShieldQuestion className="mt-0.5 h-5 w-5 shrink-0 text-amber-500 dark:text-amber-300" />
        <div className="min-w-0">
          <div className="text-sm font-semibold text-foreground">Allow this action?</div>
          <code className="break-words font-mono text-[12.5px] text-foreground/90">{confirmation.command}</code>
          {confirmation.reason && <div className="text-xs text-muted-foreground">Asking because it {confirmation.reason}.</div>}
        </div>
      </div>
      <div className="flex shrink-0 gap-2">
        <button
          type="button"
          onClick={() => onAnswer(false)}
          className="h-9 rounded-lg border border-hairline/20 px-3 text-sm font-medium text-foreground transition hover:bg-foreground/5"
        >
          Don&apos;t allow
        </button>
        <button
          type="button"
          onClick={() => onAnswer(true)}
          className="h-9 rounded-lg bg-amber-400 px-4 text-sm font-semibold text-black transition hover:bg-amber-300"
        >
          Allow
        </button>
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
  className,
}: {
  recording: boolean;
  disabled: boolean;
  onStart: () => void;
  onStop: () => void;
  className?: string;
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
        "flex h-10 w-10 shrink-0 touch-none select-none items-center justify-center rounded-full transition disabled:cursor-not-allowed disabled:opacity-50",
        recording
          ? "bg-glow text-black shadow-glow"
          : "border border-hairline/15 text-muted-foreground hover:border-glow/50 hover:text-foreground",
        className,
      )}
    >
      <Mic className="h-[18px] w-[18px]" />
    </button>
  );
}
