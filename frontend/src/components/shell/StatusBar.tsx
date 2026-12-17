"use client";

import { usePathname } from "next/navigation";
import { Cpu, Monitor, MonitorOff, Moon, PanelLeft, Search, Sun } from "lucide-react";
import { useTheme } from "next-themes";
import { useLive } from "@/components/assistant/LiveProvider";
import { MOOD_TEXT, moodHint } from "@/components/assistant/mood";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { Mark } from "./Mark";
import { placeName } from "./nav";

const chip =
  "inline-flex h-7 items-center gap-1.5 rounded-full border border-hairline/10 bg-foreground/[0.03] px-2.5 text-xs text-muted-foreground transition";

/** What the assistant is doing, in one chip. Opens its panel. */
function AssistantChip() {
  const { mood, name, state, setPanelOpen, panelOpen } = useLive();
  const hint = moodHint(mood, state, name);
  return (
    <button
      type="button"
      onClick={() => setPanelOpen(!panelOpen)}
      data-testid="assistant-chip"
      data-mood={mood}
      aria-label={`${name}: ${MOOD_TEXT[mood]}. ${panelOpen ? "Hide" : "Show"} the assistant`}
      className={cn(chip, "max-w-full hover:border-glow/40 hover:text-foreground")}
    >
      <span aria-hidden className={cn("mood-dot", `mood-${mood}`)} />
      <span className="truncate font-medium text-foreground">{name}</span>
      <span className="font-mono text-[10.5px] uppercase tracking-[0.14em]">{MOOD_TEXT[mood]}</span>
      {hint && <span className="hidden truncate xl:inline">· {hint}</span>}
    </button>
  );
}

export default function StatusBar({
  onCommand,
  drawer,
}: {
  onCommand: () => void;
  /** On pages with a history drawer: its switch. */
  drawer?: { open: boolean; toggle: () => void };
}) {
  const pathname = usePathname() || "/";
  const { state } = useLive();
  const { resolvedTheme, setTheme } = useTheme();
  const dark = resolvedTheme !== "light";
  const open = state.connection === "open";
  const mac = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);

  return (
    <header className="relative z-20 flex h-[var(--bar-h)] shrink-0 items-center gap-2 border-b border-hairline/10 bg-surface/40 px-3 backdrop-blur-xl md:px-4">
      <Mark className="h-6 w-6 md:hidden" />
      {drawer && (
        <button
          type="button"
          onClick={drawer.toggle}
          aria-label={drawer.open ? "Hide history" : "Show history"}
          aria-pressed={drawer.open}
          className={cn(
            "flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground transition hover:bg-foreground/5 hover:text-foreground",
            drawer.open && "text-glow",
          )}
        >
          <PanelLeft className="h-4 w-4" />
        </button>
      )}
      <div className="hidden items-center gap-2 md:flex">
        <span className="label-tech">Upgrade</span>
        <span aria-hidden className="text-muted-foreground/50">
          /
        </span>
        <span className="text-sm font-medium">{placeName(pathname)}</span>
      </div>

      <div className="mx-1 flex min-w-0 flex-1 justify-start md:mx-4">
        <AssistantChip />
      </div>

      {open && (
        <span
          data-testid="status-computer"
          className={cn(chip, "hidden lg:inline-flex", state.computer.connected && "text-foreground")}
          title={state.computer.connected ? "Your computer is connected: the assistant can control it" : "No computer connected"}
        >
          {state.computer.connected ? <Monitor className="h-3.5 w-3.5 text-emerald-400" /> : <MonitorOff className="h-3.5 w-3.5" />}
          <span className="max-w-[140px] truncate">{state.computer.connected ? state.computer.name || "Computer" : "No computer"}</span>
        </span>
      )}
      {open && state.model && (
        <span data-testid="status-brain" className={cn(chip, "hidden lg:inline-flex")} title={`Brain: ${state.model.provider} / ${state.model.name}`}>
          <Cpu className="h-3.5 w-3.5 text-glow" />
          <span className="max-w-[160px] truncate font-mono text-[11px]">{state.model.name}</span>
        </span>
      )}

      <button
        type="button"
        onClick={onCommand}
        aria-label="Search, go to a page or ask the assistant"
        className={cn(chip, "hover:border-glow/40 hover:text-foreground")}
      >
        <Search className="h-3.5 w-3.5" />
        <span className="hidden sm:inline">Search or ask</span>
        <kbd className="hidden rounded border border-hairline/15 px-1 font-mono text-[10px] sm:inline">{mac ? "⌘K" : "Ctrl K"}</kbd>
      </button>

      <Tooltip delayDuration={400}>
        <TooltipTrigger asChild>
          <button
            type="button"
            onClick={() => setTheme(dark ? "light" : "dark")}
            aria-label={dark ? "Switch to the light theme" : "Switch to the dark theme"}
            className="hidden h-7 w-7 items-center justify-center rounded-full text-muted-foreground transition hover:bg-foreground/5 hover:text-foreground md:flex"
          >
            {dark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </button>
        </TooltipTrigger>
        <TooltipContent side="bottom">{dark ? "Light theme" : "Dark theme"}</TooltipContent>
      </Tooltip>
    </header>
  );
}
